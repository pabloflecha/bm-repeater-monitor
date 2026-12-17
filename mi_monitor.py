import socketio
import json
import requests
import signal
import sys
import time
from collections import deque
from datetime import datetime, timezone
import config as cfg
import db

sio = socketio.Client(reconnection=True)

estado_ts = {}
sesiones_tg_externo = {}
loss_por_sesion = {}
tgs_dinamicos_activos = set()
paquetes_vistos = deque(maxlen=500)
sesiones_start_vistas = {}
vigilante_iniciado = False

# Caches y estado de enlaces confirmados vía API v2 de BrandMeister
rep_nombres_cache = {}
tg_nombres_cache = {}
tgs_enlazados_bm = {}
ultimo_sync_api_bm = 0

# Estado de salud / demora del feed de BrandMeister
conectado_en = 0
bm_en_falla = False
bm_falla_desde = 0
bm_ultimo_lag = 0
bm_paquetes_demorados = 0
bm_ultimo_detalle = ""
bm_ultimo_sync_db = 0

# Auto-calibración de corrimiento fijo de reloj en el Master de BrandMeister
bm_clock_offset = 0
bm_offset_candidato = 0
bm_offset_candidato_en = 0


def obtener_bm_api_key():
    return (getattr(cfg, "bm_api_key", "") or "").strip()


def formatear_duracion_humana(segundos):
    segundos = max(0, int(segundos))
    if segundos < 60:
        return f"{segundos}s"
    minutos, seg = divmod(segundos, 60)
    if minutos < 60:
        return f"{minutos}m {seg}s"
    horas, minutos = divmod(minutos, 60)
    return f"{horas}h {minutos}m"


def clasificar_tg(tg, tgs_fijos, tgs_locales):
    if tg in tgs_locales:
        return "LOCAL"
    if tg in tgs_fijos:
        return "ESTATICO"
    return "DINAMICO"


def obtener_info_repetidora_bm(rep_id):
    rep_id = int(rep_id)
    if rep_id in rep_nombres_cache and rep_nombres_cache[rep_id]:
        return rep_nombres_cache[rep_id]
    try:
        url = f"https://api.brandmeister.network/v2/device/{rep_id}"
        r = requests.get(url, timeout=6)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict):
                callsign = (data.get("callsign") or "").strip()
                if callsign:
                    rep_nombres_cache[rep_id] = callsign
                    db.actualizar_nombre_repetidora(rep_id, callsign)
                    return callsign
    except Exception as e:
        if getattr(cfg, "verbose", False):
            print(f"[Info BM device {rep_id}] {e}", flush=True)
    return rep_nombres_cache.get(rep_id) or f"ID {rep_id}"


def obtener_nombre_tg_bm(tg):
    tg = int(tg or 0)
    if tg <= 0:
        return ""
    if tg in tg_nombres_cache:
        return tg_nombres_cache[tg]
    try:
        url = f"https://api.brandmeister.network/v2/talkgroup/{tg}"
        r = requests.get(url, timeout=5)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict):
                nombre = (data.get("Name") or data.get("name") or "").strip()
                tg_nombres_cache[tg] = nombre
                return nombre
    except Exception:
        pass
    tg_nombres_cache[tg] = ""
    return ""


def consultar_enlaces_bm_rep(rep_id):
    """
    Consulta GET /v2/device/{rep_id}/talkgroup en BrandMeister.
    Devuelve (True, {slot: [tg1, tg2, ...]}) si la API respondió correctamente,
    o (False, {}) si hubo error de red/HTTP.
    """
    rep_id = int(rep_id)
    tgs_locales = getattr(cfg, "tg_locales", [9])
    try:
        url = f"https://api.brandmeister.network/v2/device/{rep_id}/talkgroup"
        r = requests.get(url, timeout=6)
        if r.status_code != 200:
            if getattr(cfg, "verbose", False):
                print(f"[API BM talkgroup {rep_id}] HTTP {r.status_code}", flush=True)
            return False, {}
        lista = r.json()
        if not isinstance(lista, list):
            return False, {}
    except Exception as e:
        if getattr(cfg, "verbose", False):
            print(f"[Error API BM talkgroup {rep_id}] {e}", flush=True)
        return False, {}

    enlaces_por_slot = {}
    for item in lista:
        if not isinstance(item, dict):
            continue
        try:
            tg = int(item.get("talkgroup") or 0)
            slot = int(item.get("slot") or 0)
        except (TypeError, ValueError):
            continue
        if tg <= 0 or tg in tgs_locales:
            continue
        enlaces_por_slot.setdefault(slot, [])
        if tg not in enlaces_por_slot[slot]:
            enlaces_por_slot[slot].append(tg)

    return True, enlaces_por_slot


def elegir_tg_principal_slot(lista_tgs, clave):
    if not lista_tgs:
        return 0
    ctrl = db.obtener_control_enlace(clave)
    if ctrl and int(ctrl.get("tg") or 0) in lista_tgs:
        return int(ctrl["tg"])
    return int(lista_tgs[-1])


def desvincular_tg_bm_api(rep_id, slot, tg, hacer_drop=True):
    """
    Elimina un TG de la configuración del repetidor en BrandMeister (DELETE)
    y fuerza dropDynamicGroups en el slot indicado.
    Protege automáticamente cualquier TG listado en cfg.tg_estaticos.
    """
    api_key = obtener_bm_api_key()
    if not api_key:
        return False

    tgs_fijos = set(getattr(cfg, "tg_estaticos", []))
    rep_id = int(rep_id)
    slot = int(slot)
    tg = int(tg)

    if tg in tgs_fijos:
        print(f"🛡️ TG {tg} está en tg_estaticos; se omite borrado en API BM.", flush=True)
        return False

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
    }
    ok_del = False
    try:
        url_del = f"https://api.brandmeister.network/v2/device/{rep_id}/talkgroup/{slot}/{tg}"
        r = requests.delete(url_del, headers=headers, timeout=8)
        ok_del = r.status_code in (200, 201, 204, 404)
        if not ok_del:
            print(f"[Error API BM DELETE {rep_id} TS{slot} TG {tg}] HTTP {r.status_code}: {r.text}", flush=True)
    except Exception as e:
        print(f"[Error red API BM DELETE] {e}", flush=True)

    if hacer_drop:
        try:
            url_drop = f"https://api.brandmeister.network/v2/device/{rep_id}/action/dropDynamicGroups/{slot}"
            requests.get(url_drop, headers=headers, timeout=8)
        except Exception as e:
            if getattr(cfg, "verbose", False):
                print(f"[Aviso dropDynamicGroups {rep_id} TS{slot}] {e}", flush=True)

    return ok_del


