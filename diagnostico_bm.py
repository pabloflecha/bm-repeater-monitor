#!/usr/bin/env python3
"""
Herramienta de diagnóstico para bm-repeater-monitor.
Verifica:
  1. Desfase del reloj de la Raspberry Pi (NTP / HTTP Date).
  2. Configuración cargada (sin exponer credenciales).
  3. Estado de la base de datos SQLite (monitor.db).
  4. Demora real del WebSocket LastHeard de BrandMeister y simulación
     de los filtros de mi_monitor.py para detectar paquetes descartados.

Uso:
  python3 diagnostico_bm.py                 # Monitorea tu repetidora y tus TGs de config.py
  python3 diagnostico_bm.py --canary        # Agrega TG 91 (Worldwide) como referencia de demora global de BM
  python3 diagnostico_bm.py --duracion 120  # Corre durante 120 segundos y muestra resumen
"""

import argparse
import email.utils
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone

import requests
import socketio

try:
    import config as cfg
except ImportError:
    print("❌ No se encontró config.py en la carpeta actual.", flush=True)
    sys.exit(1)


def verificar_reloj():
    print("\n=== 1. VERIFICACIÓN DE RELOJ Y NTP ===", flush=True)
    ahora_local = time.time()
    utc_str = datetime.fromtimestamp(ahora_local, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"🕒 Hora local de la Pi (UTC): {utc_str} (epoch: {int(ahora_local)})", flush=True)

    # Revisar timedatectl si existe
    try:
        out = subprocess.check_output(["timedatectl", "status"], text=True, timeout=5)
        for linea in out.splitlines():
            if any(k in linea for k in ("Universal time", "System clock synchronized", "NTP service")):
                print(f"   {linea.strip()}", flush=True)
    except Exception:
        print("   (timedatectl no disponible en este sistema)", flush=True)

    # Comparar contra cabecera HTTP Date de BrandMeister / Google
    for url in ("https://api.brandmeister.network", "https://www.google.com"):
        try:
            t0 = time.time()
            r = requests.head(url, timeout=6, allow_redirects=True)
            t1 = time.time()
            date_hdr = r.headers.get("Date")
            if date_hdr:
                dt_srv = email.utils.parsedate_to_datetime(date_hdr)
                ts_srv = dt_srv.timestamp()
                desfase = ((t0 + t1) / 2.0) - ts_srv
                estado = "✅ OK" if abs(desfase) <= 5 else "⚠️ DESFASADO"
                print(f"🌐 Referencia HTTP ({url}): desfase Pi vs servidor = {desfase:+.1f}s -> {estado}", flush=True)
                if abs(desfase) > 30:
                    print("   ❗ Un desfase mayor a 60s hace que mi_monitor.py descarte TODO el tráfico.", flush=True)
                break
        except Exception as e:
            print(f"   ⚠️ No se pudo consultar {url}: {e}", flush=True)


def verificar_config_y_db():
    print("\n=== 2. CONFIGURACIÓN Y BASE DE DATOS ===", flush=True)
    reps = getattr(cfg, "repeater", [])
    tgs = getattr(cfg, "talkgroups", [])
    estaticos = getattr(cfg, "tg_estaticos", [])
    locales = getattr(cfg, "tg_locales", [9])
    noisy = getattr(cfg, "noisy_calls", [])
    min_dur = getattr(cfg, "min_duration", 2)
    t_sol = getattr(cfg, "tiempo_solicitud", 3)

    print(f"🗼 repeaters:     {reps}", flush=True)
    print(f"📢 talkgroups:    {tgs}", flush=True)
    print(f"📌 tg_estaticos:  {estaticos}", flush=True)
    print(f"🏠 tg_locales:    {locales}", flush=True)
    print(f"🔇 noisy_calls:   {noisy}", flush=True)
    print(f"⏱️ min_duration:  {min_dur}s | tiempo_solicitud: {t_sol}s", flush=True)
    print(f"✈️ telegram:      {'Activado' if getattr(cfg, 'telegram', False) else 'Desactivado'}", flush=True)

    solapados = set(tgs).intersection(set(locales))
    if solapados:
        print(f"   ⚠️ Atención: los TGs {sorted(solapados)} están en talkgroups y en tg_locales (se omitirán por internet).", flush=True)

    db_path = getattr(cfg, "db_path", None) or os.path.join(os.path.dirname(os.path.abspath(__file__)), "monitor.db")
    if os.path.exists(db_path):
        try:
            conn = sqlite3.connect(db_path, timeout=5)
            cur = conn.cursor()
            n_vivo = cur.execute("SELECT COUNT(*) FROM estado_vivo").fetchone()[0]
            n_hist = cur.execute("SELECT COUNT(*) FROM historico_qso").fetchone()[0]
            ult_upd = cur.execute("SELECT MAX(actualizado_en) FROM estado_vivo").fetchone()[0]
            conn.close()
            hace = f"hace {int(time.time()) - ult_upd}s" if ult_upd else "nunca"
            print(f"🗄️ SQLite ({db_path}): OK | estado_vivo={n_vivo}, historico_qso={n_hist}, última actualización={hace}", flush=True)
        except Exception as e:
            print(f"❌ Error leyendo {db_path}: {e}", flush=True)
    else:
        print(f"ℹ️ {db_path} todavía no existe (se crea al iniciar mi_monitor.py).", flush=True)


