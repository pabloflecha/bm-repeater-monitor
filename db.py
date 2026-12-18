import json
import os
import sqlite3
import time

try:
    import config as cfg
except ImportError:
    cfg = None


def obtener_ruta_db():
    if cfg is not None and getattr(cfg, "db_path", None):
        return cfg.db_path
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "monitor.db")


def _conectar():
    conn = sqlite3.connect(obtener_ruta_db(), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def inicializar_db():
    with _conectar() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS estado_vivo (
                clave TEXT PRIMARY KEY,
                tipo TEXT NOT NULL,
                rep_id INTEGER DEFAULT 0,
                rep_nombre TEXT DEFAULT '',
                slot INTEGER DEFAULT 0,
                slot_txt TEXT DEFAULT '',
                tg INTEGER DEFAULT 0,
                tg_nombre TEXT DEFAULT '',
                tg_tipo TEXT DEFAULT '',
                estado TEXT DEFAULT 'LIBRE',
                tx_activo INTEGER DEFAULT 0,
                tx_indicativo TEXT DEFAULT '',
                tx_nombre TEXT DEFAULT '',
                tx_origen TEXT DEFAULT '',
                tx_inicio INTEGER DEFAULT 0,
                participantes_json TEXT DEFAULT '[]',
                cambios INTEGER DEFAULT 0,
                ultimo_rf TEXT DEFAULT '',
                ultima_actividad INTEGER DEFAULT 0,
                actualizado_en INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS historico_qso (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_fin INTEGER NOT NULL,
                hora_utc TEXT NOT NULL,
                tipo_evento TEXT NOT NULL,
                rep_nombre TEXT DEFAULT '',
                slot_txt TEXT DEFAULT '',
                tg INTEGER DEFAULT 0,
                tg_nombre TEXT DEFAULT '',
                participantes_json TEXT DEFAULT '[]',
                cambios INTEGER DEFAULT 0,
                ultimo_rf TEXT DEFAULT ''
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_historico_ts
            ON historico_qso (timestamp_fin DESC)
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS estado_sistema (
                clave TEXT PRIMARY KEY,
                valor_json TEXT NOT NULL,
                actualizado_en INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS control_enlaces (
                clave TEXT PRIMARY KEY,
                rep_id INTEGER NOT NULL,
                slot INTEGER NOT NULL,
                tg INTEGER NOT NULL,
                tg_nombre TEXT DEFAULT '',
                creado_en INTEGER NOT NULL,
                ultima_actividad INTEGER NOT NULL,
                expira_en INTEGER NOT NULL,
                ultimo_cambio_en INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS paquetes_procesados (
                huella TEXT PRIMARY KEY,
                procesado_en INTEGER NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS estadisticas_tg (
                slot_txt TEXT NOT NULL,
                tg INTEGER NOT NULL,
                tg_nombre TEXT DEFAULT '',
                qso_count INTEGER DEFAULT 0,
                cambios_total INTEGER DEFAULT 0,
                ultimo_uso INTEGER DEFAULT 0,
                PRIMARY KEY (slot_txt, tg)
            )
            """
        )
        # Migración única e idempotente desde historico_qso hacia estadisticas_tg
        ya_migrado = conn.execute(
            "SELECT 1 FROM estado_sistema WHERE clave = 'estadisticas_tg_init'"
        ).fetchone()
        if not ya_migrado:
            filas_hist = conn.execute(
                """
                SELECT UPPER(TRIM(slot_txt)) AS slot_norm, tg, tg_nombre, cambios, timestamp_fin
                FROM historico_qso
                WHERE UPPER(TRIM(slot_txt)) IN ('TS1', 'TS2') AND tg > 0 AND tg != 4000
                ORDER BY timestamp_fin ASC, id ASC
                """
            ).fetchall()
            for fh in filas_hist:
                conn.execute(
                    """
                    INSERT INTO estadisticas_tg (
                        slot_txt, tg, tg_nombre, qso_count, cambios_total, ultimo_uso
                    ) VALUES (?, ?, ?, 1, ?, ?)
                    ON CONFLICT(slot_txt, tg) DO UPDATE SET
                        tg_nombre = CASE WHEN excluded.tg_nombre != '' THEN excluded.tg_nombre ELSE estadisticas_tg.tg_nombre END,
                        qso_count = estadisticas_tg.qso_count + 1,
                        cambios_total = estadisticas_tg.cambios_total + excluded.cambios_total,
                        ultimo_uso = MAX(estadisticas_tg.ultimo_uso, excluded.ultimo_uso)
                    """,
                    (
                        fh["slot_norm"],
                        int(fh["tg"]),
                        (fh["tg_nombre"] or "").strip(),
                        max(0, int(fh["cambios"] or 0)),
                        int(fh["timestamp_fin"] or 0),
                    ),
                )
            conn.execute(
                """
                INSERT OR REPLACE INTO estado_sistema (clave, valor_json, actualizado_en)
                VALUES ('estadisticas_tg_init', '{"ok": true}', ?)
                """,
                (int(time.time()),),
            )


def registrar_control_enlace(rep_id, slot, tg, tg_nombre="", duracion_minutos=15):
    ahora = int(time.time())
    rep_id = int(rep_id)
    slot = int(slot)
    tg = int(tg)
    clave = f"rep_{rep_id}_ts{slot}"
    duracion_seg = max(0, int(duracion_minutos or 0)) * 60
    expira_en = (ahora + duracion_seg) if duracion_seg > 0 else 0

    with _conectar() as conn:
        conn.execute(
            """
            INSERT INTO control_enlaces (
                clave, rep_id, slot, tg, tg_nombre,
                creado_en, ultima_actividad, expira_en, ultimo_cambio_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                rep_id = excluded.rep_id,
                slot = excluded.slot,
                tg = excluded.tg,
                tg_nombre = CASE WHEN excluded.tg_nombre != '' THEN excluded.tg_nombre ELSE control_enlaces.tg_nombre END,
                creado_en = excluded.creado_en,
                ultima_actividad = excluded.ultima_actividad,
                expira_en = excluded.expira_en,
                ultimo_cambio_en = excluded.ultimo_cambio_en
            """,
            (clave, rep_id, slot, tg, tg_nombre or "", ahora, ahora, expira_en, ahora),
        )


def renovar_control_enlace(clave, tg, ahora=None, duracion_minutos=15):
    ahora = int(ahora or time.time())
    tg = int(tg or 0)
    duracion_seg = max(0, int(duracion_minutos or 0)) * 60
    expira_en = (ahora + duracion_seg) if duracion_seg > 0 else 0

    with _conectar() as conn:
        conn.execute(
            """
            UPDATE control_enlaces
            SET ultima_actividad = ?,
                expira_en = ?
            WHERE clave = ? AND tg = ?
            """,
            (ahora, expira_en, clave, tg),
        )


def obtener_control_enlace(clave):
    try:
        with _conectar() as conn:
            fila = conn.execute(
                "SELECT * FROM control_enlaces WHERE clave = ?",
                (clave,),
            ).fetchone()
        return dict(fila) if fila else None
    except Exception:
        return None


def obtener_todos_controles():
    try:
        with _conectar() as conn:
            filas = conn.execute(
                "SELECT * FROM control_enlaces ORDER BY rep_id ASC, slot ASC"
            ).fetchall()
        return {f["clave"]: dict(f) for f in filas}
    except Exception:
        return {}


def obtener_controles_expirados(ahora=None):
    ahora = int(ahora or time.time())
    try:
        with _conectar() as conn:
            filas = conn.execute(
                """
                SELECT c.*, e.tx_activo, e.rep_nombre, e.slot_txt, e.tg_nombre AS vivo_tg_nombre
                FROM control_enlaces c
                LEFT JOIN estado_vivo e ON e.clave = c.clave
                WHERE c.expira_en > 0 AND c.expira_en <= ?
                """,
                (ahora,),
            ).fetchall()
        return [dict(f) for f in filas]
    except Exception:
        return []


def eliminar_control_enlace(clave):
    with _conectar() as conn:
        conn.execute("DELETE FROM control_enlaces WHERE clave = ?", (clave,))


def actualizar_estado_bm(
    en_falla,
    lag_segundos=0,
    max_lag_segundos=60,
    falla_desde=0,
    ultimo_detalle="",
    paquetes_demorados=0,
):
    ahora = int(time.time())
    payload = {
        "en_falla": bool(en_falla),
        "lag_segundos": int(lag_segundos or 0),
        "max_lag_segundos": int(max_lag_segundos or 60),
        "falla_desde": int(falla_desde or 0),
        "ultimo_detalle": str(ultimo_detalle or ""),
        "paquetes_demorados": int(paquetes_demorados or 0),
        "actualizado_en": ahora,
    }
    with _conectar() as conn:
        conn.execute(
            """
            INSERT INTO estado_sistema (clave, valor_json, actualizado_en)
            VALUES ('bm_status', ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                valor_json = excluded.valor_json,
                actualizado_en = excluded.actualizado_en
            """,
            (json.dumps(payload, ensure_ascii=False), ahora),
        )


def obtener_estado_bm():
    default_max = int(getattr(cfg, "max_lag_segundos", 60)) if cfg is not None else 60
    defecto = {
        "en_falla": False,
        "lag_segundos": 0,
        "max_lag_segundos": default_max,
        "falla_desde": 0,
        "ultimo_detalle": "",
        "paquetes_demorados": 0,
        "actualizado_en": 0,
    }
    try:
        with _conectar() as conn:
            fila = conn.execute(
                "SELECT valor_json, actualizado_en FROM estado_sistema WHERE clave = 'bm_status'"
            ).fetchone()
        if not fila:
            return defecto
        datos = json.loads(fila["valor_json"] or "{}")
        defecto.update(datos)
        defecto["actualizado_en"] = fila["actualizado_en"]
        return defecto
    except Exception:
        return defecto


def paquete_ya_procesado(huellas):
    validas = [str(h) for h in (huellas or []) if h]
    if not validas:
        return False
    try:
        placeholders = ",".join("?" for _ in validas)
        with _conectar() as conn:
            fila = conn.execute(
                f"SELECT 1 FROM paquetes_procesados WHERE huella IN ({placeholders}) LIMIT 1",
                validas,
            ).fetchone()
        return fila is not None
    except Exception:
        return False


def registrar_paquetes_procesados(huellas):
    validas = [str(h) for h in (huellas or []) if h]
    if not validas:
        return
    ahora = int(time.time())
    try:
        with _conectar() as conn:
            for h in validas:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO paquetes_procesados (huella, procesado_en)
                    VALUES (?, ?)
                    """,
                    (h, ahora),
                )
            conn.execute(
                """
                DELETE FROM paquetes_procesados
                WHERE huella NOT IN (
                    SELECT huella FROM paquetes_procesados
                    ORDER BY procesado_en DESC
                    LIMIT 600
                )
                """
            )
    except Exception:
        pass


def limpiar_estado_vivo_al_iniciar(repeater_ids):
    ahora = int(time.time())
    with _conectar() as conn:
        conn.execute("DELETE FROM estado_vivo WHERE tipo = 'tg_externo'")
        conn.execute(
            """
            UPDATE estado_vivo
            SET tg = 0,
                tg_nombre = '',
                tg_tipo = '',
                estado = 'LIBRE',
                tx_activo = 0,
                tx_indicativo = '',
                tx_nombre = '',
                tx_origen = '',
                tx_inicio = 0,
                participantes_json = '[]',
                cambios = 0,
                ultimo_rf = '',
                ultima_actividad = 0,
                actualizado_en = ?
            WHERE tipo = 'slot'
            """,
            (ahora,),
        )
    inicializar_slots_repetidora(repeater_ids)


def inicializar_slots_repetidora(repeater_ids):
    ahora = int(time.time())
    with _conectar() as conn:
        for rep_id in repeater_ids:
            for slot in (1, 2):
                clave = f"rep_{rep_id}_ts{slot}"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO estado_vivo (
                        clave, tipo, rep_id, rep_nombre, slot, slot_txt,
                        estado, actualizado_en
                    ) VALUES (?, 'slot', ?, ?, ?, ?, 'LIBRE', ?)
                    """,
                    (clave, int(rep_id), f"ID {rep_id}", slot, f"TS{slot}", ahora),
                )


def actualizar_nombre_repetidora(rep_id, rep_nombre):
    if not rep_nombre:
        return
    with _conectar() as conn:
        conn.execute(
            """
            UPDATE estado_vivo
            SET rep_nombre = ?
            WHERE tipo = 'slot' AND rep_id = ? AND (rep_nombre = '' OR rep_nombre LIKE 'ID %')
            """,
            (rep_nombre, int(rep_id)),
        )


def registrar_tx_inicio(
    clave,
    tipo,
    rep_id,
    rep_nombre,
    slot,
    slot_txt,
    tg,
    tg_nombre,
    tg_tipo,
    tx_indicativo,
    tx_nombre,
    tx_origen,
    tx_inicio,
):
    ahora = int(time.time())
    with _conectar() as conn:
        fila = conn.execute(
            "SELECT tg, estado, participantes_json, cambios, ultimo_rf, ultima_actividad FROM estado_vivo WHERE clave = ?",
            (clave,),
        ).fetchone()

        if fila and fila["tg"] == tg and fila["estado"] != "LIBRE":
            try:
                participantes = json.loads(fila["participantes_json"] or "[]")
            except Exception:
                participantes = []
            estado = fila["estado"]
            cambios = fila["cambios"] or 0
            ultimo_rf = fila["ultimo_rf"] or ""
            ultima_actividad = fila["ultima_actividad"] or ahora
        else:
            participantes = []
            estado = "EN_TX"
            cambios = 0
            ultimo_rf = ""
            ultima_actividad = ahora

        etiqueta = f"{tx_indicativo} (net)" if (tx_origen == "NET" and tipo == "slot") else tx_indicativo
        if tx_indicativo and tx_indicativo not in participantes and etiqueta not in participantes:
            participantes.append(etiqueta)

        conn.execute(
            """
            INSERT INTO estado_vivo (
                clave, tipo, rep_id, rep_nombre, slot, slot_txt,
                tg, tg_nombre, tg_tipo, estado,
                tx_activo, tx_indicativo, tx_nombre, tx_origen, tx_inicio,
                participantes_json, cambios, ultimo_rf, ultima_actividad, actualizado_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                tipo = excluded.tipo,
                rep_id = excluded.rep_id,
                rep_nombre = CASE WHEN excluded.rep_nombre != '' AND excluded.rep_nombre NOT LIKE 'ID %' THEN excluded.rep_nombre ELSE estado_vivo.rep_nombre END,
                slot = excluded.slot,
                slot_txt = excluded.slot_txt,
                tg = excluded.tg,
                tg_nombre = CASE WHEN excluded.tg_nombre != '' THEN excluded.tg_nombre ELSE estado_vivo.tg_nombre END,
                tg_tipo = excluded.tg_tipo,
                estado = excluded.estado,
                tx_activo = 1,
                tx_indicativo = excluded.tx_indicativo,
                tx_nombre = excluded.tx_nombre,
                tx_origen = excluded.tx_origen,
                tx_inicio = excluded.tx_inicio,
                participantes_json = excluded.participantes_json,
                cambios = excluded.cambios,
                ultimo_rf = excluded.ultimo_rf,
                ultima_actividad = excluded.ultima_actividad,
                actualizado_en = excluded.actualizado_en
            """,
            (
                clave,
                tipo,
                int(rep_id or 0),
                rep_nombre or "",
                int(slot or 0),
                slot_txt or "",
                int(tg or 0),
                tg_nombre or "",
                tg_tipo or "",
                estado,
                tx_indicativo or "",
                tx_nombre or "",
                tx_origen or "",
                int(tx_inicio or ahora),
                json.dumps(participantes, ensure_ascii=False),
                int(cambios),
                ultimo_rf,
                int(ultima_actividad),
                ahora,
            ),
        )


def detener_tx(clave):
    ahora = int(time.time())
    with _conectar() as conn:
        fila = conn.execute(
            "SELECT estado FROM estado_vivo WHERE clave = ?", (clave,)
        ).fetchone()
        if not fila:
            return
        nuevo_estado = "LIBRE" if fila["estado"] == "EN_TX" else fila["estado"]
        conn.execute(
            """
            UPDATE estado_vivo
            SET tx_activo = 0,
                tx_indicativo = '',
                tx_nombre = '',
                tx_origen = '',
                tx_inicio = 0,
                estado = ?,
                actualizado_en = ?
            WHERE clave = ?
            """,
            (nuevo_estado, ahora, clave),
        )


def sincronizar_estado_vivo(
    clave,
    tipo,
    rep_id,
    rep_nombre,
    slot,
    slot_txt,
    tg,
    tg_nombre,
    tg_tipo,
    estado,
    participantes,
    cambios,
    ultimo_rf,
    ultima_actividad,
):
    ahora = int(time.time())
    with _conectar() as conn:
        conn.execute(
            """
            INSERT INTO estado_vivo (
                clave, tipo, rep_id, rep_nombre, slot, slot_txt,
                tg, tg_nombre, tg_tipo, estado,
                tx_activo, tx_indicativo, tx_nombre, tx_origen, tx_inicio,
                participantes_json, cambios, ultimo_rf, ultima_actividad, actualizado_en
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', '', '', 0, ?, ?, ?, ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                tipo = excluded.tipo,
                rep_id = excluded.rep_id,
                rep_nombre = CASE WHEN excluded.rep_nombre != '' AND excluded.rep_nombre NOT LIKE 'ID %' THEN excluded.rep_nombre ELSE estado_vivo.rep_nombre END,
                slot = excluded.slot,
                slot_txt = excluded.slot_txt,
                tg = excluded.tg,
                tg_nombre = CASE WHEN excluded.tg_nombre != '' THEN excluded.tg_nombre ELSE estado_vivo.tg_nombre END,
                tg_tipo = excluded.tg_tipo,
                estado = excluded.estado,
                tx_activo = 0,
                tx_indicativo = '',
                tx_nombre = '',
                tx_origen = '',
                tx_inicio = 0,
                participantes_json = excluded.participantes_json,
                cambios = excluded.cambios,
                ultimo_rf = excluded.ultimo_rf,
                ultima_actividad = excluded.ultima_actividad,
                actualizado_en = excluded.actualizado_en
            """,
            (
                clave,
                tipo,
                int(rep_id or 0),
                rep_nombre or "",
                int(slot or 0),
                slot_txt or "",
                int(tg or 0),
                tg_nombre or "",
                tg_tipo or "",
                estado or "CONFIRMADO",
                json.dumps(list(participantes or []), ensure_ascii=False),
                int(cambios or 0),
                ultimo_rf or "",
                int(ultima_actividad or ahora),
                ahora,
            ),
        )


def sincronizar_slot_enlazado(
    clave,
    rep_id,
    rep_nombre,
    slot,
    slot_txt,
    tg,
    tg_nombre,
    tg_tipo,
    mantener_rueda=False,
    forzar=False,
):
    ahora = int(time.time())
    tg = int(tg or 0)
    with _conectar() as conn:
        fila = conn.execute(
            """
            SELECT tg, tg_nombre, estado, tx_activo, tx_inicio, participantes_json, cambios, ultimo_rf, ultima_actividad
            FROM estado_vivo
            WHERE clave = ?
            """,
            (clave,),
        ).fetchone()

        tx_en_vivo = bool(
            fila
            and fila["tx_activo"] == 1
            and fila["tx_inicio"]
            and (ahora - int(fila["tx_inicio"])) <= 180
        )

        # Nunca interrumpir una transmisión en vivo real; solo omitir CONFIRMADO/SOLICITADO cuando no es cierre forzado
        if tx_en_vivo or (not forzar and fila and fila["estado"] in ("CONFIRMADO", "SOLICITADO")):
            if fila and fila["tg"] == tg:
                conn.execute(
                    """
                    UPDATE estado_vivo
                    SET tg_tipo = ?,
                        tg_nombre = CASE WHEN ? != '' THEN ? ELSE tg_nombre END,
                        rep_nombre = CASE WHEN ? != '' AND ? NOT LIKE 'ID %' THEN ? ELSE rep_nombre END,
                        actualizado_en = ?
                    WHERE clave = ?
                    """,
                    (tg_tipo or "", tg_nombre or "", tg_nombre or "", rep_nombre or "", rep_nombre or "", rep_nombre or "", ahora, clave),
                )
            return

        mismo_tg = bool(fila and fila["tg"] == tg)
        nombre_final = (tg_nombre or "").strip() or (fila["tg_nombre"] if mismo_tg else "")

        if mantener_rueda and mismo_tg and fila:
            participantes_json = fila["participantes_json"] or "[]"
            cambios = int(fila["cambios"] or 0)
            ultimo_rf = fila["ultimo_rf"] or ""
            ultima_actividad = int(fila["ultima_actividad"] or 0)
        else:
            participantes_json = "[]"
            cambios = 0
            ultimo_rf = ""
            ultima_actividad = 0

        conn.execute(
            """
            INSERT INTO estado_vivo (
                clave, tipo, rep_id, rep_nombre, slot, slot_txt,
                tg, tg_nombre, tg_tipo, estado,
                tx_activo, tx_indicativo, tx_nombre, tx_origen, tx_inicio,
                participantes_json, cambios, ultimo_rf, ultima_actividad, actualizado_en
            ) VALUES (?, 'slot', ?, ?, ?, ?, ?, ?, ?, 'ENLAZADO', 0, '', '', '', 0, ?, ?, ?, ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                rep_nombre = CASE WHEN excluded.rep_nombre != '' AND excluded.rep_nombre NOT LIKE 'ID %' THEN excluded.rep_nombre ELSE estado_vivo.rep_nombre END,
                slot = excluded.slot,
                slot_txt = excluded.slot_txt,
                tg = excluded.tg,
                tg_nombre = excluded.tg_nombre,
                tg_tipo = excluded.tg_tipo,
                estado = 'ENLAZADO',
                tx_activo = 0,
                tx_indicativo = '',
                tx_nombre = '',
                tx_origen = '',
                tx_inicio = 0,
                participantes_json = excluded.participantes_json,
                cambios = excluded.cambios,
                ultimo_rf = excluded.ultimo_rf,
                ultima_actividad = excluded.ultima_actividad,
                actualizado_en = excluded.actualizado_en
            """,
            (
                clave,
                int(rep_id or 0),
                rep_nombre or "",
                int(slot or 0),
                slot_txt or "",
                tg,
                nombre_final,
                tg_tipo or "",
                participantes_json,
                cambios,
                ultimo_rf,
                ultima_actividad,
                ahora,
            ),
        )


def marcar_slot_libre(clave, rep_id=0, rep_nombre="", slot=0, slot_txt=""):
    ahora = int(time.time())
    with _conectar() as conn:
        conn.execute(
            """
            INSERT INTO estado_vivo (
                clave, tipo, rep_id, rep_nombre, slot, slot_txt,
                tg, tg_nombre, tg_tipo, estado,
                tx_activo, tx_indicativo, tx_nombre, tx_origen, tx_inicio,
                participantes_json, cambios, ultimo_rf, ultima_actividad, actualizado_en
            ) VALUES (?, 'slot', ?, ?, ?, ?, 0, '', '', 'LIBRE', 0, '', '', '', 0, '[]', 0, '', ?, ?)
            ON CONFLICT(clave) DO UPDATE SET
                rep_nombre = CASE WHEN excluded.rep_nombre != '' AND excluded.rep_nombre NOT LIKE 'ID %' THEN excluded.rep_nombre ELSE estado_vivo.rep_nombre END,
                tg = 0,
                tg_nombre = '',
                tg_tipo = '',
                estado = 'LIBRE',
                tx_activo = 0,
                tx_indicativo = '',
                tx_nombre = '',
                tx_origen = '',
                tx_inicio = 0,
                participantes_json = '[]',
                cambios = 0,
                ultimo_rf = '',
                ultima_actividad = excluded.ultima_actividad,
                actualizado_en = excluded.actualizado_en
            """,
            (clave, int(rep_id or 0), rep_nombre or "", int(slot or 0), slot_txt or "", ahora, ahora),
        )


def eliminar_tg_externo_vivo(clave):
    with _conectar() as conn:
        conn.execute("DELETE FROM estado_vivo WHERE clave = ?", (clave,))


def limpiar_tx_colgados(max_segundos=180):
    limite = int(time.time()) - int(max_segundos)
    with _conectar() as conn:
        conn.execute(
            """
            UPDATE estado_vivo
            SET tx_activo = 0,
                tx_indicativo = '',
                tx_nombre = '',
                tx_origen = '',
                tx_inicio = 0,
                estado = CASE WHEN estado = 'EN_TX' THEN 'LIBRE' ELSE estado END
            WHERE tx_activo = 1 AND tx_inicio > 0 AND tx_inicio < ?
            """,
            (limite,),
        )


def purgar_historico(horas=48):
    limite = int(time.time()) - int(horas * 3600)
    with _conectar() as conn:
        conn.execute("DELETE FROM historico_qso WHERE timestamp_fin < ?", (limite,))


def guardar_resumen_qso(
    timestamp_fin,
    hora_utc,
    tipo_evento,
    rep_nombre,
    slot_txt,
    tg,
    tg_nombre,
    participantes,
    cambios,
    ultimo_rf,
    retencion_horas=48,
):
    ts_int = int(timestamp_fin)
    slot_norm = (slot_txt or "").strip().upper()
    tg_int = int(tg or 0)
    tg_nom_limpio = (tg_nombre or "").strip()
    cambios_int = max(0, int(cambios or 0))

    with _conectar() as conn:
        conn.execute(
            """
            INSERT INTO historico_qso (
                timestamp_fin, hora_utc, tipo_evento, rep_nombre, slot_txt,
                tg, tg_nombre, participantes_json, cambios, ultimo_rf
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts_int,
                hora_utc or "",
                tipo_evento or "",
                rep_nombre or "",
                slot_txt or "",
                tg_int,
                tg_nom_limpio,
                json.dumps(list(participantes or []), ensure_ascii=False),
                cambios_int,
                ultimo_rf or "",
            ),
        )
        if slot_norm in ("TS1", "TS2") and tg_int > 0 and tg_int != 4000:
            conn.execute(
                """
                INSERT INTO estadisticas_tg (
                    slot_txt, tg, tg_nombre, qso_count, cambios_total, ultimo_uso
                ) VALUES (?, ?, ?, 1, ?, ?)
                ON CONFLICT(slot_txt, tg) DO UPDATE SET
                    tg_nombre = CASE WHEN excluded.tg_nombre != '' THEN excluded.tg_nombre ELSE estadisticas_tg.tg_nombre END,
                    qso_count = estadisticas_tg.qso_count + 1,
                    cambios_total = estadisticas_tg.cambios_total + excluded.cambios_total,
                    ultimo_uso = MAX(estadisticas_tg.ultimo_uso, excluded.ultimo_uso)
                """,
                (slot_norm, tg_int, tg_nom_limpio, cambios_int, ts_int),
            )
        limite = int(time.time()) - int(retencion_horas * 3600)
        conn.execute("DELETE FROM historico_qso WHERE timestamp_fin < ?", (limite,))


def obtener_estado_vivo():
    ahora = int(time.time())
    controles = obtener_todos_controles()
    tgs_fijos = set(getattr(cfg, "tg_estaticos", []) if cfg is not None else [])

    with _conectar() as conn:
        filas = conn.execute(
            """
            SELECT * FROM estado_vivo
            ORDER BY tipo DESC, rep_id ASC, slot ASC, tg ASC
            """
        ).fetchall()

    slots = []
    externos = []
    for f in filas:
        item = dict(f)
        try:
            item["participantes"] = json.loads(item.pop("participantes_json") or "[]")
        except Exception:
            item["participantes"] = []

        if item["tx_activo"] and item["tx_inicio"] and (ahora - item["tx_inicio"]) > 180:
            item["tx_activo"] = 0
            item["tx_indicativo"] = ""
            item["tx_nombre"] = ""
            item["tx_origen"] = ""
            item["tx_inicio"] = 0
            if item["estado"] == "EN_TX":
                item["estado"] = "LIBRE"

        ctrl = controles.get(item["clave"])
        if ctrl and ctrl["tg"] == item["tg"] and item["tg"] > 0:
            item["control_web"] = True
            item["control_expira_en"] = int(ctrl.get("expira_en") or 0)
            item["control_restante"] = (
                max(0, int(ctrl["expira_en"]) - ahora) if int(ctrl.get("expira_en") or 0) > 0 else 0
            )
            if item["tg"] not in tgs_fijos:
                item["tg_tipo"] = "CONTROL_WEB"
        else:
            item["control_web"] = False
            item["control_expira_en"] = 0
            item["control_restante"] = 0

        item["es_protegido"] = bool(item["tg"] in tgs_fijos and item["tg"] > 0)

        if item["tipo"] == "slot":
            slots.append(item)
        else:
            externos.append(item)

    return {
        "ahora": ahora,
        "slots": slots,
        "externos": externos,
        "bm_status": obtener_estado_bm(),
    }


def obtener_historico(horas=48, limite=200):
    corte = int(time.time()) - int(horas * 3600)
    with _conectar() as conn:
        filas = conn.execute(
            """
            SELECT * FROM historico_qso
            WHERE timestamp_fin >= ?
            ORDER BY timestamp_fin DESC, id DESC
            LIMIT ?
            """,
            (corte, int(limite)),
        ).fetchall()

    eventos = []
    for f in filas:
        item = dict(f)
        try:
            item["participantes"] = json.loads(item.pop("participantes_json") or "[]")
        except Exception:
            item["participantes"] = []
        eventos.append(item)

    return {"horas": horas, "eventos": eventos}


def obtener_ranking_tg(limite=5):
    limite = max(1, min(50, int(limite or 5)))
    slots = {"TS1": [], "TS2": []}
    try:
        with _conectar() as conn:
            for slot in ("TS1", "TS2"):
                filas = conn.execute(
                    """
                    SELECT slot_txt, tg, tg_nombre, qso_count, cambios_total, ultimo_uso
                    FROM estadisticas_tg
                    WHERE slot_txt = ? AND tg > 0 AND tg != 4000
                    ORDER BY qso_count DESC, cambios_total DESC, ultimo_uso DESC
                    LIMIT ?
                    """,
                    (slot, limite),
                ).fetchall()
                slots[slot] = [dict(f) for f in filas]
    except Exception:
        pass
    return {
        "limite": limite,
        "actualizado_en": int(time.time()),
        "slots": slots,
    }