def verificar_controles_web_expirados(ahora):
    api_key = obtener_bm_api_key()
    expirados = db.obtener_controles_expirados(ahora)
    if not expirados:
        return

    tgs_fijos = set(getattr(cfg, "tg_estaticos", []))
    tgs_locales = getattr(cfg, "tg_locales", [9])
    hora_actual_utc = datetime.fromtimestamp(ahora, tz=timezone.utc).strftime("%H:%M:%S")

    for ctrl in expirados:
        # No cortar en medio de una transmisión en vivo
        if int(ctrl.get("tx_activo") or 0) == 1:
            continue

        clave = ctrl["clave"]
        rep_id = int(ctrl["rep_id"])
        slot = int(ctrl["slot"])
        tg = int(ctrl["tg"])
        slot_txt = ctrl.get("slot_txt") or (f"TS{slot}" if slot in (1, 2) else "Simplex")
        rep_nombre = ctrl.get("rep_nombre") or obtener_info_repetidora_bm(rep_id)
        tg_nombre = (ctrl.get("tg_nombre") or ctrl.get("vivo_tg_nombre") or obtener_nombre_tg_bm(tg)).strip()

        db.eliminar_control_enlace(clave)
        estado_ts.pop(clave, None)
        tgs_enlazados_bm.pop((rep_id, slot), None)
        desuscribir_tg_dinamico_si_libre(tg)

        if api_key and tg not in tgs_fijos:
            desvincular_tg_bm_api(rep_id, slot, tg, hacer_drop=True)

        # Verificar si en ese slot quedó algún TG estático subyacente
        ok_api, enlaces_rep = consultar_enlaces_bm_rep(rep_id)
        tgs_restantes = enlaces_rep.get(slot, []) if ok_api else []
        tg_remanente = elegir_tg_principal_slot(tgs_restantes, clave)

        if tg_remanente > 0:
            tgs_enlazados_bm[(rep_id, slot)] = tg_remanente
            db.sincronizar_slot_enlazado(
                clave=clave,
                rep_id=rep_id,
                rep_nombre=rep_nombre,
                slot=slot,
                slot_txt=slot_txt,
                tg=tg_remanente,
                tg_nombre=obtener_nombre_tg_bm(tg_remanente),
                tg_tipo=clasificar_tg(tg_remanente, tgs_fijos, tgs_locales),
                mantener_rueda=False,
                forzar=True,
            )
        else:
            db.marcar_slot_libre(
                clave,
                rep_id=rep_id,
                rep_nombre=rep_nombre,
                slot=slot,
                slot_txt=slot_txt,
            )

        if api_key and tg not in tgs_fijos:
            tg_label = f"{tg} - {tg_nombre}" if tg_nombre else str(tg)
            texto = (
                f"⏱️ Desconexión automática por inactividad (Control Web)\n"
                f"🗼 Repetidora: {rep_nombre} | 🔀 {slot_txt}\n"
                f"📢 TG liberado: {tg_label}\n"
                f"🕒 {hora_actual_utc} UTC"
            )
            print(f"⏱️ Control Web expirado en {rep_nombre} [{slot_txt}]: TG {tg} liberado", flush=True)
            enviar_telegram(texto)