def ejecutar_diagnostico_ws(usar_canary=False, duracion_max=0):
    print("\n=== 3. DIAGNÓSTICO EN VIVO DE BRANDMEISTER ===", flush=True)
    if usar_canary:
        print("🐤 Modo --canary activo: se suma TG 91 (Worldwide) para medir demora global de BM.", flush=True)
    if duracion_max > 0:
        print(f"⏳ Duración configurada: {duracion_max} segundos (Ctrl+C para salir antes).", flush=True)
    else:
        print("📡 Escuchando en vivo... (Ctrl+C para ver el resumen y salir)", flush=True)

    sio = socketio.Client(reconnection=True)
    tgs_locales = getattr(cfg, "tg_locales", [9])
    reps = getattr(cfg, "repeater", [])
    tgs_cfg = getattr(cfg, "talkgroups", [])
    noisy = getattr(cfg, "noisy_calls", [])
    min_dur = int(getattr(cfg, "min_duration", 2))

    stats = {
        "total": 0,
        "start": 0,
        "stop": 0,
        "loss": 0,
        "de_mi_repe": 0,
        "descartados_demora": 0,
        "descartados_hytera": 0,
        "lags": [],
        "conectado_en": 0,
    }

    @sio.event
    def connect():
        stats["conectado_en"] = int(time.time())
        print("✅ Conectado a WebSocket de BrandMeister.", flush=True)
        for rep in reps:
            sio.emit("join", f"con_{rep}")
            print(f"   -> join con_{rep} (tu repetidora)", flush=True)
        for tg in tgs_cfg:
            if tg in tgs_locales:
                continue
            sio.emit("join", f"dst_{tg}")
            print(f"   -> join dst_{tg} (tu TG externo)", flush=True)
        if usar_canary and 91 not in tgs_cfg:
            sio.emit("join", "dst_91")
            print("   -> join dst_91 (canary global)", flush=True)

    @sio.event
    def disconnect():
        print("⚠️ Desconectado de BrandMeister.", flush=True)

    @sio.on("mqtt")
    def on_mqtt(data):
        try:
            llamada = json.loads(data["payload"])
        except Exception:
            return

        ahora = int(time.time())
        evento = llamada.get("Event", "")
        indicativo = (llamada.get("SourceCall") or "").strip()
        tg = int(llamada.get("DestinationID") or 0)
        rep_id = int(llamada.get("ContextID") or llamada.get("LinkID") or 0)
        slot = int(llamada.get("Slot") or 0)
        inicio = int(llamada.get("Start") or 0)
        fin = int(llamada.get("Stop") or 0)
        ruta = llamada.get("Route")
        total_pkts = int(llamada.get("TotalCount") or 0)

        stats["total"] += 1
        if evento == "Loss-Rate":
            stats["loss"] += 1
            return
        elif evento == "Session-Start":
            stats["start"] += 1
        elif evento == "Session-Stop":
            stats["stop"] += 1

        es_mi_repe = rep_id in reps
        if es_mi_repe:
            stats["de_mi_repe"] += 1

        marca = fin if (evento == "Session-Stop" and fin > 0) else inicio
        lag = (ahora - marca) if marca > 0 else None
        if lag is not None:
            stats["lags"].append(lag)

        dur = max(0, fin - inicio) if (evento == "Session-Stop" and fin > 0 and inicio > 0) else 0

        # Simular los filtros exactos de mi_monitor.py
        motivos = []
        if not indicativo:
            motivos.append("sin SourceCall")
        if indicativo in noisy:
            motivos.append("en noisy_calls")
        if evento == "Session-Stop" and es_mi_repe and ruta is None and total_pkts == 0:
            motivos.append("Hytera preliminar (Route=None, TotalCount=0)")
            stats["descartados_hytera"] += 1
        if lag is not None and lag > 60:
            motivos.append(f"DEMORA {lag}s > 60s (descartado por filtro anti-eco)")
            stats["descartados_demora"] += 1
        if not es_mi_repe and tg in tgs_locales:
            motivos.append("TG local por internet")
        if (
            evento == "Session-Stop"
            and dur < min_dur
            and (not es_mi_repe or tg in getattr(cfg, "tg_estaticos", []) or tg in tgs_locales)
        ):
            motivos.append(f"duración {dur}s < min_duration ({min_dur}s)")

        veredicto = "✅ PASARÍA" if not motivos else f"🚫 DESCARTADO ({'; '.join(motivos)})"
        etiqueta_origen = (
            "🗼 MI REPE"
            if es_mi_repe
            else ("🐤 CANARY" if (usar_canary and tg == 91 and 91 not in tgs_cfg) else "🌐 EXTERNO")
        )
        lag_txt = f"{lag:+d}s" if lag is not None else "N/A"
        hora_actual = datetime.fromtimestamp(ahora, tz=timezone.utc).strftime("%H:%M:%S")

        print(
            f"[{hora_actual} UTC] {etiqueta_origen} | {evento:<13} | "
            f"Call={indicativo or '-':<8} | TG={tg:<6} | TS{slot} | Rep={rep_id} | "
            f"Dur={dur:>3}s | Lag={lag_txt:>6} | {veredicto}",
            flush=True,
        )

    def imprimir_resumen():
        print("\n=== RESUMEN DEL DIAGNÓSTICO ===", flush=True)
        print(f"Paquetes totales: {stats['total']} (Start={stats['start']}, Stop={stats['stop']}, Loss={stats['loss']})", flush=True)
        print(f"Paquetes de tu(s) repetidora(s) {reps}: {stats['de_mi_repe']}", flush=True)
        print(f"Descartados por demora (>60s): {stats['descartados_demora']}", flush=True)
        print(f"Descartados Hytera preliminar: {stats['descartados_hytera']}", flush=True)
        if stats["lags"]:
            lags = stats["lags"]
            prom = sum(lags) / len(lags)
            print(f"Demora (Lag) observada -> Mín: {min(lags)}s | Prom: {prom:.1f}s | Máx: {max(lags)}s", flush=True)
            if max(lags) > 60:
                print("⚠️ CONCLUSIÓN: BrandMeister está entregando eventos con más de 60s de demora.", flush=True)
                print("   Por eso mi_monitor.py los descarta en silencio.", flush=True)
        else:
            print("ℹ️ No se recibieron paquetes Session-Start/Stop durante la prueba.", flush=True)
            if not usar_canary:
                print("   Sugerencia: volvé a correr con --canary para verificar si el feed global de BM responde.", flush=True)

    try:
        bm_url = "https://" + "api.brandmeister.network"
        sio.connect(url=bm_url, socketio_path="/lh/socket.io", transports=["websocket"])
        t_inicio = time.time()
        while True:
            sio.sleep(1)
            if duracion_max > 0 and (time.time() - t_inicio) >= duracion_max:
                break
    except KeyboardInterrupt:
        pass
    except Exception as e:
        print(f"❌ Error de conexión WebSocket: {e}", flush=True)
    finally:
        try:
            sio.disconnect()
        except Exception:
            pass
        imprimir_resumen()


def main():
    parser = argparse.ArgumentParser(description="Diagnóstico de demora y filtros para bm-repeater-monitor")
    parser.add_argument("--canary", action="store_true", help="Suscribe también a TG 91 (Worldwide) para medir demora global de BM")
    parser.add_argument("--duracion", type=int, default=0, help="Segundos a ejecutar antes de mostrar resumen (0 = infinito hasta Ctrl+C)")
    args = parser.parse_args()

    verificar_reloj()
    verificar_config_y_db()
    ejecutar_diagnostico_ws(usar_canary=args.canary, duracion_max=args.duracion)


if __name__ == "__main__":
    main()
