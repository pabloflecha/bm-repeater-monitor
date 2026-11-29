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
    ber = llamada.get("BER")

    partes = []
    if rssi is not None and rssi != 0:
        s_txt = rssi_a_escala_s(rssi)
        if s_txt:
            partes.append(f"Señal: {s_txt} ({rssi} dBm)")
        else:
            partes.append(f"RSSI: {rssi} dBm")
    if ber is not None and (rssi not in (None, 0) or ber != 0):
        partes.append(f"BER: {ber}%")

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


def vigilar_timeouts():
    print("⏱️ Vigilante de estados (Estáticos + Dinámicos) iniciado.", flush=True)
    while True:
        sio.sleep(5)
        t_fin_qso = int(getattr(cfg, "tiempo_fin_qso", 180))
        t_perdida = int(getattr(cfg, "tiempo_perdida_tg", 600))
        t_cierre = t_perdida + 60
        tgs_fijos = getattr(cfg, "tg_estaticos", [])
        ahora = int(time.time())

        ts_fin_qso = []
        ts_liberados = []
        tgs_cerrados = []

        for clave in list(estado_ts.keys()):
            info = estado_ts[clave]
            inactividad = ahora - info["ultima_actividad"]
            es_estatico = info["tg"] in tgs_fijos

            # Si es TG estático: solo cierra el QSO y borra la sesión sin avisar desconexión
            if es_estatico:
                if inactividad >= t_fin_qso:
                    ts_fin_qso.append(estado_ts.pop(clave))
            else:
                # Si es TG dinámico: aplica los 2 tiempos (Fin de QSO + Desconexión total)
                if inactividad >= t_cierre:
                    ts_liberados.append(estado_ts.pop(clave))
                elif info["estado"] == "CONFIRMADO" and inactividad >= t_fin_qso:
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
            estado_enlace = "TG estático permanece conectado" if info["tg"] in tgs_fijos else "TG dinámico aún enlazado"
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
                f"🏁 Fin de actividad en TG externo\n"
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

    for rep in cfg.repeater:
        sio.emit("join", f"con_{rep}")
        print(f"📡 Monitoreando repetidora ID {rep}", flush=True)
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

    marca_tiempo = fin if fin > 0 else inicio
    if marca_tiempo > 0 and (ahora - marca_tiempo) > 60:
        return

    huella = (indicativo, tg, slot, inicio, fin)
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

    if rep_id in cfg.repeater:
        clave = f"rep_{rep_id}_ts{slot}"
        slot_txt = f"TS{slot}" if slot in (1, 2) else "Simplex"
        nombre_rep = rep_call if rep_call else f"ID {rep_id}"
        es_estatico = tg in tgs_fijos
        accion_mensaje = None

        actual = estado_ts.get(clave)
        esta_libre = (actual is None) or ((ahora - actual["ultima_actividad"]) >= t_perdida)

        if esta_libre or actual["tg"] != tg:
            # Si el TG es estático y dura >= min_duration, entra directo como actividad iniciada
            if es_estatico:
                if duracion < cfg.min_duration:
                    return
                estado_ts[clave] = {
                    "estado": "CONFIRMADO",
                    "tg": tg,
                    "tg_nombre": tg_nombre,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "participantes": [indicativo],
                    "cambios": 1,
                    "ultimo_rf": rf_txt
                }
                accion_mensaje = "ESTATICO_INICIO"
            else:
                nuevo_estado = "SOLICITADO" if duracion < t_solicitud else "CONFIRMADO"
                estado_ts[clave] = {
                    "estado": nuevo_estado,
                    "tg": tg,
                    "tg_nombre": tg_nombre,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "participantes": [indicativo],
                    "cambios": 1,
                    "ultimo_rf": rf_txt
                }
                accion_mensaje = "PEDIDO" if nuevo_estado == "SOLICITADO" else "CONFIRMACION_INICIAL"
        else:
            estado_previo = actual["estado"]
            actual["ultima_actividad"] = ahora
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

        elif accion_mensaje in ("CONFIRMACION", "CONFIRMACION_INICIAL", "REANUDACION", "ESTATICO_INICIO"):
            titulos = {
                "CONFIRMACION": "✅ Confirmación de actividad (TG dinámico)",
                "CONFIRMACION_INICIAL": "🟢 Conexión y actividad iniciada (TG dinámico)",
                "REANUDACION": "▶️ Actividad reanudada en TG enlazado",
                "ESTATICO_INICIO": "🟢 Actividad iniciada (TG estático)"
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
                f"📻 Actividad en TG (Repetidora desconectada)\n"
                f"📢 TG {tg} - {tg_nombre}\n"
                f"👤 {usuario_txt}\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"🔔 Actividad externa en TG {tg}: {indicativo}", flush=True)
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