def procesar_liberacion_dinamica(info, enlaces_actuales_rep=None, motivo_extra=""):
    """
    Ejecuta la liberación confirmada de un TG dinámico: notifica por Telegram,
    guarda resumen si corresponde, desuscribe el TG y actualiza el Live View
    (dejando el slot LIBRE o ENLAZADO si BM ya lo conectó a otro TG).
    """
    tgs_fijos = getattr(cfg, "tg_estaticos", [])
    tgs_locales = getattr(cfg, "tg_locales", [9])
    retencion_horas = int(getattr(cfg, "historico_horas", 48))

    desuscribir_tg_dinamico_si_libre(info["tg"])

    rep_id = int(info.get("rep_id", 0))
    slot = int(info.get("slot", 0))
    tg_reemplazo = 0
    if isinstance(enlaces_actuales_rep, dict):
        lista_slot = enlaces_actuales_rep.get(slot, [])
        for cand in lista_slot:
            if int(cand) > 0 and int(cand) != info["tg"]:
                tg_reemplazo = int(cand)
                break

    hora_fin = datetime.fromtimestamp(info["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
    lista_calls = ", ".join(info["participantes"])
    rf_ultimo = info.get("ultimo_rf", "")
    rf_linea = f"📶 Última señal: {rf_ultimo}\n" if rf_ultimo else ""

    if tg_reemplazo > 0:
        nombre_reemplazo = obtener_nombre_tg_bm(tg_reemplazo)
        reemplazo_txt = f"{tg_reemplazo} - {nombre_reemplazo}" if nombre_reemplazo else str(tg_reemplazo)
        estado_slot_linea = f"🔄 Nuevo enlace en {info['slot_txt']}: TG {reemplazo_txt}\n"
    else:
        estado_slot_linea = ""

    motivo_linea = f"ℹ️ {motivo_extra}\n" if motivo_extra else ""
    texto = (
        f"🔌 Conexión finalizada con TG (Canal libre)\n"
        f"🗼 Repetidora: {info['rep_nombre']} | 🔀 {info['slot_txt']}\n"
        f"📢 TG liberado: {info['tg']} - {info['tg_nombre']}\n"
        f"{estado_slot_linea}"
        f"{motivo_linea}"
        f"👥 Resumen total: {lista_calls} ({info['cambios']} cambios)\n"
        f"{rf_linea}"
        f"🕒 Último PTT: {hora_fin} UTC"
    )
    print(f"🔌 {info['rep_nombre']} [{info['slot_txt']}] liberó TG {info['tg']}", flush=True)
    enviar_telegram(texto)

    try:
        if tg_reemplazo > 0:
            tg_tipo_nuevo = clasificar_tg(tg_reemplazo, tgs_fijos, tgs_locales)
            if tg_tipo_nuevo == "DINAMICO":
                suscribir_tg_dinamico(tg_reemplazo)
            db.sincronizar_slot_enlazado(
                clave=info["clave"],
                rep_id=rep_id,
                rep_nombre=info["rep_nombre"],
                slot=slot,
                slot_txt=info["slot_txt"],
                tg=tg_reemplazo,
                tg_nombre=obtener_nombre_tg_bm(tg_reemplazo),
                tg_tipo=tg_tipo_nuevo,
                mantener_rueda=False,
                forzar=True,
            )
        else:
            db.marcar_slot_libre(
                info["clave"],
                rep_id=rep_id,
                rep_nombre=info["rep_nombre"],
                slot=slot,
                slot_txt=info["slot_txt"],
            )

        if info["cambios"] > info.get("cambios_guardados", 0):
            tipo_ev_lib = (
                "TG dinámico (Solicitud)"
                if info["estado"] == "SOLICITADO"
                else "TG dinámico (Canal libre)"
            )
            db.guardar_resumen_qso(
                timestamp_fin=info["ultima_actividad"],
                hora_utc=hora_fin,
                tipo_evento=tipo_ev_lib,
                rep_nombre=info["rep_nombre"],
                slot_txt=info["slot_txt"],
                tg=info["tg"],
                tg_nombre=info["tg_nombre"],
                participantes=info["participantes"],
                cambios=info["cambios"],
                ultimo_rf=rf_ultimo,
                retencion_horas=retencion_horas,
            )
    except Exception as e:
        print(f"[Error DB liberación] {e}", flush=True)


def sincronizar_enlaces_bm(forzar=False):
    global ultimo_sync_api_bm
    ahora = int(time.time())
    intervalo = int(getattr(cfg, "bm_api_sync_segundos", 60))
    tgs_fijos = getattr(cfg, "tg_estaticos", [])
    tgs_locales = getattr(cfg, "tg_locales", [9])

    if intervalo <= 0:
        return

    if not forzar and (ahora - ultimo_sync_api_bm) < intervalo:
        return

    ultimo_sync_api_bm = ahora

    for rep_id in cfg.repeater:
        rep_id = int(rep_id)
        rep_nombre = obtener_info_repetidora_bm(rep_id)
        ok, enlaces_por_slot = consultar_enlaces_bm_rep(rep_id)
        if not ok:
            continue

        slots_a_revisar = [1, 2]
        if 0 in enlaces_por_slot:
            slots_a_revisar.append(0)

        for slot in slots_a_revisar:
            clave = f"rep_{rep_id}_ts{slot}"
            slot_txt = f"TS{slot}" if slot in (1, 2) else "Simplex"
            lista_tgs_slot = enlaces_por_slot.get(slot, [])
            tg_bm = elegir_tg_principal_slot(lista_tgs_slot, clave)
            info_activa = estado_ts.get(clave)
            ctrl_web = db.obtener_control_enlace(clave)

            if tg_bm > 0:
                tgs_enlazados_bm[(rep_id, slot)] = tg_bm
            else:
                tgs_enlazados_bm.pop((rep_id, slot), None)

            # Si había un control web activo hace >= 15s y ya no está en BM (ej. borrado desde SelfCare)
            if ctrl_web and (ahora - int(ctrl_web.get("creado_en") or 0)) >= 15:
                if int(ctrl_web["tg"]) not in lista_tgs_slot:
                    db.eliminar_control_enlace(clave)
                    desuscribir_tg_dinamico_si_libre(int(ctrl_web["tg"]))
                    ctrl_web = None

            # Nota: GET /v2/device/{id}/talkgroup solo lista TGs estáticos (y los creados vía POST
            # por Control Web), NO los dinámicos activados por RF. Si hay un dinámico activo en estado_ts,
            # respetamos su temporizador propio (tiempo_perdida_tg) y no lo pisamos como libre.

            if tg_bm > 0:
                tg_tipo = clasificar_tg(tg_bm, tgs_fijos, tgs_locales)

                if tg_tipo == "DINAMICO" or (ctrl_web and int(ctrl_web["tg"]) == tg_bm):
                    suscribir_tg_dinamico(tg_bm)

                if info_activa and info_activa["estado"] in ("CONFIRMADO", "SOLICITADO"):
                    continue

                tg_nombre = ""
                if ctrl_web and int(ctrl_web["tg"]) == tg_bm and ctrl_web.get("tg_nombre"):
                    tg_nombre = ctrl_web["tg_nombre"]
                if not tg_nombre and info_activa and info_activa["tg"] == tg_bm and info_activa.get("tg_nombre"):
                    tg_nombre = info_activa["tg_nombre"]
                if not tg_nombre:
                    tg_nombre = obtener_nombre_tg_bm(tg_bm)

                mantener_rueda = bool(
                    info_activa
                    and info_activa["tg"] == tg_bm
                    and info_activa.get("participantes")
                )
                try:
                    db.sincronizar_slot_enlazado(
                        clave=clave,
                        rep_id=rep_id,
                        rep_nombre=rep_nombre,
                        slot=slot,
                        slot_txt=slot_txt,
                        tg=tg_bm,
                        tg_nombre=tg_nombre,
                        tg_tipo=tg_tipo,
                        mantener_rueda=mantener_rueda,
                        forzar=(info_activa is None),
                    )
                except Exception as e:
                    print(f"[Error DB sync enlace BM] {e}", flush=True)
            else:
                # Si hay un TG dinámico en seguimiento por RF (SOLICITADO, CONFIRMADO o QSO_FINALIZADO),
                # no marcar el slot libre hasta que venza tiempo_perdida_tg o envíen TG 4000.
                if info_activa and info_activa["estado"] in ("CONFIRMADO", "SOLICITADO", "QSO_FINALIZADO"):
                    continue
                try:
                    db.marcar_slot_libre(
                        clave,
                        rep_id=rep_id,
                        rep_nombre=rep_nombre,
                        slot=slot,
                        slot_txt=slot_txt,
                    )
                except Exception as e:
                    print(f"[Error DB liberar slot sin enlace] {e}", flush=True)


def ajustar_lag_reloj_master(lag_bruto, evento, rep_id, ahora):
    """
    Detecta si el servidor Master de BrandMeister tiene un corrimiento fijo de reloj
    (ej. +1200s constantes en Start/Stop respecto al reloj NTP de la Raspberry Pi)
    y lo descuenta para no descartar transmisiones en vivo ni disparar falsas alarmas.
    """
    global bm_clock_offset, bm_offset_candidato, bm_offset_candidato_en

    # Si el Master volvió a hora normal (lag_bruto cerca de 0), limpiar offset
    if bm_clock_offset > 0 and lag_bruto < (bm_clock_offset - 60):
        print(f"🕒 Reloj del Master BrandMeister re-sincronizado (offset previo {bm_clock_offset}s eliminado).", flush=True)
        bm_clock_offset = 0
        bm_offset_candidato = 0

    # Calibrar offset solo con eventos Session-Start en vivo de nuestra propia repetidora
    if evento == "Session-Start" and rep_id in cfg.repeater and 120 <= lag_bruto <= 7200:
        if bm_clock_offset == 0:
            if (
                bm_offset_candidato > 0
                and (ahora - bm_offset_candidato_en) <= 1800
                and abs(lag_bruto - bm_offset_candidato) <= 15
            ):
                bm_clock_offset = int(round((lag_bruto + bm_offset_candidato) / 2))
                bm_offset_candidato = 0
                print(
                    f"🕒 Corrimiento fijo de reloj detectado en Master BM: +{bm_clock_offset}s (se compensará automáticamente).",
                    flush=True,
                )
            else:
                bm_offset_candidato = lag_bruto
                bm_offset_candidato_en = ahora

    if bm_clock_offset > 0 and abs(lag_bruto - bm_clock_offset) <= 90:
        return max(0, lag_bruto - bm_clock_offset)

    return lag_bruto


def guardar_qso_pendientes_al_salir():
    """
    Volcar a historico_qso cualquier QSO activo en memoria antes de reiniciar/detener
    el servicio, evitando perder registros si se reinicia antes de tiempo_fin_qso.
    """
    tgs_fijos = getattr(cfg, "tg_estaticos", [])
    tgs_locales = getattr(cfg, "tg_locales", [9])
    retencion_horas = int(getattr(cfg, "historico_horas", 48))

    for clave, info in list(estado_ts.items()):
        if info.get("cambios", 0) <= info.get("cambios_guardados", 0):
            continue
        hora_fin = datetime.fromtimestamp(info["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
        if info["tg"] in tgs_locales:
            tipo_evento = "TG local (solo RF)"
        elif info["tg"] in tgs_fijos:
            tipo_evento = "TG estático"
        elif info["estado"] == "SOLICITADO":
            tipo_evento = "TG dinámico (Solicitud)"
        else:
            tipo_evento = "TG dinámico (Fin de QSO)"
        try:
            db.guardar_resumen_qso(
                timestamp_fin=info["ultima_actividad"],
                hora_utc=hora_fin,
                tipo_evento=tipo_evento,
                rep_nombre=info["rep_nombre"],
                slot_txt=info["slot_txt"],
                tg=info["tg"],
                tg_nombre=info["tg_nombre"],
                participantes=info["participantes"],
                cambios=info["cambios"],
                ultimo_rf=info.get("ultimo_rf", ""),
                retencion_horas=retencion_horas,
            )
            info["cambios_guardados"] = info["cambios"]
        except Exception as e:
            print(f"[Error guardando QSO al salir] {e}", flush=True)


def _manejar_senal_salida(signum, frame):
    print("🛑 Deteniendo monitor y guardando QSOs pendientes en histórico...", flush=True)
    guardar_qso_pendientes_al_salir()
    sys.exit(0)


def evaluar_salud_bm(lag, max_lag, tg, indicativo, ahora):
    global bm_en_falla, bm_falla_desde, bm_ultimo_lag, bm_paquetes_demorados, bm_ultimo_detalle, bm_ultimo_sync_db

    if max_lag <= 0:
        return True

    en_gracia_reconexion = (ahora - conectado_en) < 10
    hora_actual_utc = datetime.fromtimestamp(ahora, tz=timezone.utc).strftime("%H:%M:%S")

    # 1. Paquete excede el tiempo de lag aceptable
    if lag > max_lag:
        if en_gracia_reconexion:
            if getattr(cfg, "verbose", False):
                print(f"ℹ️ Paquete en caché al reconectar descartado (Lag +{lag}s): TG {tg} ({indicativo})", flush=True)
            return False

        detalle = f"TG {tg} ({indicativo})"
        if not bm_en_falla:
            bm_en_falla = True
            bm_falla_desde = ahora
            bm_ultimo_lag = lag
            bm_paquetes_demorados = 1
            bm_ultimo_detalle = detalle
            bm_ultimo_sync_db = ahora

            try:
                db.actualizar_estado_bm(
                    en_falla=True,
                    lag_segundos=lag,
                    max_lag_segundos=max_lag,
                    falla_desde=bm_falla_desde,
                    ultimo_detalle=detalle,
                    paquetes_demorados=bm_paquetes_demorados,
                )
            except Exception as e:
                print(f"[Error DB estado BM] {e}", flush=True)

            texto = (
                f"⚠️ Falla / Demora detectada en BrandMeister\n"
                f"⏱️ Retraso observado: +{lag} seg (límite: {max_lag} seg)\n"
                f"📡 Detectado en: {detalle}\n"
                f"ℹ️ Se descartarán eventos atrasados hasta que la red se normalice.\n"
                f"🕒 {hora_actual_utc} UTC"
            )
            print(f"⚠️ Falla/Demora en BM detectada: Lag +{lag}s > {max_lag}s ({detalle})", flush=True)
            enviar_telegram(texto)
        else:
            bm_paquetes_demorados += 1
            bm_ultimo_lag = lag
            bm_ultimo_detalle = detalle

            if (ahora - bm_ultimo_sync_db) >= 3:
                bm_ultimo_sync_db = ahora
                try:
                    db.actualizar_estado_bm(
                        en_falla=True,
                        lag_segundos=lag,
                        max_lag_segundos=max_lag,
                        falla_desde=bm_falla_desde,
                        ultimo_detalle=detalle,
                        paquetes_demorados=bm_paquetes_demorados,
                    )
                except Exception as e:
                    print(f"[Error DB estado BM] {e}", flush=True)

            if getattr(cfg, "verbose", False) or bm_paquetes_demorados % 10 == 0:
                print(f"⚠️ BM sigue con demora: Lag +{lag}s (descartados: {bm_paquetes_demorados})", flush=True)

        return False

    # 2. Paquete dentro del tiempo aceptable: verificar si estábamos en falla
    if bm_en_falla:
        umbral_normalizacion = max(15, int(max_lag * 0.75))
        if lag <= umbral_normalizacion:
            duracion_falla = ahora - bm_falla_desde
            descartados_totales = bm_paquetes_demorados
            lag_actual = max(0, lag)

            bm_en_falla = False
            bm_falla_desde = 0
            bm_ultimo_lag = lag_actual
            bm_paquetes_demorados = 0
            bm_ultimo_detalle = ""
            bm_ultimo_sync_db = ahora

            try:
                db.actualizar_estado_bm(
                    en_falla=False,
                    lag_segundos=lag_actual,
                    max_lag_segundos=max_lag,
                    falla_desde=0,
                    ultimo_detalle="",
                    paquetes_demorados=0,
                )
            except Exception as e:
                print(f"[Error DB normalización BM] {e}", flush=True)

            dur_txt = formatear_duracion_humana(duracion_falla)
            texto = (
                f"✅ Servicio BrandMeister normalizado\n"
                f"⏱️ Lag actual: {lag_actual} seg\n"
                f"⏳ Duración de la incidencia: {dur_txt} ({descartados_totales} paquetes descartados)\n"
                f"🕒 {hora_actual_utc} UTC"
            )
            print(f"✅ BrandMeister normalizado (Lag {lag_actual}s, duración {dur_txt})", flush=True)
            enviar_telegram(texto)

    return True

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
    sigue_enlazado_bm = any(tg_bm == tg for tg_bm in tgs_enlazados_bm.values())
    controles = db.obtener_todos_controles()
    sigue_control_web = any(int(c.get("tg") or 0) == tg for c in controles.values())
    if not sigue_en_uso and not sigue_enlazado_bm and not sigue_control_web:
        tgs_dinamicos_activos.discard(tg)
        try:
            sio.emit("leave", f"dst_{tg}")
            print(f"➖ Desuscrito de TG dinámico {tg}", flush=True)
        except Exception as e:
            print(f"[Error desuscribiendo TG {tg}] {e}", flush=True)


def vigilar_timeouts():
    print("⏱️ Vigilante de estados (Estáticos + Dinámicos + Locales + API BM) iniciado.", flush=True)
    ciclos = 0
    while True:
        sio.sleep(5)
        ciclos += 1
        t_fin_qso = int(getattr(cfg, "tiempo_fin_qso", 180))
        t_perdida = int(getattr(cfg, "tiempo_perdida_tg", 600))
        t_cierre = t_perdida + 60
        retencion_horas = int(getattr(cfg, "historico_horas", 48))
        max_lag = int(getattr(cfg, "max_lag_segundos", 60))
        api_sync_hab = int(getattr(cfg, "bm_api_sync_segundos", 60)) > 0
        tgs_fijos = getattr(cfg, "tg_estaticos", [])
        tgs_locales = getattr(cfg, "tg_locales", [9])
        ahora = int(time.time())

        try:
            db.limpiar_tx_colgados(180)
            verificar_controles_web_expirados(ahora)
            if ciclos % 6 == 0 and not bm_en_falla:
                db.actualizar_estado_bm(
                    en_falla=False,
                    lag_segundos=bm_ultimo_lag,
                    max_lag_segundos=max_lag,
                )
            if ciclos % 60 == 0:
                db.purgar_historico(retencion_horas)
        except Exception as e:
            print(f"[Error DB mantenimiento] {e}", flush=True)

        try:
            ts_fin_qso = []
            ts_liberados = []
            tgs_cerrados = []
            cache_consultas_rep = {}

            for clave in list(estado_ts.keys()):
                info = estado_ts[clave]
                inactividad_rf = ahora - info["ultima_actividad_rf"]
                inactividad_total = ahora - info["ultima_actividad"]
                ctrl_web = db.obtener_control_enlace(clave)
                es_controlado_web = bool(ctrl_web and int(ctrl_web.get("tg") or 0) == info["tg"])
                es_sin_desconexion = (info["tg"] in tgs_fijos) or (info["tg"] in tgs_locales) or es_controlado_web

                if es_sin_desconexion:
                    if inactividad_total >= t_fin_qso:
                        cerrado = estado_ts.pop(clave)
                        cerrado["clave"] = clave
                        cerrado["liberar_vivo"] = True
                        ts_fin_qso.append(cerrado)
                else:
                    # 1. Al cumplirse el tiempo de inactividad RF del TG dinámico (tiempo_perdida_tg + 60s)
                    if inactividad_rf >= t_cierre:
                        rep_id_ev = int(info.get("rep_id", 0))
                        slot_ev = int(info.get("slot", 0))
                        enlaces_rep = None

                        if api_sync_hab and rep_id_ev > 0:
                            if rep_id_ev not in cache_consultas_rep:
                                cache_consultas_rep[rep_id_ev] = consultar_enlaces_bm_rep(rep_id_ev)
                            ok_api, enlaces_rep_api = cache_consultas_rep[rep_id_ev]
                            if ok_api:
                                enlaces_rep = enlaces_rep_api
                                lista_slot = enlaces_rep.get(slot_ev, [])
                                tg_prin = elegir_tg_principal_slot(lista_slot, clave)
                                if tg_prin > 0:
                                    tgs_enlazados_bm[(rep_id_ev, slot_ev)] = tg_prin
                                else:
                                    tgs_enlazados_bm.pop((rep_id_ev, slot_ev), None)

                                # Si el TG sigue presente en la lista estática de BM (ej. Control Web), no liberarlo
                                if info["tg"] in lista_slot:
                                    continue

                        liberado = estado_ts.pop(clave)
                        liberado["clave"] = clave
                        liberado["enlaces_actuales_rep"] = enlaces_rep
                        liberado["motivo_extra"] = ""
                        ts_liberados.append(liberado)

                    # 2. Fin de QSO hablado (el TG sigue enlazado pero terminó la charla)
                    elif info["estado"] == "CONFIRMADO" and inactividad_total >= t_fin_qso:
                        info["estado"] = "QSO_FINALIZADO"
                        info["cambios_guardados"] = info["cambios"]
                        copia = dict(info)
                        copia["clave"] = clave
                        copia["liberar_vivo"] = False
                        ts_fin_qso.append(copia)

            for clave in list(sesiones_tg_externo.keys()):
                sesion = sesiones_tg_externo[clave]
                if (ahora - sesion["ultima_actividad"]) >= t_fin_qso:
                    cerrada = sesiones_tg_externo.pop(clave)
                    cerrada["clave"] = clave
                    tgs_cerrados.append(cerrada)

            for info in ts_fin_qso:
                hora_fin = datetime.fromtimestamp(info["ultima_actividad"], tz=timezone.utc).strftime("%H:%M:%S")
                lista_calls = ", ".join(info["participantes"])
                rf_ultimo = info.get("ultimo_rf", "")
                rf_linea = f"📶 Última señal: {rf_ultimo}\n" if rf_ultimo else ""
                ctrl_web = db.obtener_control_enlace(info["clave"])
                es_ctrl_web = bool(ctrl_web and int(ctrl_web.get("tg") or 0) == info["tg"])

                if info["tg"] in tgs_locales:
                    estado_enlace = "TG local (solo RF)"
                    tipo_evento = "TG local (solo RF)"
                elif info["tg"] in tgs_fijos:
                    estado_enlace = "TG estático permanece conectado"
                    tipo_evento = "TG estático"
                elif es_ctrl_web:
                    estado_enlace = "TG enlazado por Control Web"
                    tipo_evento = "TG Control Web"
                else:
                    estado_enlace = "TG dinámico aún enlazado"
                    tipo_evento = "TG dinámico (Fin de QSO)"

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

                try:
                    db.guardar_resumen_qso(
                        timestamp_fin=info["ultima_actividad"],
                        hora_utc=hora_fin,
                        tipo_evento=tipo_evento,
                        rep_nombre=info["rep_nombre"],
                        slot_txt=info["slot_txt"],
                        tg=info["tg"],
                        tg_nombre=info["tg_nombre"],
                        participantes=info["participantes"],
                        cambios=info["cambios"],
                        ultimo_rf=rf_ultimo,
                        retencion_horas=retencion_horas,
                    )
                    rep_id_ev = int(info.get("rep_id", 0))
                    slot_ev = int(info.get("slot", 0))
                    sigue_enlazado = (
                        info["tg"] in tgs_fijos
                        or es_ctrl_web
                        or tgs_enlazados_bm.get((rep_id_ev, slot_ev)) == info["tg"]
                    )

                    if info.get("liberar_vivo") and not sigue_enlazado:
                        db.marcar_slot_libre(
                            info["clave"],
                            rep_id=rep_id_ev,
                            rep_nombre=info["rep_nombre"],
                            slot=slot_ev,
                            slot_txt=info["slot_txt"],
                        )
                    elif sigue_enlazado and info.get("liberar_vivo"):
                        db.sincronizar_slot_enlazado(
                            clave=info["clave"],
                            rep_id=rep_id_ev,
                            rep_nombre=info["rep_nombre"],
                            slot=slot_ev,
                            slot_txt=info["slot_txt"],
                            tg=info["tg"],
                            tg_nombre=info["tg_nombre"],
                            tg_tipo=clasificar_tg(info["tg"], tgs_fijos, tgs_locales),
                            mantener_rueda=False,
                            forzar=True,
                        )
                    else:
                        db.sincronizar_estado_vivo(
                            clave=info["clave"],
                            tipo="slot",
                            rep_id=rep_id_ev,
                            rep_nombre=info["rep_nombre"],
                            slot=slot_ev,
                            slot_txt=info["slot_txt"],
                            tg=info["tg"],
                            tg_nombre=info["tg_nombre"],
                            tg_tipo=clasificar_tg(info["tg"], tgs_fijos, tgs_locales),
                            estado="QSO_FINALIZADO",
                            participantes=info["participantes"],
                            cambios=info["cambios"],
                            ultimo_rf=rf_ultimo,
                            ultima_actividad=info["ultima_actividad"],
                        )
                except Exception as e:
                    print(f"[Error DB fin QSO] {e}", flush=True)

            for info in ts_liberados:
                procesar_liberacion_dinamica(
                    info,
                    enlaces_actuales_rep=info.get("enlaces_actuales_rep"),
                    motivo_extra=info.get("motivo_extra", ""),
                )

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

                try:
                    db.eliminar_tg_externo_vivo(sesion["clave"])
                    db.guardar_resumen_qso(
                        timestamp_fin=sesion["ultima_actividad"],
                        hora_utc=hora_fin,
                        tipo_evento="TG externo (Internet)",
                        rep_nombre="BrandMeister",
                        slot_txt="Internet",
                        tg=sesion["tg"],
                        tg_nombre=sesion["tg_nombre"],
                        participantes=sesion["participantes"],
                        cambios=sesion.get("cambios", len(sesion["participantes"])),
                        ultimo_rf=rf_ultimo,
                        retencion_horas=retencion_horas,
                    )
                except Exception as e:
                    print(f"[Error DB TG externo] {e}", flush=True)

            sincronizar_enlaces_bm(forzar=False)
        except Exception as e:
            print(f"[Error ciclo vigilante] {e}", flush=True)

@sio.event
def connect():
    global vigilante_iniciado, conectado_en
    conectado_en = int(time.time())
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

    sio.start_background_task(sincronizar_enlaces_bm, True)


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

    if rep_id in cfg.repeater and rep_call:
        rep_nombres_cache[rep_id] = rep_call
    if tg > 0 and tg_nombre:
        tg_nombres_cache[tg] = tg_nombre

    if not indicativo or indicativo in cfg.noisy_calls:
        return

    if evento not in ("Session-Start", "Session-Stop"):
        return

    # Ignorar el Session-Stop preliminar del nodo (Route: None y TotalCount: 0) en Hytera Multi-Site
    if evento == "Session-Stop" and rep_id in cfg.repeater and ruta is None and total_paquetes == 0:
        return

    ahora = int(time.time())
    max_lag = int(getattr(cfg, "max_lag_segundos", 60))
    t_perdida = int(getattr(cfg, "tiempo_perdida_tg", 600))
    ctrl_mins = int(getattr(cfg, "control_tiempo_minutos", 15))
    tgs_fijos = getattr(cfg, "tg_estaticos", [])
    tgs_locales = getattr(cfg, "tg_locales", [9])

    # Deduplicación persistente (RAM + SQLite) para evitar que los paquetes en caché
    # que BrandMeister reenvía al reconectar/reiniciar o al descolgar un TG dinámico
    # revivan QSOs pasados como actividad nueva.
    huella_session = sesion_id if sesion_id else None
    huella_firma = f"stop:{rep_id}:{slot}:{tg}:{indicativo}:{inicio}:{fin}"
    huella_start = f"start:{sesion_id}" if sesion_id else f"start:{rep_id}:{slot}:{tg}:{indicativo}:{inicio}"

    if evento == "Session-Start":
        if huella_start in paquetes_vistos or db.paquete_ya_procesado([huella_start]):
            return
    elif evento == "Session-Stop":
        if (
            (huella_session and huella_session in paquetes_vistos)
            or (huella_firma in paquetes_vistos)
            or db.paquete_ya_procesado([huella_session, huella_firma])
        ):
            return

    if evento == "Session-Start" and rep_id in cfg.repeater and tg > 0 and tg != 4000:
        sesiones_start_vistas[(rep_id, slot, tg, indicativo)] = ahora
        if len(sesiones_start_vistas) > 200:
            sesiones_start_vistas.pop(next(iter(sesiones_start_vistas)))

    # Detectar si es el cierre diferido que BrandMeister suelta al caer un TG dinámico por inactividad
    es_teardown_propio = False
    if evento == "Session-Stop" and rep_id in cfg.repeater and tg > 0 and tg != 4000:
        start_visto = sesiones_start_vistas.get((rep_id, slot, tg, indicativo), 0)
        clave_slot_tmp = f"rep_{rep_id}_ts{slot}"
        info_slot_tmp = estado_ts.get(clave_slot_tmp)
        if (
            (start_visto > 0 and (ahora - start_visto) <= (t_perdida + 180))
            or (info_slot_tmp and info_slot_tmp.get("tg") == tg)
        ):
            es_teardown_propio = True

    marca_tiempo = inicio if evento == "Session-Start" else (fin if fin > 0 else inicio)
    if marca_tiempo > 0:
        lag_bruto = ahora - marca_tiempo
        lag = ajustar_lag_reloj_master(lag_bruto, evento, rep_id, ahora)

        # Durante los primeros 10s tras conectar, BrandMeister envía el historial reciente en caché:
        # descartar cualquier paquete viejo (> 15s) aunque max_lag_segundos sea alto.
        if (ahora - conectado_en) < 10 and lag > 15:
            if getattr(cfg, "verbose", False):
                print(f"ℹ️ Paquete en caché al iniciar descartado (Lag +{lag}s): TG {tg} ({indicativo})", flush=True)
            return

        if lag > max_lag and es_teardown_propio:
            # No disparar falsa falla de BM ni descartar la transmisión de nuestra propia repetidora
            if getattr(cfg, "verbose", False):
                print(
                    f"ℹ️ Cierre diferido de TG dinámico propio aceptado (Lag +{lag}s): TG {tg} ({indicativo})",
                    flush=True,
                )
        else:
            if not evaluar_salud_bm(lag, max_lag, tg, indicativo, ahora):
                return

    # Renovar temporizador de control web ÚNICAMENTE con actividad RF de nuestra repetidora,
    # ignorando el tráfico entrante desde internet para que un TG con mucho movimiento externo
    # no mantenga el enlace activo indefinidamente si nadie modula localmente por radio.
    if rep_id in cfg.repeater and slot in (1, 2) and tg > 0 and tg != 4000:
        db.renovar_control_enlace(f"rep_{rep_id}_ts{slot}", tg, ahora, ctrl_mins)

    # 0. Evento en tiempo real (PTT apretado) -> solo para el Live View web
    if evento == "Session-Start":
        paquetes_vistos.append(huella_start)
        if tg <= 0 or tg == 4000:
            return

        tx_inicio_vivo = ahora if (inicio <= 0 or (ahora - inicio) > 15) else inicio

        if rep_id in cfg.repeater:
            clave = f"rep_{rep_id}_ts{slot}"
            slot_txt = f"TS{slot}" if slot in (1, 2) else "Simplex"
            nombre_rep = rep_call or rep_nombres_cache.get(rep_id) or f"ID {rep_id}"
            try:
                db.registrar_tx_inicio(
                    clave=clave,
                    tipo="slot",
                    rep_id=rep_id,
                    rep_nombre=nombre_rep,
                    slot=slot,
                    slot_txt=slot_txt,
                    tg=tg,
                    tg_nombre=tg_nombre or tg_nombres_cache.get(tg, ""),
                    tg_tipo=clasificar_tg(tg, tgs_fijos, tgs_locales),
                    tx_indicativo=indicativo,
                    tx_nombre=nombre,
                    tx_origen="RF",
                    tx_inicio=tx_inicio_vivo,
                )
            except Exception as e:
                print(f"[Error DB Session-Start RF] {e}", flush=True)
            return

        if tg in tgs_locales:
            return

        if tg in tgs_dinamicos_activos or tg in tgs_fijos:
            controles_act = db.obtener_todos_controles()
            for clave, info in estado_ts.items():
                if info["tg"] == tg and (tg in tgs_fijos or (ahora - info["ultima_actividad_rf"]) < t_perdida):
                    try:
                        db.registrar_tx_inicio(
                            clave=clave,
                            tipo="slot",
                            rep_id=info.get("rep_id", 0),
                            rep_nombre=info["rep_nombre"],
                            slot=info.get("slot", 0),
                            slot_txt=info["slot_txt"],
                            tg=tg,
                            tg_nombre=tg_nombre or info["tg_nombre"],
                            tg_tipo=clasificar_tg(tg, tgs_fijos, tgs_locales),
                            tx_indicativo=indicativo,
                            tx_nombre=nombre,
                            tx_origen="NET",
                            tx_inicio=tx_inicio_vivo,
                        )
                    except Exception as e:
                        print(f"[Error DB Session-Start Dinámico] {e}", flush=True)

            # También actualizar tarjetas enlazadas por Control Web sin actividad previa en estado_ts
            for clave_c, ctrl_c in controles_act.items():
                if int(ctrl_c.get("tg") or 0) == tg and clave_c not in estado_ts:
                    rep_c = int(ctrl_c["rep_id"])
                    slot_c = int(ctrl_c["slot"])
                    try:
                        db.registrar_tx_inicio(
                            clave=clave_c,
                            tipo="slot",
                            rep_id=rep_c,
                            rep_nombre=obtener_info_repetidora_bm(rep_c),
                            slot=slot_c,
                            slot_txt=f"TS{slot_c}" if slot_c in (1, 2) else "Simplex",
                            tg=tg,
                            tg_nombre=tg_nombre or ctrl_c.get("tg_nombre") or obtener_nombre_tg_bm(tg),
                            tg_tipo="DINAMICO",
                            tx_indicativo=indicativo,
                            tx_nombre=nombre,
                            tx_origen="NET",
                            tx_inicio=tx_inicio_vivo,
                        )
                    except Exception as e:
                        print(f"[Error DB Session-Start ControlWeb] {e}", flush=True)
            return

        if tg in cfg.talkgroups:
            try:
                db.registrar_tx_inicio(
                    clave=f"tg_{tg}",
                    tipo="tg_externo",
                    rep_id=0,
                    rep_nombre="BrandMeister",
                    slot=0,
                    slot_txt="Internet",
                    tg=tg,
                    tg_nombre=tg_nombre or tg_nombres_cache.get(tg, ""),
                    tg_tipo="EXTERNO",
                    tx_indicativo=indicativo,
                    tx_nombre=nombre,
                    tx_origen="NET",
                    tx_inicio=tx_inicio_vivo,
                )
            except Exception as e:
                print(f"[Error DB Session-Start Externo] {e}", flush=True)
        return

    # A partir de aquí es Session-Stop
    if huella_session:
        paquetes_vistos.append(huella_session)
    paquetes_vistos.append(huella_firma)
    db.registrar_paquetes_procesados([huella_session, huella_firma, huella_start])

    duracion = max(0, fin - inicio)
    ts_ref_hora = ahora if (inicio <= 0 or abs(ahora - inicio) > 90) else inicio
    hora_utc = datetime.fromtimestamp(ts_ref_hora, tz=timezone.utc).strftime("%H:%M:%S")
    rf_txt = formatear_rf(llamada)
    usuario_txt = formatear_usuario(indicativo, nombre, rf_txt)

    t_solicitud = int(getattr(cfg, "tiempo_solicitud", 3))
    retencion_horas = int(getattr(cfg, "historico_horas", 48))

    # 1. Tráfico originado en nuestra repetidora (RF)
    if rep_id in cfg.repeater:
        marca_evento_rf = fin if fin > 0 else (inicio if inicio > 0 else ahora)
        if marca_evento_rf > ahora or (ahora - marca_evento_rf) > (t_perdida + 300):
            marca_evento_rf = ahora
        clave = f"rep_{rep_id}_ts{slot}"
        slot_txt = f"TS{slot}" if slot in (1, 2) else "Simplex"
        nombre_rep = rep_call or rep_nombres_cache.get(rep_id) or f"ID {rep_id}"
        tg_nombre_efectivo = tg_nombre or tg_nombres_cache.get(tg, "")

        # Manejo de desconexión explícita con TG 4000
        if tg == 4000:
            actual = estado_ts.pop(clave, None)
            ctrl_web = db.obtener_control_enlace(clave)
            tgs_enlazados_bm.pop((rep_id, slot), None)

            if ctrl_web:
                tg_ctrl = int(ctrl_web["tg"])
                db.eliminar_control_enlace(clave)
                desuscribir_tg_dinamico_si_libre(tg_ctrl)
                if tg_ctrl not in tgs_fijos:
                    desvincular_tg_bm_api(rep_id, slot, tg_ctrl, hacer_drop=True)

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

                try:
                    db.marcar_slot_libre(clave, rep_id=rep_id, rep_nombre=nombre_rep, slot=slot, slot_txt=slot_txt)
                    if actual["estado"] != "SOLICITADO" and actual["cambios"] > actual.get("cambios_guardados", 0):
                        db.guardar_resumen_qso(
                            timestamp_fin=ahora,
                            hora_utc=hora_utc,
                            tipo_evento="TG dinámico (Desconexión TG 4000)",
                            rep_nombre=nombre_rep,
                            slot_txt=slot_txt,
                            tg=tg_anterior,
                            tg_nombre=actual["tg_nombre"],
                            participantes=actual["participantes"],
                            cambios=actual["cambios"],
                            ultimo_rf=rf_ultimo,
                            retencion_horas=retencion_horas,
                        )
                except Exception as e:
                    print(f"[Error DB TG 4000] {e}", flush=True)
            elif ctrl_web:
                tg_ctrl = int(ctrl_web["tg"])
                tg_ctrl_nombre = ctrl_web.get("tg_nombre") or obtener_nombre_tg_bm(tg_ctrl)
                texto = (
                    f"🔌 Desconexión manual de TG Control Web (TG 4000)\n"
                    f"🗼 Repetidora: {nombre_rep} | 🔀 {slot_txt}\n"
                    f"📢 TG liberado: {tg_ctrl} - {tg_ctrl_nombre}\n"
                    f"👤 Desconectó: {usuario_txt}\n"
                    f"🕒 {hora_utc} UTC"
                )
                print(f"🔌 TG 4000 liberó enlace Control Web TG {tg_ctrl} en {nombre_rep} [{slot_txt}]", flush=True)
                enviar_telegram(texto)
                try:
                    db.marcar_slot_libre(clave, rep_id=rep_id, rep_nombre=nombre_rep, slot=slot, slot_txt=slot_txt)
                except Exception:
                    pass
                sio.start_background_task(sincronizar_enlaces_bm, True)
            else:
                try:
                    db.detener_tx(clave)
                except Exception:
                    pass
                sio.start_background_task(sincronizar_enlaces_bm, True)
                if cfg.verbose:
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
                    try:
                        db.detener_tx(clave)
                    except Exception:
                        pass
                    return
                estado_ts[clave] = {
                    "estado": "CONFIRMADO",
                    "rep_id": rep_id,
                    "slot": slot,
                    "tg": tg,
                    "tg_nombre": tg_nombre_efectivo,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "ultima_actividad_rf": ahora,
                    "participantes": [indicativo],
                    "cambios": 1,
                    "cambios_guardados": 0,
                    "ultimo_rf": rf_txt,
                    "aviso_internet_enviado": False
                }
                accion_mensaje = "LOCAL_INICIO" if es_local else "ESTATICO_INICIO"
            else:
                nuevo_estado = "SOLICITADO" if duracion < t_solicitud else "CONFIRMADO"
                estado_ts[clave] = {
                    "estado": nuevo_estado,
                    "rep_id": rep_id,
                    "slot": slot,
                    "tg": tg,
                    "tg_nombre": tg_nombre_efectivo,
                    "rep_nombre": nombre_rep,
                    "slot_txt": slot_txt,
                    "ultima_actividad": ahora,
                    "ultima_actividad_rf": ahora,
                    "participantes": [indicativo],
                    "cambios": 1,
                    "cambios_guardados": 0,
                    "ultimo_rf": rf_txt,
                    "aviso_internet_enviado": False
                }
                tgs_enlazados_bm[(rep_id, slot)] = tg
                suscribir_tg_dinamico(tg)
                accion_mensaje = "PEDIDO" if nuevo_estado == "SOLICITADO" else "CONFIRMACION_INICIAL"
        else:
            estado_previo = actual["estado"]
            actual["ultima_actividad"] = ahora
            actual["ultima_actividad_rf"] = ahora
            actual["cambios"] += 1
            if tg_nombre_efectivo and not actual.get("tg_nombre"):
                actual["tg_nombre"] = tg_nombre_efectivo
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

        info_actual = estado_ts.get(clave)
        if info_actual:
            try:
                db.sincronizar_estado_vivo(
                    clave=clave,
                    tipo="slot",
                    rep_id=rep_id,
                    rep_nombre=info_actual["rep_nombre"],
                    slot=slot,
                    slot_txt=info_actual["slot_txt"],
                    tg=info_actual["tg"],
                    tg_nombre=info_actual["tg_nombre"],
                    tg_tipo=clasificar_tg(info_actual["tg"], tgs_fijos, tgs_locales),
                    estado=info_actual["estado"],
                    participantes=info_actual["participantes"],
                    cambios=info_actual["cambios"],
                    ultimo_rf=info_actual.get("ultimo_rf", ""),
                    ultima_actividad=info_actual["ultima_actividad"],
                )
            except Exception as e:
                print(f"[Error DB sync RF] {e}", flush=True)

        if accion_mensaje == "PEDIDO":
            texto = (
                f"📡 Pedido de conexión a TG dinámico\n"
                f"🗼 Repetidora: {nombre_rep} | 🔀 {slot_txt}\n"
                f"📢 TG {tg} - {tg_nombre_efectivo}\n"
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
                f"📢 TG {tg} - {tg_nombre_efectivo}\n"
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

    # 2. Tráfico entrante desde internet hacia un TG dinámico, estático o controlado por web enlazado en la repetidora
    if tg in tgs_dinamicos_activos or tg in tgs_fijos:
        atendido = False
        for clave, info in estado_ts.items():
            if info["tg"] == tg and (tg in tgs_fijos or (ahora - info["ultima_actividad_rf"]) < t_perdida):
                atendido = True
                if duracion < cfg.min_duration:
                    try:
                        db.detener_tx(clave)
                    except Exception:
                        pass
                    continue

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

                try:
                    db.sincronizar_estado_vivo(
                        clave=clave,
                        tipo="slot",
                        rep_id=info.get("rep_id", 0),
                        rep_nombre=info["rep_nombre"],
                        slot=info.get("slot", 0),
                        slot_txt=info["slot_txt"],
                        tg=tg,
                        tg_nombre=tg_nombre or info["tg_nombre"],
                        tg_tipo=clasificar_tg(tg, tgs_fijos, tgs_locales),
                        estado=info["estado"],
                        participantes=info["participantes"],
                        cambios=info["cambios"],
                        ultimo_rf=info.get("ultimo_rf", ""),
                        ultima_actividad=info["ultima_actividad"],
                    )
                except Exception as e:
                    print(f"[Error DB sync Dinámico] {e}", flush=True)

                if not info.get("aviso_internet_enviado", False) and tg not in tgs_fijos:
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

        # Si está enlazado en un TG estático sin sesión RF previa, crear la sesión en estado_ts
        if not atendido and tg in tgs_fijos:
            if duracion >= cfg.min_duration:
                for rep_fijo in cfg.repeater:
                    rep_fijo = int(rep_fijo)
                    # Buscar en qué slot está enlazado este TG estático (por defecto TS2 si no figura en mapa)
                    slot_fijo = next(
                        (s for (r_id, s), t_id in tgs_enlazados_bm.items() if r_id == rep_fijo and t_id == tg),
                        2,
                    )
                    clave_fija = f"rep_{rep_fijo}_ts{slot_fijo}"
                    slot_txt_fijo = f"TS{slot_fijo}" if slot_fijo in (1, 2) else "Simplex"
                    nombre_rep_fijo = obtener_info_repetidora_bm(rep_fijo)
                    tg_nom_fijo = tg_nombre or tg_nombres_cache.get(tg, "")
                    etiqueta_ext = f"{indicativo} (net)"
                    estado_ts[clave_fija] = {
                        "estado": "CONFIRMADO",
                        "rep_id": rep_fijo,
                        "slot": slot_fijo,
                        "tg": tg,
                        "tg_nombre": tg_nom_fijo,
                        "rep_nombre": nombre_rep_fijo,
                        "slot_txt": slot_txt_fijo,
                        "ultima_actividad": ahora,
                        "ultima_actividad_rf": ahora,
                        "participantes": [etiqueta_ext],
                        "cambios": 1,
                        "cambios_guardados": 0,
                        "ultimo_rf": rf_txt,
                        "aviso_internet_enviado": True,
                    }
                    try:
                        db.sincronizar_estado_vivo(
                            clave=clave_fija,
                            tipo="slot",
                            rep_id=rep_fijo,
                            rep_nombre=nombre_rep_fijo,
                            slot=slot_fijo,
                            slot_txt=slot_txt_fijo,
                            tg=tg,
                            tg_nombre=tg_nom_fijo,
                            tg_tipo="ESTATICO",
                            estado="CONFIRMADO",
                            participantes=[etiqueta_ext],
                            cambios=1,
                            ultimo_rf=rf_txt,
                            ultima_actividad=ahora,
                        )
                    except Exception as e:
                        print(f"[Error DB sync Estático Net] {e}", flush=True)
                    atendido = True
                    break

        # Si está enlazado vía Control Web sin sesión RF previa, crear la sesión en estado_ts para registrar la rueda
        if not atendido:
            for clave_c, ctrl_c in db.obtener_todos_controles().items():
                if int(ctrl_c.get("tg") or 0) == tg:
                    if duracion < cfg.min_duration:
                        try:
                            db.detener_tx(clave_c)
                        except Exception:
                            pass
                        continue
                    rep_c = int(ctrl_c["rep_id"])
                    slot_c = int(ctrl_c["slot"])
                    slot_txt_c = f"TS{slot_c}" if slot_c in (1, 2) else "Simplex"
                    nombre_rep_c = obtener_info_repetidora_bm(rep_c)
                    tg_nom_c = tg_nombre or ctrl_c.get("tg_nombre") or obtener_nombre_tg_bm(tg)
                    etiqueta_ext = f"{indicativo} (net)"
                    estado_ts[clave_c] = {
                        "estado": "CONFIRMADO",
                        "rep_id": rep_c,
                        "slot": slot_c,
                        "tg": tg,
                        "tg_nombre": tg_nom_c,
                        "rep_nombre": nombre_rep_c,
                        "slot_txt": slot_txt_c,
                        "ultima_actividad": ahora,
                        "ultima_actividad_rf": ahora,
                        "participantes": [etiqueta_ext],
                        "cambios": 1,
                        "cambios_guardados": 0,
                        "ultimo_rf": rf_txt,
                        "aviso_internet_enviado": True,
                    }
                    try:
                        db.sincronizar_estado_vivo(
                            clave=clave_c,
                            tipo="slot",
                            rep_id=rep_c,
                            rep_nombre=nombre_rep_c,
                            slot=slot_c,
                            slot_txt=slot_txt_c,
                            tg=tg,
                            tg_nombre=tg_nom_c,
                            tg_tipo="DINAMICO",
                            estado="CONFIRMADO",
                            participantes=[etiqueta_ext],
                            cambios=1,
                            ultimo_rf=rf_txt,
                            ultima_actividad=ahora,
                        )
                    except Exception as e:
                        print(f"[Error DB sync ControlWeb Net] {e}", flush=True)
                    texto = (
                        f"🌐 Actividad en TG Control Web (por internet)\n"
                        f"🗼 Repetidora: {nombre_rep_c} | 🔀 {slot_txt_c}\n"
                        f"📢 TG {tg} - {tg_nom_c}\n"
                        f"👤 {usuario_txt}\n"
                        f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
                    )
                    enviar_telegram(texto)
        return

    # 3. Tráfico desde internet en los TGs fijos vigilados por configuración (cfg.talkgroups)
    if tg in cfg.talkgroups:
        clave_tg = f"tg_{tg}"
        if duracion < cfg.min_duration:
            try:
                db.detener_tx(clave_tg)
            except Exception:
                pass
            return

        es_nuevo = False
        if clave_tg not in sesiones_tg_externo:
            es_nuevo = True
            sesiones_tg_externo[clave_tg] = {
                "tg": tg,
                "tg_nombre": tg_nombre or tg_nombres_cache.get(tg, ""),
                "ultima_actividad": ahora,
                "participantes": [indicativo],
                "cambios": 1,
                "ultimo_rf": rf_txt
            }
        else:
            sesiones_tg_externo[clave_tg]["ultima_actividad"] = ahora
            sesiones_tg_externo[clave_tg]["cambios"] += 1
            if rf_txt:
                sesiones_tg_externo[clave_tg]["ultimo_rf"] = rf_txt
            if indicativo not in sesiones_tg_externo[clave_tg]["participantes"]:
                sesiones_tg_externo[clave_tg]["participantes"].append(indicativo)

        sesion = sesiones_tg_externo[clave_tg]
        try:
            db.sincronizar_estado_vivo(
                clave=clave_tg,
                tipo="tg_externo",
                rep_id=0,
                rep_nombre="BrandMeister",
                slot=0,
                slot_txt="Internet",
                tg=tg,
                tg_nombre=sesion["tg_nombre"],
                tg_tipo="EXTERNO",
                estado="CONFIRMADO",
                participantes=sesion["participantes"],
                cambios=sesion["cambios"],
                ultimo_rf=sesion.get("ultimo_rf", ""),
                ultima_actividad=sesion["ultima_actividad"],
            )
        except Exception as e:
            print(f"[Error DB sync Externo] {e}", flush=True)

        if es_nuevo:
            texto = (
                f"🌐 Actividad en TG (por internet)\n"
                f"📢 TG {tg} - {sesion['tg_nombre']}\n"
                f"👤 {usuario_txt}\n"
                f"⏱️ {duracion} seg | 🕒 {hora_utc} UTC"
            )
            print(f"🔔 Actividad por internet en TG {tg}: {indicativo}", flush=True)
            enviar_telegram(texto)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, _manejar_senal_salida)
    signal.signal(signal.SIGINT, _manejar_senal_salida)
    print("🚀 Iniciando monitor inteligente de estado de repetidora...", flush=True)
    db.inicializar_db()
    db.limpiar_estado_vivo_al_iniciar(cfg.repeater)
    db.purgar_historico(int(getattr(cfg, "historico_horas", 48)))
    db.actualizar_estado_bm(
        en_falla=False,
        lag_segundos=0,
        max_lag_segundos=int(getattr(cfg, "max_lag_segundos", 60)),
    )
    sincronizar_enlaces_bm(forzar=True)

    bm_url = "https://" + "api.brandmeister.network"
    sio.connect(
        url=bm_url,
        socketio_path="/lh/socket.io",
        transports=["websocket"]
    )
    sio.wait()
