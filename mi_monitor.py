import socketio
import json
import requests
import time
from collections import deque
from datetime import datetime, timezone
import config as cfg

sio = socketio.Client(reconnection=True)

estado_ts = {}
sesiones_tg_externo = {}
paquetes_vistos = deque(maxlen=200)  # Memoria anti-duplicados
vigilante_iniciado = False

def enviar_telegram(mensaje):
    if not cfg.telegram:
        return
    url = "https://" + "api.telegram.org/bot" + cfg.telegram_api_hash + "/sendMessage"
    datos = {
        "chat_id": cfg.telegram_api_id,
        "text": mensaje,
        "disable_notification": False
    }
    try:
        r = requests.post(url, json=datos, timeout=10)
        if r.status_code != 200:
            print(f"[Error Telegram] {r.status_code}: {r.text}", flush=True)
    except Exception as e:
        print(f"[Error de red Telegram] {e}", flush=True)

def vigilar_timeouts():
    """Tarea nativa de Socket.IO que libera los TS tras tiempo_perdida_tg + 60s."""
    print("⏱️ Vigilante de desconexión iniciado correctamente.", flush=True)
    while True:
        sio.sleep(5)
        t_perdida = int(getattr(cfg, "tiempo_perdida_tg", 600))
        t_cierre = t_perdida + 60  # 10 min + 1 min de margen
        ahora = int(time.time())
        ts_liberados = []
        tgs_cerrados = []

        for clave in list(estado_ts.keys()):
            info = estado_ts[clave]
            if (ahora - info["ultima_actividad"]) >= t_cierre:
                ts_liberados.append(estado_ts.pop(clave))

        for clave in list(sesiones_tg_externo.keys()):
            sesion = sesiones_tg_externo[clave]
            if (ahora - sesion["ultima_actividad"]) >= t_cierre:
                tgs_cerrados.append(sesiones_tg_externo.pop(clave))

        for info in ts_liberados:
            hora_fin = datetime.fromtimestamp(info["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
            lista_calls = ", ".join(info["participantes"])
            texto = (
                f"🔌 Conexión finalizada con TG\n"
                f"🗼 Repetidora: {info['rep_nombre']} | 🔀 {info['slot_txt']}\n"
                f"📢 TG liberado: {info['tg']} - {info['tg_nombre']}\n"
                f"👥 Actividad: {lista_calls} ({info['cambios']} cambios)\n"
                f"🕒 Último PTT: {hora_fin} UTC"
            )
            print(f"🔌 {info['rep_nombre']} [{info['slot_txt']}] liberó TG {info['tg']}", flush=True)
            enviar_telegram(texto)

        for sesion in tgs_cerrados:
            hora_fin = datetime.fromtimestamp(sesion["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
            lista_calls = ", ".join(sesion["participantes"])
            texto = (
                f"🏁 Fin de actividad en TG externo\n"
                f"📢 TG {sesion['tg']} - {sesion['tg_nombre']}\n"
                f"👥 Participaron: {lista_calls}\n"
                f"🕒 Último PTT: {hora_fin} UTC"
            )
            enviar_telegram(texto)

@sio.event
def connect():
    global vigilante_iniciado
    print("✅ Conectado a BrandMeister en tiempo real.", flush=True)
    if not vigilante_iniciado:
        sio.start_background_task(vigilar_timeouts)
        vigilante_iniciado = True

    for rep in cfg.repeater:
        sio.emit("join", f"con_{rep}")
        print(f"📡 Monitoreando repetidora ID {rep} (TS1 y TS2 libres al iniciar)", flush=True)
    for tg in cfg.talkgroups:
        sio.emit("join", f"dst_{tg}")
        print(f"📡 Monitoreando TG externo {tg}", flush=True)

@sio.event
def disconnect():
    print("⚠️ Desconectado de BrandMeister. Reintentando...", flush=True)

@sio.on("mqtt")
def on_mqtt(data):
    try:
        llamada = json.loads(data["payload"])
    except Exception:
        return

    evento = llamada.get("Event", "")
    indicativo = llamada.get("SourceCall", "").strip()
    nombre = llamada.get("SourceName", "").strip()
    tg = int(llamada.get("DestinationID") or 0)
    tg_nombre = llamada.get("DestinationName", "").strip()
    rep_id = int(llamada.get("ContextID") or llamada.get("LinkID") or 0)
    rep_call = llamada.get("LinkCall", "").strip()
    slot = int(llamada.get("Slot") or 0)
    inicio = int(llamada.get("Start") or 0)
    fin = int(llamada.get("Stop") or 0)

    if evento != "Session-Stop" or not indicativo:
        return

    if indicativo in cfg.noisy_calls:
        return

    ahora = int(time.time())

    # 1. CANDADO ANTI-HISTORIAL: Ignorar paquetes viejos reenviados por BM al reconectar
    marca_tiempo = fin if fin > 0 else inicio
    if marca_tiempo > 0 and (ahora - marca_tiempo) > 60:
        if cfg.verbose:
            print(f"⏪ Ignorado paquete viejo de historial ({indicativo}, hace {ahora - marca_tiempo}s)", flush=True)
        return

    # 2. CANDADO ANTI-DUPLICADOS: Evitar procesar exactamente la misma transmisión dos veces
    huella = (indicativo, tg, slot, inicio, fin)
    if huella in paquetes_vistos:
        return
    paquetes_vistos.append(huella)

    duracion = max(0, fin - inicio)
    hora_utc = datetime.fromtimestamp(inicio, tz=timezone.utc).strftime("%H:%M:%S")

    t_solicitud = int(getattr(cfg, "tiempo_solicitud", 3))
    t_perdida = int(getattr(cfg, "tiempo_perdida_tg", 600))

    # =========================================================================
    # CASO 1: ACTIVIDAD EN NUESTRA REPETIDORA
    # =========================================================================
    if rep_id in cfg.repeater:
        clave = f"rep_{rep_id}_ts{slot}"
        slot_txt = f"TS{slot}" if slot in (1, 2) else "Simplex"
        nombre_rep = rep_call if rep_call else f"ID {rep_id}"
        accion_mensaje = None

        actual = estado_ts.get(clave)
        esta_libre = (actual is None) or ((ahora - actual["ultima_actividad"]) >= t_perdida)

        if esta_libre or actual["tg"] != tg:
            if duracion < t_solicitud:
                estado_ts[clave] = {
                    "estado": "SOLICITADO",
                    "tg": tg,
                    "tg_nombre": tg_nombre,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "participantes": [indicativo],
                    "cambios": 1
                }
                accion_mensaje = "PEDIDO"
            else:
                estado_ts[clave] = {
                    "estado": "CONFIRMADO",
                    "tg": tg,
                    "tg_nombre": tg_nombre,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "participantes": [indicativo],
                    "cambios": 1
                }
                accion_mensaje = "CONFIRMACION_INICIAL"
        else:
            actual["ultima_actividad"] = ahora
            actual["cambios"] += 1
            if indicativo not in actual["participantes"]:
                actual["participantes"].append(indicativo)

            if actual["estado"] == "SOLICITADO" and duracion >= t_solicitud:
                actual["estado"] = "CONFIRMADO"
                accion_mensaje = "CONFIRMACION"

        if accion_mensaje == "PEDIDO":
            texto = (
                f"📡 Pedido de conexión a TG\n"
                f"🗼 Repetidora: {nombre_rep} | 🔀 {slot_txt}\n"
                f"📢 TG {tg} - {tg_nombre}\n"
                f"👤 {indicativo} ({nombre})\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"📡 Pedido de conexión: {indicativo} -> {nombre_rep} [{slot_txt}] TG {tg} ({duracion}s)", flush=True)
            enviar_telegram(texto)

        elif accion_mensaje in ("CONFIRMACION", "CONFIRMACION_INICIAL"):
            titulo = "✅ Confirmación de actividad" if accion_mensaje == "CONFIRMACION" else "🟢 Conexión y actividad iniciada"
            texto = (
                f"{titulo}\n"
                f"🗼 Repetidora: {nombre_rep} | 🔀 {slot_txt}\n"
                f"📢 TG {tg} - {tg_nombre}\n"
                f"👤 {indicativo} ({nombre})\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"✅ Actividad confirmada: {indicativo} -> {nombre_rep} [{slot_txt}] TG {tg} ({duracion}s)", flush=True)
            enviar_telegram(texto)

        elif cfg.verbose:
            print(f"🎙️ Tráfico en {nombre_rep} [{slot_txt}] TG {tg}: {indicativo} ({duracion}s)", flush=True)
        return

    # =========================================================================
    # CASO 2: ACTIVIDAD EN EL TG EXTERNO (CUANDO LA REPETIDORA NO ESTÁ CONECTADA)
    # =========================================================================
    if tg in cfg.talkgroups and duracion >= cfg.min_duration:
        clave_tg = f"tg_{tg}"
        es_nuevo = False
        if clave_tg not in sesiones_tg_externo:
            es_nuevo = True
            sesiones_tg_externo[clave_tg] = {
                "tg": tg,
                "tg_nombre": tg_nombre,
                "ultima_actividad": ahora,
                "participantes": [indicativo]
            }
        else:
            sesiones_tg_externo[clave_tg]["ultima_actividad"] = ahora
            if indicativo not in sesiones_tg_externo[clave_tg]["participantes"]:
                sesiones_tg_externo[clave_tg]["participantes"].append(indicativo)

        if es_nuevo:
            texto = (
                f"📻 Actividad en TG (Repetidora desconectada)\n"
                f"📢 TG {tg} - {tg_nombre}\n"
                f"👤 {indicativo} ({nombre})\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"🔔 Actividad externa en TG {tg}: {indicativo}", flush=True)
            enviar_telegram(texto)

if __name__ == "__main__":
    print("🚀 Iniciando monitor inteligente de estado de repetidora...", flush=True)
    sio.connect(
        url="https://" + "api.brandmeister.network",
        socketio_path="/lh/socket.io",
        transports=["websocket"]
    )
    sio.wait()
