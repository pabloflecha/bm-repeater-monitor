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
loss_por_sesion = {}
tgs_dinamicos_activos = set()
paquetes_vistos = deque(maxlen=200)
vigilante_iniciado = False


def rssi_a_escala_s(rssi):
    try:
        val = float(rssi)
    except (TypeError, ValueError):
        return None

    s9_dbm = float(getattr(cfg, "s9_dbm", -73.0))
    if val >= s9_dbm:
        plus = int(round(val - s9_dbm))
        return "S9" if plus == 0 else f"S9+{plus}dB"

    s_val = 9 - int((s9_dbm - val) // 6)
    s_val = max(1, min(9, s_val))
    return f"S{s_val}"


def formatear_rf(llamada):
    rssi = llamada.get("RSSI")
    sesion_id = llamada.get("SessionID", "")

    loss = llamada.get("LossRate")
    if loss is None and sesion_id in loss_por_sesion:
        loss = loss_por_sesion.pop(sesion_id)
    elif loss is None:
        total = int(llamada.get("TotalCount") or 0)
        perdidos = int(llamada.get("LossCount") or 0)
        if total > 0:
            loss = round((perdidos / total) * 100, 1)

    partes = []
    if rssi is not None and rssi != 0:
        s_txt = rssi_a_escala_s(rssi)
        if s_txt:
            partes.append(f"Señal: {s_txt} ({rssi} dBm)")
        else:
            partes.append(f"RSSI: {rssi} dBm")

    if loss is not None:
        partes.append(f"Loss: {loss}%")

    return " | ".join(partes)


def formatear_usuario(indicativo, nombre, rf_txt=""):
    base = f"{indicativo} ({nombre})" if nombre else indicativo
    return f"{base} | {rf_txt}" if rf_txt else base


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


def suscribir_tg_dinamico(tg):
    tgs_locales = getattr(cfg, "tg_locales", [9])
    if (
        tg <= 0
        or tg == 4000
        or tg in tgs_locales
        or tg in cfg.talkgroups
        or tg in getattr(cfg, "tg_estaticos", [])
    ):
        return
    if tg not in tgs_dinamicos_activos:
        tgs_dinamicos_activos.add(tg)
        try:
            sio.emit("join", f"dst_{tg}")
            print(f"➕ Suscrito temporalmente a TG dinámico {tg} (tráfico internet)", flush=True)
        except Exception as e:
            print(f"[Error suscribiendo TG {tg}] {e}", flush=True)


def desuscribir_tg_dinamico_si_libre(tg):
    if tg not in tgs_dinamicos_activos:
        return
    sigue_en_uso = any(info["tg"] == tg for info in estado_ts.values())
    if not sigue_en_uso:
        tgs_dinamicos_activos.discard(tg)
        try:
            sio.emit("leave", f"dst_{tg}")
            print(f"➖ Desuscrito de TG dinámico {tg}", flush=True)
        except Exception as e:
            print(f"[Error desuscribiendo TG {tg}] {e}", flush=True)


def vigilar_timeouts():
    print("⏱️ Vigilante de estados (Estáticos + Dinámicos + Locales) iniciado.", flush=True)
    while True:
        sio.sleep(5)
        t_fin_qso = int(getattr(cfg, "tiempo_fin_qso", 180))
        t_perdida = int(getattr(cfg, "tiempo_perdida_tg", 600))
        t_cierre = t_perdida + 60
        tgs_fijos = getattr(cfg, "tg_estaticos", [])
        tgs_locales = getattr(cfg, "tg_locales", [9])
        ahora = int(time.time())

        ts_fin_qso = []
        ts_liberados = []
        tgs_cerrados = []

        for clave in list(estado_ts.keys()):
            info = estado_ts[clave]
            inactividad_rf = ahora - info["ultima_actividad_rf"]
            inactividad_total = ahora - info["ultima_actividad"]
            es_sin_desconexion = (info["tg"] in tgs_fijos) or (info["tg"] in tgs_locales)

            if es_sin_desconexion:
                if inactividad_total >= t_fin_qso:
                    ts_fin_qso.append(estado_ts.pop(clave))
            else:
                if inactividad_rf >= t_cierre:
                    liberado = estado_ts.pop(clave)
                    desuscribir_tg_dinamico_si_libre(liberado["tg"])
                    ts_liberados.append(liberado)
                elif info["estado"] == "CONFIRMADO" and inactividad_total >= t_fin_qso:
                    info["estado"] = "QSO_FINALIZADO"
                    ts_fin_qso.append(dict(info))

        for clave in list(sesiones_tg_externo.keys()):
            sesion = sesiones_tg_externo[clave]
            if (ahora - sesion["ultima_actividad"]) >= t_fin_qso:
                tgs_cerrados.append(sesiones_tg_externo.pop(clave))

        for info in ts_fin_qso:
            hora_fin = datetime.fromtimestamp(info["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
            lista_calls = ", ".join(info["participantes"])
            rf_ultimo = info.get("ultimo_rf", "")
            rf_linea = f"📶 Última señal: {rf_ultimo}\n" if rf_ultimo else ""
            if info["tg"] in tgs_locales:
                estado_enlace = "TG local (solo RF)"
            elif info["tg"] in tgs_fijos:
                estado_enlace = "TG estático permanece conectado"
            else:
                estado_enlace = "TG dinámico aún enlazado"
            texto = (
                f"⏸️ Actividad finalizada ({estado_enlace})\n"
                f"🗼 Repetidora: {info['rep_nombre']} | 🔀 {info['slot_txt']}\n"
                f"📢 TG: {info['tg']} - {info['tg_nombre']}\n"
                f"👥 Participaron: {lista_calls} ({info['cambios']} cambios)\n"
                f"{rf_linea}"
                f"🕒 Último PTT: {hora_fin} UTC"
            )
            print(f"⏸️ Fin de QSO en {info['rep_nombre']} [{info['slot_txt']}] TG {info['tg']}", flush=True)
            enviar_telegram(texto)

        for info in ts_liberados:
            hora_fin = datetime.fromtimestamp(info["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
            lista_calls = ", ".join(info["participantes"])
            rf_ultimo = info.get("ultimo_rf", "")
            rf_linea = f"📶 Última señal: {rf_ultimo}\n" if rf_ultimo else ""
            texto = (
                f"🔌 Conexión finalizada con TG (Canal libre)\n"
                f"🗼 Repetidora: {info['rep_nombre']} | 🔀 {info['slot_txt']}\n"
                f"📢 TG liberado: {info['tg']} - {info['tg_nombre']}\n"
                f"👥 Resumen total: {lista_calls} ({info['cambios']} cambios)\n"
                f"{rf_linea}"
                f"🕒 Último PTT: {hora_fin} UTC"
            )
            print(f"🔌 {info['rep_nombre']} [{info['slot_txt']}] liberó TG {info['tg']}", flush=True)
            enviar_telegram(texto)

        for sesion in tgs_cerrados:
            hora_fin = datetime.fromtimestamp(sesion["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
            lista_calls = ", ".join(sesion["participantes"])
            rf_ultimo = sesion.get("ultimo_rf", "")
            rf_linea = f"📶 Última señal: {rf_ultimo}\n" if rf_ultimo else ""
            texto = (
                f"🏁 Fin de actividad en TG (por internet)\n"
                f"📢 TG {sesion['tg']} - {sesion['tg_nombre']}\n"
                f"👥 Participaron: {lista_calls}\n"
                f"{rf_linea}"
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

    tgs_locales = getattr(cfg, "tg_locales", [9])

    for rep in cfg.repeater:
        sio.emit("join", f"con_{rep}")
        print(f"📡 Monitoreando repetidora ID {rep}", flush=True)
    for tg in cfg.talkgroups:
        if tg in tgs_locales:
            print(f"⚠️ TG {tg} está en tg_locales; se omite monitoreo global por internet.", flush=True)
            continue
        sio.emit("join", f"dst_{tg}")
        print(f"📡 Monitoreando TG externo {tg}", flush=True)
    for tg_din in list(tgs_dinamicos_activos):
        if tg_din in tgs_locales:
            continue
        sio.emit("join", f"dst_{tg_din}")
        print(f"📡 Re-suscrito a TG dinámico activo {tg_din}", flush=True)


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
    sesion_id = llamada.get("SessionID", "")

    if evento == "Loss-Rate" and sesion_id:
        total = int(llamada.get("TotalCount") or 0)
        perdidos = int(llamada.get("LossCount") or 0)
        if total > 0:
            loss_por_sesion[sesion_id] = round((perdidos / total) * 100, 1)
            if len(loss_por_sesion) > 200:
                loss_por_sesion.pop(next(iter(loss_por_sesion)))
        return

    indicativo = llamada.get("SourceCall", "").strip()
    nombre = llamada.get("SourceName", "").strip()
    tg = int(llamada.get("DestinationID") or 0)
    tg_nombre = llamada.get("DestinationName", "").strip()
    rep_id = int(llamada.get("ContextID") or llamada.get("LinkID") or 0)
    rep_call = llamada.get("LinkCall", "").strip()
    slot = int(llamada.get("Slot") or 0)
    inicio = int(llamada.get("Start") or 0)
    fin = int(llamada.get("Stop") or 0)
    ruta = llamada.get("Route")
    total_paquetes = int(llamada.get("TotalCount") or 0)

    if evento != "Session-Stop" or not indicativo:
        return

    # Ignorar el Session-Stop preliminar del nodo (Route: None y TotalCount: 0) en Hytera Multi-Site
    if rep_id in cfg.repeater and ruta is None and total_paquetes == 0:
        return

    if indicativo in cfg.noisy_calls:
        return

    ahora = int(time.time())

    marca_tiempo = fin if fin > 0 else inicio
    if marca_tiempo > 0 and (ahora - marca_tiempo) > 60:
        return

    huella = sesion_id if sesion_id else (indicativo, tg, slot, inicio, fin)
    if huella in paquetes_vistos:
        return
    paquetes_vistos.append(huella)

    duracion = max(0, fin - inicio)
    hora_utc = datetime.fromtimestamp(inicio, tz=timezone.utc).strftime("%H:%M:%S")
    rf_txt = formatear_rf(llamada)
    usuario_txt = formatear_usuario(indicativo, nombre, rf_txt)

    t_solicitud = int(getattr(cfg, "tiempo_solicitud", 3))
    t_perdida = int(getattr(cfg, "tiempo_perdida_tg", 600))
    tgs_fijos = getattr(cfg, "tg_estaticos", [])
    tgs_locales = getattr(cfg, "tg_locales", [9])

    # 1. Tráfico originado en nuestra repetidora (RF)
    if rep_id in cfg.repeater:
        clave = f"rep_{rep_id}_ts{slot}"
        slot_txt = f"TS{slot}" if slot in (1, 2) else "Simplex"
        nombre_rep = rep_call if rep_call else f"ID {rep_id}"

        # Manejo de desconexión explícita con TG 4000
        if tg == 4000:
            actual = estado_ts.pop(clave, None)
            if actual and actual["tg"] not in tgs_fijos and actual["tg"] not in tgs_locales:
                tg_anterior = actual["tg"]
                desuscribir_tg_dinamico_si_libre(tg_anterior)
                lista_calls = ", ".join(actual["participantes"])
                rf_ultimo = actual.get("ultimo_rf", "")
                rf_linea = f"📶 Última señal: {rf_ultimo}\n" if rf_ultimo else ""
                texto = (
                    f"🔌 Desconexión manual de TG (TG 4000)\n"
                    f"🗼 Repetidora: {nombre_rep} | 🔀 {slot_txt}\n"
                    f"📢 TG liberado: {tg_anterior} - {actual['tg_nombre']}\n"
                    f"👤 Desconectó: {usuario_txt}\n"
                    f"👥 Resumen total: {lista_calls} ({actual['cambios']} cambios)\n"
                    f"{rf_linea}"
                    f"🕒 {hora_utc} UTC"
                )
                print(f"🔌 Desconexión manual TG 4000 en {nombre_rep} [{slot_txt}] liberó TG {tg_anterior}", flush=True)
                enviar_telegram(texto)
            elif cfg.verbose:
                print(f"ℹ️ TG 4000 enviado en {nombre_rep} [{slot_txt}] por {indicativo} (sin TG dinámico activo)", flush=True)
            return

        es_estatico = tg in tgs_fijos
        es_local = tg in tgs_locales
        accion_mensaje = None

        actual = estado_ts.get(clave)
        esta_libre = (actual is None) or ((ahora - actual["ultima_actividad_rf"]) >= t_perdida)

        if esta_libre or actual["tg"] != tg:
            if actual and actual["tg"] != tg and actual["tg"] not in tgs_fijos and actual["tg"] not in tgs_locales:
                tg_previo = actual["tg"]
                estado_ts.pop(clave, None)
                desuscribir_tg_dinamico_si_libre(tg_previo)

            if es_estatico or es_local:
                if duracion < cfg.min_duration:
                    return
                estado_ts[clave] = {
                    "estado": "CONFIRMADO",
                    "tg": tg,
                    "tg_nombre": tg_nombre,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "ultima_actividad_rf": ahora,
                    "participantes": [indicativo],
                    "cambios": 1,
                    "ultimo_rf": rf_txt,
                    "aviso_internet_enviado": False
                }
                accion_mensaje = "LOCAL_INICIO" if es_local else "ESTATICO_INICIO"
            else:
                nuevo_estado = "SOLICITADO" if duracion < t_solicitud else "CONFIRMADO"
                estado_ts[clave] = {
                    "estado": nuevo_estado,
                    "tg": tg,
                    "tg_nombre": tg_nombre,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "ultima_actividad_rf": ahora,
                    "participantes": [indicativo],
                    "cambios": 1,
                    "ultimo_rf": rf_txt,
                    "aviso_internet_enviado": False
                }
                suscribir_tg_dinamico(tg)
                accion_mensaje = "PEDIDO" if nuevo_estado == "SOLICITADO" else "CONFIRMACION_INICIAL"
        else:
            estado_previo = actual["estado"]
            actual["ultima_actividad"] = ahora
            actual["ultima_actividad_rf"] = ahora
            actual["cambios"] += 1
            if rf_txt:
                actual["ultimo_rf"] = rf_txt
            if indicativo not in actual["participantes"]:
                actual["participantes"].append(indicativo)

            if estado_previo == "SOLICITADO" and duracion >= t_solicitud:
                actual["estado"] = "CONFIRMADO"
                accion_mensaje = "CONFIRMACION"
            elif estado_previo == "QSO_FINALIZADO" and duracion >= t_solicitud:
                actual["estado"] = "CONFIRMADO"
                actual["aviso_internet_enviado"] = False
                accion_mensaje = "REANUDACION"

        if accion_mensaje == "PEDIDO":
            texto = (
                f"📡 Pedido de conexión a TG dinámico\n"
                f"🗼 Repetidora: {nombre_rep} | 🔀 {slot_txt}\n"
                f"📢 TG {tg} - {tg_nombre}\n"
                f"👤 {usuario_txt}\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"📡 Pedido de conexión: {indicativo} -> {nombre_rep} [{slot_txt}] TG {tg} ({duracion}s)", flush=True)
            enviar_telegram(texto)

        elif accion_mensaje in ("CONFIRMACION", "CONFIRMACION_INICIAL", "REANUDACION", "ESTATICO_INICIO", "LOCAL_INICIO"):
            titulos = {
                "CONFIRMACION": "✅ Confirmación de actividad (TG dinámico)",
                "CONFIRMACION_INICIAL": "🟢 Conexión y actividad iniciada (TG dinámico)",
                "REANUDACION": "▶️ Actividad reanudada en TG enlazado",
                "ESTATICO_INICIO": "🟢 Actividad iniciada (TG estático)",
                "LOCAL_INICIO": "🟢 Actividad iniciada (TG local)"
            }
            texto = (
                f"{titulos[accion_mensaje]}\n"
                f"🗼 Repetidora: {nombre_rep} | 🔀 {slot_txt}\n"
                f"📢 TG {tg} - {tg_nombre}\n"
                f"👤 {usuario_txt}\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"✅ {titulos[accion_mensaje]}: {indicativo} -> {nombre_rep} [{slot_txt}] TG {tg}", flush=True)
            enviar_telegram(texto)

        elif cfg.verbose:
            rf_log = f" [{rf_txt}]" if rf_txt else ""
            print(f"🎙️ Tráfico en {nombre_rep} [{slot_txt}] TG {tg}: {indicativo} ({duracion}s){rf_log}", flush=True)
        return

    # Ignorar cualquier tráfico de internet en TGs estrictamente locales
    if tg in tgs_locales:
        return

    # 2. Tráfico entrante desde internet hacia un TG dinámico actualmente enlazado en la repetidora
    if tg in tgs_dinamicos_activos and duracion >= cfg.min_duration:
        for clave, info in estado_ts.items():
            if info["tg"] == tg and (ahora - info["ultima_actividad_rf"]) < t_perdida:
                info["ultima_actividad"] = ahora
                info["cambios"] += 1
                if rf_txt:
                    info["ultimo_rf"] = rf_txt
                etiqueta_ext = f"{indicativo} (net)"
                if etiqueta_ext not in info["participantes"] and indicativo not in info["participantes"]:
                    info["participantes"].append(etiqueta_ext)

                if info["estado"] == "QSO_FINALIZADO":
                    info["estado"] = "CONFIRMADO"
                    info["aviso_internet_enviado"] = False

                if not info.get("aviso_internet_enviado", False):
                    info["aviso_internet_enviado"] = True
                    texto = (
                        f"🌐 Actividad en TG dinámico enlazado (por internet)\n"
                        f"🗼 Repetidora: {info['rep_nombre']} | 🔀 {info['slot_txt']}\n"
                        f"📢 TG {tg} - {tg_nombre or info['tg_nombre']}\n"
                        f"👤 {usuario_txt}\n"
                        f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
                    )
                    print(f"🌐 Tráfico internet en TG dinámico {tg} [{info['slot_txt']}]: {indicativo}", flush=True)
                    enviar_telegram(texto)
                elif cfg.verbose:
                    print(f"🌐 Cambio internet en TG dinámico {tg}: {indicativo} ({duracion}s)", flush=True)
        return

    # 3. Tráfico desde internet en los TGs fijos vigilados por configuración (cfg.talkgroups)
    if tg in cfg.talkgroups and duracion >= cfg.min_duration:
        clave_tg = f"tg_{tg}"
        es_nuevo = False
        if clave_tg not in sesiones_tg_externo:
            es_nuevo = True
            sesiones_tg_externo[clave_tg] = {
                "tg": tg,
                "tg_nombre": tg_nombre,
                "ultima_actividad": ahora,
                "participantes": [indicativo],
                "ultimo_rf": rf_txt
            }
        else:
            sesiones_tg_externo[clave_tg]["ultima_actividad"] = ahora
            if rf_txt:
                sesiones_tg_externo[clave_tg]["ultimo_rf"] = rf_txt
            if indicativo not in sesiones_tg_externo[clave_tg]["participantes"]:
                sesiones_tg_externo[clave_tg]["participantes"].append(indicativo)

        if es_nuevo:
            texto = (
                f"🌐 Actividad en TG (por internet)\n"
                f"📢 TG {tg} - {tg_nombre}\n"
                f"👤 {usuario_txt}\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"🔔 Actividad por internet en TG {tg}: {indicativo}", flush=True)
            enviar_telegram(texto)


if __name__ == "__main__":
    print("🚀 Iniciando monitor inteligente de estado de repetidora...", flush=True)
    bm_url = "https://" + "api.brandmeister.network"
    sio.connect(
        url=bm_url,
        socketio_path="/lh/socket.io",
        transports=["websocket"]
    )
    sio.wait()
