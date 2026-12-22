import hashlib
import hmac
import os
import time
import requests
from flask import Flask, jsonify, render_template_string, request, session
import config as cfg
import db

app = Flask(__name__)


def _generar_secret_key():
    semilla = (
        f"{getattr(cfg, 'web_admin_password', '')}:"
        f"{getattr(cfg, 'telegram_api_hash', '')}:"
        f"{getattr(cfg, 'repeater', [])}"
    )
    if semilla.strip(":[] "):
        return hashlib.sha256(semilla.encode("utf-8")).hexdigest()
    return os.urandom(24).hex()


app.secret_key = _generar_secret_key()


def obtener_config_control():
    bm_key = (getattr(cfg, "bm_api_key", "") or "").strip()
    admin_pw = (getattr(cfg, "web_admin_password", "") or "").strip()
    raw_slots = getattr(cfg, "control_slots", [1, 2])
    if raw_slots is None:
        raw_slots = []
    slots_hab = sorted({int(s) for s in raw_slots if int(s) in (1, 2)})
    reps = [int(r) for r in getattr(cfg, "repeater", []) if int(r) > 0]
    tiempo_mins = int(getattr(cfg, "control_tiempo_minutos", 15))
    cooldown_seg = int(getattr(cfg, "control_cooldown_segundos", 20))
    tgs_rapidos = [int(t) for t in getattr(cfg, "control_tgs_rapidos", []) if int(t) > 0]

    admin_habilitado = bool(admin_pw)
    habilitado = bool(bm_key and admin_pw and slots_hab and reps)
    return {
        "habilitado": habilitado,
        "admin_habilitado": admin_habilitado,
        "bm_key": bm_key,
        "admin_pw": admin_pw,
        "slots": slots_hab,
        "reps": reps,
        "tiempo_minutos": max(0, tiempo_mins),
        "cooldown_segundos": max(0, cooldown_seg),
        "tgs_rapidos": tgs_rapidos,
    }


def es_admin_autenticado():
    info = obtener_config_control()
    if not info["admin_habilitado"]:
        return False
    return bool(session.get("admin_ok") is True)


def obtener_nombre_tg_bm(tg):
    try:
        r = requests.get(f"https://api.brandmeister.network/v2/talkgroup/{int(tg)}", timeout=4)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict):
                return (data.get("Name") or data.get("name") or "").strip()
    except Exception:
        pass
    return ""


def obtener_nombre_rep_bm(rep_id):
    try:
        r = requests.get(f"https://api.brandmeister.network/v2/device/{int(rep_id)}", timeout=4)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict):
                callsign = (data.get("callsign") or "").strip()
                if callsign:
                    db.actualizar_nombre_repetidora(rep_id, callsign)
                    return callsign
    except Exception:
        pass
    return f"ID {rep_id}"


def consultar_enlaces_bm_rep(rep_id):
    tgs_locales = set(getattr(cfg, "tg_locales", [9]))
    try:
        r = requests.get(f"https://api.brandmeister.network/v2/device/{int(rep_id)}/talkgroup", timeout=6)
        if r.status_code != 200:
            return False, {}
        lista = r.json()
        if not isinstance(lista, list):
            return False, {}
    except Exception:
        return False, {}

    enlaces = {}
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
        enlaces.setdefault(slot, [])
        if tg not in enlaces[slot]:
            enlaces[slot].append(tg)
    return True, enlaces


def desvincular_tg_bm_api(bm_key, rep_id, slot, tg, hacer_drop=True):
    tgs_fijos = set(getattr(cfg, "tg_estaticos", []))
    rep_id = int(rep_id)
    slot = int(slot)
    tg = int(tg)

    if tg in tgs_fijos:
        return False, f"El TG {tg} está protegido en tg_estaticos."

    headers = {
        "Authorization": f"Bearer {bm_key}",
        "Accept": "application/json",
    }
    try:
        url_del = f"https://api.brandmeister.network/v2/device/{rep_id}/talkgroup/{slot}/{tg}"
        r = requests.delete(url_del, headers=headers, timeout=8)
        if r.status_code not in (200, 201, 204, 404):
            return False, f"BrandMeister rechazó la desconexión (HTTP {r.status_code})."
    except Exception as e:
        return False, f"Error de conexión con BrandMeister: {e}"

    if hacer_drop:
        try:
            url_drop = f"https://api.brandmeister.network/v2/device/{rep_id}/action/dropDynamicGroups/{slot}"
            requests.get(url_drop, headers=headers, timeout=8)
        except Exception:
            pass

    return True, ""


def enviar_telegram_aviso(mensaje):
    if not getattr(cfg, "telegram", False):
        return
    token = (getattr(cfg, "telegram_api_hash", "") or "").strip()
    chat_id = (getattr(cfg, "telegram_api_id", "") or "").strip()
    if not token or not chat_id:
        return
    try:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        requests.post(url, json={"chat_id": chat_id, "text": mensaje}, timeout=8)
    except Exception:
        pass


HTML_DASHBOARD = """<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{{ titulo }}</title>
  <style>
    :root {
      --bg: #0f172a;
      --card: #1e293b;
      --card-border: #334155;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --green: #22c55e;
      --amber: #f59e0b;
      --red: #ef4444;
      --purple: #a855f7;
    }
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      padding: 20px;
    }
    .container { max-width: 1180px; margin: 0 auto; }

    header {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
      padding-bottom: 16px;
      margin-bottom: 20px;
      border-bottom: 1px solid var(--card-border);
    }
    header h1 { font-size: 1.4rem; font-weight: 700; display: flex; align-items: center; gap: 10px; }
    .status-bar { display: flex; align-items: center; gap: 16px; font-size: 0.9rem; color: var(--muted); }
    .dot {
      display: inline-block; width: 10px; height: 10px; border-radius: 50%;
      background: var(--green); box-shadow: 0 0 8px var(--green);
      margin-right: 6px;
    }
    .dot.warn { background: var(--amber); box-shadow: 0 0 8px var(--amber); animation: pulse 1.2s infinite; }
    .dot.offline { background: var(--red); box-shadow: 0 0 8px var(--red); }

    .bm-alert {
      background: rgba(245, 158, 11, 0.14);
      border: 1px solid rgba(245, 158, 11, 0.65);
      border-left: 5px solid var(--amber);
      border-radius: 10px;
      padding: 14px 16px;
      margin-bottom: 20px;
      display: none;
    }
    .bm-alert.visible { display: block; }
    .bm-alert-title {
      font-weight: 700;
      font-size: 1rem;
      color: #fde68a;
      margin-bottom: 4px;
      display: flex;
      align-items: center;
      gap: 8px;
    }
    .bm-alert-desc { font-size: 0.88rem; color: #fef3c7; }
    .bm-alert-meta { font-size: 0.8rem; color: #fcd34d; margin-top: 6px; }

    .section-title {
      font-size: 1.1rem; font-weight: 600; margin: 24px 0 14px;
      display: flex; align-items: center; justify-content: space-between; gap: 12px;
      color: #e2e8f0;
    }
    .grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 16px;
    }

    .card {
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 12px;
      padding: 16px;
      transition: border-color 0.2s, box-shadow 0.2s;
    }
    .card.tx-live {
      border-color: var(--red);
      box-shadow: 0 0 0 1px rgba(239, 68, 68, 0.5), 0 0 22px rgba(239, 68, 68, 0.22);
    }
    .card.qso-active { border-color: rgba(34, 197, 94, 0.55); }
    .card.qso-paused { border-color: rgba(245, 158, 11, 0.45); }
    .card.qso-linked { border-color: rgba(56, 189, 248, 0.4); }

    .card-head {
      display: flex; justify-content: space-between; align-items: center;
      gap: 8px; margin-bottom: 12px;
    }
    .slot-title { font-weight: 700; font-size: 1.05rem; }
    .badges { display: flex; flex-wrap: wrap; gap: 6px; }

    .badge {
      font-size: 0.72rem; font-weight: 700; padding: 3px 8px;
      border-radius: 999px; text-transform: uppercase; letter-spacing: 0.03em;
    }
    .b-tx { background: rgba(239, 68, 68, 0.2); color: #fca5a5; border: 1px solid var(--red); animation: pulse 1.2s infinite; }
    .b-qso { background: rgba(34, 197, 94, 0.16); color: #86efac; border: 1px solid rgba(34, 197, 94, 0.4); }
    .b-paused { background: rgba(245, 158, 11, 0.16); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.4); }
    .b-linked { background: rgba(56, 189, 248, 0.16); color: #7dd3fc; border: 1px solid rgba(56, 189, 248, 0.45); }
    .b-free { background: rgba(148, 163, 184, 0.12); color: var(--muted); border: 1px solid var(--card-border); }
    .b-local { background: rgba(168, 85, 247, 0.18); color: #d8b4fe; }
    .b-estatico { background: rgba(56, 189, 248, 0.18); color: #7dd3fc; }
    .b-dinamico { background: rgba(245, 158, 11, 0.18); color: #fde68a; }
    .b-ctrl { background: rgba(34, 197, 94, 0.18); color: #bbf7d0; border: 1px solid rgba(34, 197, 94, 0.35); }
    .b-externo { background: rgba(56, 189, 248, 0.18); color: #bae6fd; }

    @keyframes pulse {
      0%, 100% { opacity: 1; }
      50% { opacity: 0.55; }
    }

    .tx-banner {
      background: rgba(239, 68, 68, 0.14);
      border: 1px solid rgba(239, 68, 68, 0.45);
      border-radius: 8px;
      padding: 10px 12px;
      margin-bottom: 12px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
    }
    .tx-call { font-size: 1.15rem; font-weight: 800; color: #fecaca; }
    .tx-name { font-size: 0.85rem; color: #fca5a5; }
    .tx-timer {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 1.05rem; font-weight: 700; color: #fecaca;
      background: rgba(239, 68, 68, 0.25); padding: 4px 8px; border-radius: 6px;
    }

    .tg-row {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 10px;
    }
    .tg-info { font-size: 0.98rem; font-weight: 600; color: #f8fafc; }
    .btn-hoseline {
      display: inline-flex;
      align-items: center;
      gap: 5px;
      text-decoration: none;
      background: rgba(56, 189, 248, 0.14);
      color: #7dd3fc;
      border: 1px solid rgba(56, 189, 248, 0.45);
      border-radius: 7px;
      padding: 4px 10px;
      font-size: 0.78rem;
      font-weight: 700;
      white-space: nowrap;
      transition: background 0.15s, border-color 0.15s;
    }
    .btn-hoseline:hover {
      background: rgba(56, 189, 248, 0.24);
      border-color: var(--accent);
    }
    .tg-empty { font-size: 0.9rem; color: var(--muted); padding: 10px 0; }
    .linked-idle {
      font-size: 0.84rem;
      color: #bae6fd;
      background: rgba(56, 189, 248, 0.08);
      border: 1px solid rgba(56, 189, 248, 0.22);
      border-radius: 8px;
      padding: 8px 12px;
      margin: 8px 0;
    }
    .ctrl-countdown {
      font-size: 0.82rem;
      color: #bbf7d0;
      background: rgba(34, 197, 94, 0.1);
      border: 1px solid rgba(34, 197, 94, 0.28);
      border-radius: 8px;
      padding: 7px 11px;
      margin: 8px 0;
      display: flex;
      justify-content: space-between;
      align-items: center;
    }

    .rueda-box {
      background: rgba(15, 23, 42, 0.55);
      border: 1px solid rgba(51, 65, 85, 0.8);
      border-radius: 8px;
      padding: 10px 12px;
      margin: 10px 0;
    }
    .rueda-label { font-size: 0.78rem; color: var(--muted); margin-bottom: 6px; font-weight: 600; }
    .rueda-list { display: flex; flex-wrap: wrap; gap: 6px; }
    .call-chip {
      font-size: 0.82rem; font-weight: 600;
      padding: 3px 9px; border-radius: 6px;
      background: #0f172a; border: 1px solid #334155; color: #e2e8f0;
    }
    .call-chip.speaking {
      background: rgba(239, 68, 68, 0.25);
      border-color: var(--red);
      color: #fecaca;
    }

    .card-foot {
      display: flex; flex-wrap: wrap; justify-content: space-between; gap: 8px;
      margin-top: 10px; padding-top: 10px;
      border-top: 1px solid rgba(51, 65, 85, 0.7);
      font-size: 0.8rem; color: var(--muted);
    }

    /* Panel de Control Remoto */
    .ctrl-panel {
      background: var(--card);
      border: 1px solid var(--card-border);
      border-radius: 12px;
      padding: 16px;
      margin-top: 18px;
    }
    .ctrl-top {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
    }
    .ctrl-title { font-weight: 700; font-size: 1rem; color: #f8fafc; }
    .ctrl-sub { font-size: 0.82rem; color: var(--muted); }
    .ctrl-auth-form {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    .ctrl-input {
      background: #0f172a;
      border: 1px solid var(--card-border);
      color: var(--text);
      padding: 8px 12px;
      border-radius: 8px;
      font-size: 0.9rem;
    }
    .ctrl-input:focus { outline: none; border-color: var(--accent); }
    .btn {
      border: none;
      border-radius: 8px;
      padding: 8px 14px;
      font-size: 0.86rem;
      font-weight: 700;
      cursor: pointer;
      transition: opacity 0.15s, transform 0.05s;
    }
    .btn:hover { opacity: 0.9; }
    .btn:active { transform: scale(0.98); }
    .btn:disabled { opacity: 0.45; cursor: not-allowed; }
    .btn-primary { background: var(--accent); color: #0f172a; }
    .btn-green { background: var(--green); color: #052e16; }
    .btn-danger { background: rgba(239, 68, 68, 0.2); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.5); }
    .btn-ghost { background: rgba(148, 163, 184, 0.14); color: var(--text); border: 1px solid var(--card-border); }
    .btn-chip {
      background: #0f172a;
      color: #7dd3fc;
      border: 1px solid #334155;
      padding: 5px 10px;
      font-size: 0.8rem;
      border-radius: 6px;
    }
    .ctrl-slots-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
      gap: 14px;
      margin-top: 14px;
    }
    .ctrl-slot-box {
      background: rgba(15, 23, 42, 0.6);
      border: 1px solid #334155;
      border-radius: 10px;
      padding: 14px;
    }
    .ctrl-slot-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
      font-weight: 700;
      font-size: 0.95rem;
    }
    .ctrl-row {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    .ctrl-tg-input {
      width: 135px;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-weight: 700;
    }
    .ctrl-quick {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 9px;
      align-items: center;
    }
    .ctrl-msg {
      margin-top: 10px;
      font-size: 0.85rem;
      padding: 8px 12px;
      border-radius: 8px;
      display: none;
    }
    .ctrl-msg.ok { display: block; background: rgba(34, 197, 94, 0.15); color: #86efac; border: 1px solid rgba(34, 197, 94, 0.4); }
    .ctrl-msg.err { display: block; background: rgba(239, 68, 68, 0.15); color: #fca5a5; border: 1px solid rgba(239, 68, 68, 0.4); }

    /* Ranking Top 5 TGs por TimeSlot (solo visible autenticado) */
    .ranking-section {
      margin-top: 16px;
      padding-top: 14px;
      border-top: 1px solid rgba(51, 65, 85, 0.75);
    }
    .ranking-header {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      margin-bottom: 12px;
    }
    .ranking-title { font-weight: 700; font-size: 0.96rem; color: #f8fafc; }
    .ranking-sub { font-size: 0.8rem; color: var(--muted); }
    .ranking-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(290px, 1fr));
      gap: 14px;
    }
    .ranking-card {
      background: rgba(15, 23, 42, 0.6);
      border: 1px solid #334155;
      border-radius: 10px;
      padding: 14px;
    }
    .ranking-card-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
      font-weight: 700;
      font-size: 0.92rem;
      color: #e2e8f0;
    }
    .ranking-list { display: flex; flex-direction: column; gap: 9px; }
    .rank-row {
      background: rgba(30, 41, 59, 0.65);
      border: 1px solid rgba(51, 65, 85, 0.65);
      border-radius: 8px;
      padding: 8px 10px;
    }
    .rank-top {
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 8px;
      font-size: 0.86rem;
    }
    .rank-left {
      display: flex;
      align-items: center;
      gap: 8px;
      min-width: 0;
    }
    .rank-pos {
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 22px;
      height: 22px;
      border-radius: 6px;
      font-size: 0.76rem;
      font-weight: 800;
      flex-shrink: 0;
      background: rgba(148, 163, 184, 0.16);
      color: #cbd5e1;
    }
    .rank-pos.p1 { background: rgba(245, 158, 11, 0.25); color: #fcd34d; border: 1px solid rgba(245, 158, 11, 0.5); }
    .rank-pos.p2 { background: rgba(203, 213, 225, 0.2); color: #f1f5f9; border: 1px solid rgba(203, 213, 225, 0.45); }
    .rank-pos.p3 { background: rgba(194, 120, 72, 0.25); color: #fdba74; border: 1px solid rgba(194, 120, 72, 0.5); }
    .rank-tg {
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
      color: #f8fafc;
      font-weight: 600;
    }
    .rank-stats {
      font-size: 0.78rem;
      color: #7dd3fc;
      font-weight: 700;
      white-space: nowrap;
    }
    .rank-bar-bg {
      margin-top: 6px;
      height: 5px;
      background: rgba(51, 65, 85, 0.6);
      border-radius: 999px;
      overflow: hidden;
    }
    .rank-bar-fill {
      height: 100%;
      background: linear-gradient(90deg, #38bdf8, #22c55e);
      border-radius: 999px;
    }
    .rank-meta {
      display: flex;
      justify-content: space-between;
      font-size: 0.74rem;
      color: var(--muted);
      margin-top: 4px;
    }

    .filter-input {
      background: var(--card); border: 1px solid var(--card-border); color: var(--text);
      padding: 7px 12px; border-radius: 8px; font-size: 0.88rem; width: 260px; max-width: 100%;
    }
    .filter-input:focus { outline: none; border-color: var(--accent); }

    .table-wrap {
      background: var(--card); border: 1px solid var(--card-border);
      border-radius: 12px; overflow-x: auto;
    }
    table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
    th, td { padding: 11px 14px; text-align: left; border-bottom: 1px solid rgba(51, 65, 85, 0.7); }
    th { background: rgba(15, 23, 42, 0.65); color: var(--muted); font-weight: 600; font-size: 0.78rem; text-transform: uppercase; }
    tr:last-child td { border-bottom: none; }
    tr:hover td { background: rgba(56, 189, 248, 0.04); }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    .empty-msg { padding: 24px; text-align: center; color: var(--muted); }
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>📻 {{ titulo }}</h1>
      <div class="status-bar">
        <span><span id="conn-dot" class="dot"></span><span id="conn-txt">En línea</span></span>
        <span class="mono" id="utc-clock">--:--:-- UTC</span>
      </div>
    </header>

    <div id="bm-alert" class="bm-alert">
      <div class="bm-alert-title">⚠️ Falla / Demora detectada en la red BrandMeister</div>
      <div id="bm-alert-desc" class="bm-alert-desc">
        Los paquetes de BrandMeister están llegando con retraso superior al límite configurado.
      </div>
      <div id="bm-alert-meta" class="bm-alert-meta"></div>
    </div>

    <div class="section-title">
      <span>⚡ Estado en Vivo (Live View)</span>
    </div>
    <div id="live-slots" class="grid">
      <div class="card"><div class="tg-empty">Cargando estado en vivo...</div></div>
    </div>

    <div id="ctrl-wrapper" style="display:none;">
      <div class="ctrl-panel">
        <div class="ctrl-top">
          <div>
            <div id="ctrl-title" class="ctrl-title">🎛️ Control de Talkgroups por TimeSlot</div>
            <div id="ctrl-subtitle" class="ctrl-sub">Enlace temporal independiente por ranura con desconexión automática por inactividad</div>
          </div>
          <div id="ctrl-auth-area"></div>
        </div>
        <div id="ctrl-msg" class="ctrl-msg"></div>
        <div id="ctrl-body"></div>
        <div id="ranking-body"></div>
      </div>
    </div>

    <div id="ext-section" style="display:none;">
      <div class="section-title">
        <span>🌐 TGs Externos Activos (Internet)</span>
      </div>
      <div id="live-ext" class="grid"></div>
    </div>

    <div class="section-title">
      <span>📜 Histórico de QSOs (Últimas {{ horas }} hs)</span>
      <input id="filtro" class="filter-input" type="text" placeholder="Filtrar por indicativo, TG o slot..." />
    </div>
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Fecha / Hora (UTC)</th>
            <th>Tipo</th>
            <th>Repetidora / Slot</th>
            <th>TG</th>
            <th>Participantes</th>
            <th>Cambios</th>
            <th>Última señal</th>
          </tr>
        </thead>
        <tbody id="hist-body">
          <tr><td colspan="7" class="empty-msg">Cargando histórico...</td></tr>
        </tbody>
      </table>
    </div>
  </div>

  <script>
    let historicoCache = [];
    let serverOffset = 0;
    let ultimoLiveData = null;
    let controlRenderHash = "";
    let rankingCache = null;
    let rankingRenderHash = "";
    let ultimoFetchRanking = 0;
    let rankingCargando = false;

    function esc(str) {
      return String(str || "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function fmtSegundos(seg) {
      seg = Math.max(0, Math.floor(seg));
      const m = Math.floor(seg / 60);
      const s = seg % 60;
      return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
    }

    function fmtDuracionHumana(seg) {
      seg = Math.max(0, Math.floor(seg));
      if (seg < 60) return `${seg}s`;
      const m = Math.floor(seg / 60);
      const s = seg % 60;
      if (m < 60) return `${m}m ${s}s`;
      const h = Math.floor(m / 60);
      const rm = m % 60;
      return `${h}h ${rm}m`;
    }

    function fmtHace(ts, ahora) {
      if (!ts) return "sin actividad reciente";
      const diff = Math.max(0, ahora - ts);
      if (diff < 60) return `hace ${diff}s`;
      if (diff < 3600) return `hace ${Math.floor(diff / 60)}m`;
      return `hace ${Math.floor(diff / 3600)}h`;
    }

    function fmtFechaUtc(ts) {
      if (!ts) return "-";
      const d = new Date(ts * 1000);
      const dd = String(d.getUTCDate()).padStart(2, "0");
      const mm = String(d.getUTCMonth() + 1).padStart(2, "0");
      const hh = String(d.getUTCHours()).padStart(2, "0");
      const mi = String(d.getUTCMinutes()).padStart(2, "0");
      const ss = String(d.getUTCSeconds()).padStart(2, "0");
      return `${dd}/${mm} ${hh}:${mi}:${ss}`;
    }

    function badgeTipoTg(tgTipo) {
      if (tgTipo === "LOCAL") return '<span class="badge b-local">TG Local</span>';
      if (tgTipo === "ESTATICO") return '<span class="badge b-estatico">Estático</span>';
      if (tgTipo === "DINAMICO") return '<span class="badge b-dinamico">Dinámico</span>';
      if (tgTipo === "CONTROL_WEB") return '<span class="badge b-ctrl">Control Web</span>';
      if (tgTipo === "EXTERNO") return '<span class="badge b-externo">Internet</span>';
      return "";
    }

    function badgeEstado(item) {
      if (item.tx_activo) return '<span class="badge b-tx">🔴 TX EN VIVO</span>';
      if (item.estado === "CONFIRMADO") return '<span class="badge b-qso">En QSO</span>';
      if (item.estado === "SOLICITADO") return '<span class="badge b-paused">Solicitado</span>';
      if (item.estado === "QSO_FINALIZADO") return '<span class="badge b-paused">TG Enlazado</span>';
      if (item.estado === "ENLAZADO") return '<span class="badge b-linked">Enlazado</span>';
      return '<span class="badge b-free">Libre</span>';
    }

    function renderCard(item, ahora) {
      const cardClass = item.tx_activo
        ? "card tx-live"
        : item.estado === "CONFIRMADO"
        ? "card qso-active"
        : item.estado === "QSO_FINALIZADO" || item.estado === "SOLICITADO"
        ? "card qso-paused"
        : item.estado === "ENLAZADO"
        ? "card qso-linked"
        : "card";

      const titulo = item.tipo === "slot"
        ? `🗼 ${esc(item.rep_nombre)} · ${esc(item.slot_txt)}`
        : `🌐 TG ${esc(item.tg)}`;

      let txHtml = "";
      if (item.tx_activo) {
        const dur = item.tx_inicio ? ahora - item.tx_inicio : 0;
        const origenTxt = item.tx_origen === "NET" ? "Internet" : "RF";
        txHtml = `
          <div class="tx-banner">
            <div>
              <div class="tx-call">🎙️ ${esc(item.tx_indicativo)} <span style="font-size:0.75rem;opacity:0.85;">(${origenTxt})</span></div>
              ${item.tx_nombre ? `<div class="tx-name">${esc(item.tx_nombre)}</div>` : ""}
            </div>
            <div class="tx-timer">${fmtSegundos(dur)}</div>
          </div>
        `;
      }

      let bodyHtml = "";
      if (item.estado === "LIBRE" && !item.tx_activo) {
        bodyHtml = `<div class="tg-empty">Canal libre, sin actividad reciente.</div>`;
      } else {
        const tgNum = parseInt(item.tg, 10);
        const tgLabel = tgNum > 0
          ? `📢 TG ${esc(tgNum)}${item.tg_nombre ? " — " + esc(item.tg_nombre) : ""}`
          : "";
        const puedeHoseline = Number.isInteger(tgNum) && tgNum > 0 && tgNum !== 4000 && item.tg_tipo !== "LOCAL";
        const hoselineUrl = puedeHoseline
          ? `https://hose.brandmeister.network/?subscribe=${encodeURIComponent(tgNum)}`
          : "";
        const hoselineBtnHtml = puedeHoseline
          ? `<a class="btn-hoseline" href="${esc(hoselineUrl)}" target="_blank" rel="noopener noreferrer" title="Abrir TG ${tgNum} en BrandMeister Hoseline">🎧 Escuchar</a>`
          : "";

        let ctrlTimerHtml = "";
        if (item.control_web && item.control_expira_en > 0) {
          const rest = Math.max(0, item.control_expira_en - ahora);
          ctrlTimerHtml = `
            <div class="ctrl-countdown">
              <span>⏱️ Auto-desconexión por inactividad</span>
              <strong class="mono">${fmtSegundos(rest)}</strong>
            </div>
          `;
        }

        const participantes = item.participantes || [];
        let ruedaHtml = "";
        if (participantes.length > 0) {
          const tituloRueda = (item.estado === "QSO_FINALIZADO" || item.estado === "ENLAZADO")
            ? "🎧 Última rueda en este enlace"
            : "🎧 En la rueda (posiblemente a la escucha)";
          const chips = participantes.map(p => {
            const baseCall = p.replace(" (net)", "");
            const hablando = item.tx_activo && item.tx_indicativo === baseCall;
            return `<span class="call-chip ${hablando ? "speaking" : ""}">${hablando ? "🔴 " : ""}${esc(p)}</span>`;
          }).join("");
          ruedaHtml = `
            <div class="rueda-box">
              <div class="rueda-label">${tituloRueda}</div>
              <div class="rueda-list">${chips}</div>
            </div>
          `;
        } else if (item.estado === "ENLAZADO" && !item.tx_activo && !ctrlTimerHtml) {
          ruedaHtml = `
            <div class="linked-idle">
              🔗 Conectado en BrandMeister · En espera de actividad
            </div>
          `;
        }

        bodyHtml = `
          <div class="tg-row">
            <div class="tg-info">${tgLabel}</div>
            ${hoselineBtnHtml}
          </div>
          ${ctrlTimerHtml}
          ${ruedaHtml}
          <div class="card-foot">
            <span>${item.ultimo_rf ? "📶 " + esc(item.ultimo_rf) : "Sin telemetría RF"}</span>
            <span>${item.cambios ? item.cambios + " cambios · " : ""}${fmtHace(item.ultima_actividad, ahora)}</span>
          </div>
        `;
      }

      return `
        <div class="${cardClass}">
          <div class="card-head">
            <div class="slot-title">${titulo}</div>
            <div class="badges">
              ${badgeTipoTg(item.tg_tipo)}
              ${badgeEstado(item)}
            </div>
          </div>
          ${txHtml}
          ${bodyHtml}
        </div>
      `;
    }

    function mostrarMensajeControl(texto, ok) {
      const box = document.getElementById("ctrl-msg");
      box.textContent = texto;
      box.className = "ctrl-msg " + (ok ? "ok" : "err");
    }

    function limpiarMensajeControl() {
      const box = document.getElementById("ctrl-msg");
      box.className = "ctrl-msg";
      box.textContent = "";
    }

    async function iniciarSesionAdmin(ev) {
      ev.preventDefault();
      const pwInput = document.getElementById("admin-pw-input");
      const password = pwInput ? pwInput.value : "";
      if (!password) return;
      try {
        const r = await fetch("/api/control/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ password })
        });
        const res = await r.json();
        if (res.ok) {
          limpiarMensajeControl();
          controlRenderHash = "";
          rankingRenderHash = "";
          ultimoFetchRanking = 0;
          await actualizarVivo();
        } else {
          mostrarMensajeControl(res.error || "Contraseña incorrecta", false);
        }
      } catch (e) {
        mostrarMensajeControl("Error de red al autenticar", false);
      }
    }

    async function cerrarSesionAdmin() {
      try {
        await fetch("/api/control/logout", { method: "POST" });
        limpiarMensajeControl();
        controlRenderHash = "";
        rankingCache = null;
        rankingRenderHash = "";
        ultimoFetchRanking = 0;
        const rb = document.getElementById("ranking-body");
        if (rb) rb.innerHTML = "";
        await actualizarVivo();
      } catch (e) {}
    }

    function setTgRapido(repId, slot, tg) {
      const inp = document.getElementById(`tg-inp-${repId}-${slot}`);
      if (inp) inp.value = tg;
      conectarTgSlot(repId, slot);
    }

    async function conectarTgSlot(repId, slot) {
      const inp = document.getElementById(`tg-inp-${repId}-${slot}`);
      const tg = parseInt(inp ? inp.value : "0", 10);
      if (!tg || tg <= 0) {
        mostrarMensajeControl("Ingresá un número de TG válido.", false);
        return;
      }
      mostrarMensajeControl(`Conectando TG ${tg} en TS${slot}...`, true);
      try {
        const r = await fetch("/api/control/conectar", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rep_id: repId, slot: slot, tg: tg })
        });
        const res = await r.json();
        mostrarMensajeControl(res.mensaje || res.error || "Listo", Boolean(res.ok));
        if (res.ok) {
          controlRenderHash = "";
          await actualizarVivo();
        }
      } catch (e) {
        mostrarMensajeControl("Error de red al conectar TG.", false);
      }
    }

    async function desconectarTgSlot(repId, slot) {
      mostrarMensajeControl(`Desconectando TS${slot}...`, true);
      try {
        const r = await fetch("/api/control/desconectar", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rep_id: repId, slot: slot })
        });
        const res = await r.json();
        mostrarMensajeControl(res.mensaje || res.error || "Listo", Boolean(res.ok));
        if (res.ok) {
          controlRenderHash = "";
          await actualizarVivo();
        }
      } catch (e) {
        mostrarMensajeControl("Error de red al desconectar slot.", false);
      }
    }

    function renderRanking(datos, ahora) {
      const box = document.getElementById("ranking-body");
      if (!box) return;
      if (!datos || !datos.slots) {
        box.innerHTML = "";
        return;
      }

      const ts1 = datos.slots.TS1 || [];
      const ts2 = datos.slots.TS2 || [];
      const firma = JSON.stringify({ ts1, ts2 });
      const minutoBucket = Math.floor((ahora || 0) / 60);
      const nuevoHash = `${firma}|${minutoBucket}`;
      if (nuevoHash === rankingRenderHash) {
        return;
      }
      rankingRenderHash = nuevoHash;

      function renderSlotRanking(slotLabel, lista) {
        if (!lista || lista.length === 0) {
          return `
            <div class="ranking-card">
              <div class="ranking-card-head">
                <span>🏆 Top 5 · ${esc(slotLabel)}</span>
                <span class="ranking-sub">Sin datos aún</span>
              </div>
              <div class="tg-empty" style="padding:6px 0;">Todavía no hay QSOs registrados en ${esc(slotLabel)}.</div>
            </div>
          `;
        }

        const maxQso = Math.max(1, ...lista.map(x => Number(x.qso_count || 0)));
        const totalQso = lista.reduce((acc, x) => acc + Number(x.qso_count || 0), 0);

        const itemsHtml = lista.map((item, idx) => {
          const pos = idx + 1;
          const posClass = pos === 1 ? "p1" : (pos === 2 ? "p2" : (pos === 3 ? "p3" : ""));
          const qso = Number(item.qso_count || 0);
          const cambios = Number(item.cambios_total || 0);
          const pct = Math.max(6, Math.round((qso / maxQso) * 100));
          const nomTxt = item.tg_nombre ? ` — ${esc(item.tg_nombre)}` : "";
          const qsoTxt = qso === 1 ? "1 QSO" : `${qso} QSOs`;
          const cambiosTxt = cambios === 1 ? "1 cambio" : `${cambios} cambios`;
          const ultTxt = item.ultimo_uso ? fmtHace(Number(item.ultimo_uso), ahora) : "sin fecha";
          return `
            <div class="rank-row">
              <div class="rank-top">
                <div class="rank-left">
                  <span class="rank-pos ${posClass}">${pos}</span>
                  <span class="rank-tg" title="TG ${esc(item.tg)}${nomTxt}">TG ${esc(item.tg)}${nomTxt}</span>
                </div>
                <span class="rank-stats mono">${qsoTxt}</span>
              </div>
              <div class="rank-bar-bg">
                <div class="rank-bar-fill" style="width:${pct}%;"></div>
              </div>
              <div class="rank-meta">
                <span>${cambiosTxt} acumulados</span>
                <span>Último: ${ultTxt}</span>
              </div>
            </div>
          `;
        }).join("");

        return `
          <div class="ranking-card">
            <div class="ranking-card-head">
              <span>🏆 Top 5 · ${esc(slotLabel)}</span>
              <span class="ranking-sub">${totalQso} QSOs en Top 5</span>
            </div>
            <div class="ranking-list">${itemsHtml}</div>
          </div>
        `;
      }

      box.innerHTML = `
        <div class="ranking-section">
          <div class="ranking-header">
            <div>
              <div class="ranking-title">📊 Ranking de TGs más utilizados (Top 5 por TimeSlot)</div>
              <div class="ranking-sub">Estadística persistente acumulada (visible solo con clave)</div>
            </div>
            <button type="button" class="btn btn-chip" onclick="actualizarRanking(true)">🔄 Actualizar</button>
          </div>
          <div class="ranking-grid">
            ${renderSlotRanking("TS1", ts1)}
            ${renderSlotRanking("TS2", ts2)}
          </div>
        </div>
      `;
    }

    async function actualizarRanking(forzar) {
      if (rankingCargando) return;
      const ahoraMs = Date.now();
      if (!forzar && (ahoraMs - ultimoFetchRanking) < 30000) {
        return;
      }
      rankingCargando = true;
      ultimoFetchRanking = ahoraMs;
      try {
        const r = await fetch("/api/control/ranking", { cache: "no-store" });
        if (r.status === 401 || r.status === 400) {
          rankingCache = null;
          rankingRenderHash = "";
          const rb = document.getElementById("ranking-body");
          if (rb) rb.innerHTML = "";
          return;
        }
        if (!r.ok) return;
        const datos = await r.json();
        if (datos && datos.ok) {
          rankingCache = datos;
          if (forzar) rankingRenderHash = "";
          const ahoraSrv = (ultimoLiveData && ultimoLiveData.ahora) || Math.floor(Date.now() / 1000);
          renderRanking(datos, ahoraSrv);
        }
      } catch (e) {
      } finally {
        rankingCargando = false;
      }
    }

    function renderPanelControl(data) {
      const wrapper = document.getElementById("ctrl-wrapper");
      const ctrl = data.control;
      const puedeAdmin = Boolean(ctrl && (ctrl.admin_habilitado || ctrl.habilitado));
      if (!puedeAdmin) {
        wrapper.style.display = "none";
        rankingCache = null;
        rankingRenderHash = "";
        const rb = document.getElementById("ranking-body");
        if (rb) rb.innerHTML = "";
        return;
      }
      wrapper.style.display = "block";

      const titleEl = document.getElementById("ctrl-title");
      const sub = document.getElementById("ctrl-subtitle");
      if (ctrl.habilitado) {
        if (titleEl) titleEl.textContent = "🎛️ Control de Talkgroups por TimeSlot";
        const tiempoTxt = ctrl.tiempo_minutos > 0
          ? `Desconexión automática tras ${ctrl.tiempo_minutos} min de inactividad`
          : "Sin desconexión automática por tiempo";
        sub.textContent = `${tiempoTxt} · Ranuras habilitadas: ${ctrl.slots_permitidos.map(s => "TS" + s).join(" y ")}`;
      } else {
        if (titleEl) titleEl.textContent = "🔐 Panel de Administrador";
        sub.textContent = "Acceso protegido con clave · Ranking Top 5 de TGs por TimeSlot";
      }

      if (ctrl.autenticado) {
        if (!rankingCache) {
          actualizarRanking(true);
        } else {
          actualizarRanking(false);
          renderRanking(rankingCache, data.ahora || Math.floor(Date.now() / 1000));
        }
      } else {
        rankingCache = null;
        rankingRenderHash = "";
        ultimoFetchRanking = 0;
        const rb = document.getElementById("ranking-body");
        if (rb) rb.innerHTML = "";
      }

      const slotsSummary = (data.slots || []).map(s => `${s.rep_id}:${s.slot}:${s.tg}:${s.estado}:${s.es_protegido}:${s.control_web}`).join("|");
      const nuevoHash = `${ctrl.habilitado}|${ctrl.autenticado}|${ctrl.slots_permitidos.join(",")}|${ctrl.tgs_rapidos.join(",")}|${slotsSummary}`;
      if (nuevoHash === controlRenderHash) {
        return;
      }
      controlRenderHash = nuevoHash;

      const authArea = document.getElementById("ctrl-auth-area");
      const bodyArea = document.getElementById("ctrl-body");

      if (!ctrl.autenticado) {
        authArea.innerHTML = `
          <form class="ctrl-auth-form" onsubmit="iniciarSesionAdmin(event)">
            <input id="admin-pw-input" class="ctrl-input" type="password" placeholder="Clave de administrador..." autocomplete="current-password" />
            <button type="submit" class="btn btn-primary">🔓 Desbloquear</button>
          </form>
        `;
        bodyArea.innerHTML = "";
        return;
      }

      authArea.innerHTML = `
        <button type="button" class="btn btn-ghost" onclick="cerrarSesionAdmin()">${ctrl.habilitado ? "🔒 Bloquear control" : "🔒 Bloquear panel"}</button>
      `;

      if (!ctrl.habilitado) {
        bodyArea.innerHTML = "";
        return;
      }

      const slotsFiltrados = (data.slots || []).filter(s => ctrl.slots_permitidos.includes(s.slot));
      if (slotsFiltrados.length === 0) {
        bodyArea.innerHTML = `<div class="tg-empty">No hay ranuras disponibles para controlar.</div>`;
        return;
      }

      const cardsHtml = slotsFiltrados.map(s => {
        const estadoActual = s.tg > 0
          ? `TG ${esc(s.tg)}${s.es_protegido ? " (Estático protegido)" : (s.control_web ? " (Control Web)" : "")}`
          : "Libre";
        const puedeDesconectar = s.tg > 0 && !s.es_protegido;
        const quickHtml = (ctrl.tgs_rapidos && ctrl.tgs_rapidos.length > 0)
          ? `<div class="ctrl-quick">
               <span style="font-size:0.78rem;color:var(--muted);">Rápidos:</span>
               ${ctrl.tgs_rapidos.map(t => `<button type="button" class="btn btn-chip" onclick="setTgRapido(${s.rep_id}, ${s.slot}, ${t})">TG ${t}</button>`).join("")}
             </div>`
          : "";

        return `
          <div class="ctrl-slot-box">
            <div class="ctrl-slot-head">
              <span>🗼 ${esc(s.rep_nombre)} · <strong>${esc(s.slot_txt)}</strong></span>
              <span style="font-size:0.8rem;color:var(--muted);">${estadoActual}</span>
            </div>
            <div class="ctrl-row">
              <input id="tg-inp-${s.rep_id}-${s.slot}" class="ctrl-input ctrl-tg-input" type="number" min="1" max="99999999" placeholder="N° TG (ej. 748)" />
              <button type="button" class="btn btn-green" onclick="conectarTgSlot(${s.rep_id}, ${s.slot})">🔗 Conectar</button>
              <button type="button" class="btn btn-danger" ${puedeDesconectar ? "" : "disabled"} onclick="desconectarTgSlot(${s.rep_id}, ${s.slot})">🔌 Desconectar</button>
            </div>
            ${quickHtml}
          </div>
        `;
      }).join("");

      bodyArea.innerHTML = `<div class="ctrl-slots-grid">${cardsHtml}</div>`;
    }

    function actualizarBannerBm(bm, ahora) {
      const dot = document.getElementById("conn-dot");
      const txt = document.getElementById("conn-txt");
      const alertBox = document.getElementById("bm-alert");
      const alertDesc = document.getElementById("bm-alert-desc");
      const alertMeta = document.getElementById("bm-alert-meta");

      dot.classList.remove("offline", "warn");

      if (bm && bm.en_falla) {
        dot.classList.add("warn");
        txt.textContent = `Falla / Demora en BM (+${bm.lag_segundos}s)`;
        alertBox.classList.add("visible");
        alertDesc.textContent =
          `Los paquetes de BrandMeister están llegando con +${bm.lag_segundos}s de retraso ` +
          `(límite configurado: ${bm.max_lag_segundos}s). Se descartan eventos atrasados hasta que se normalice.`;
        const desdeTxt = bm.falla_desde ? fmtDuracionHumana(ahora - bm.falla_desde) : "-";
        const detTxt = bm.ultimo_detalle ? ` · Último: ${bm.ultimo_detalle}` : "";
        alertMeta.textContent =
          `Incidencia activa hace ${desdeTxt} · Paquetes descartados: ${bm.paquetes_demorados || 0}${detTxt}`;
      } else {
        txt.textContent = "En línea";
        alertBox.classList.remove("visible");
      }
    }

    async function actualizarVivo() {
      try {
        const r = await fetch("/api/live", { cache: "no-store" });
        if (!r.ok) throw new Error("HTTP " + r.status);
        const data = await r.json();
        ultimoLiveData = data;
        const ahora = data.ahora || Math.floor(Date.now() / 1000);
        serverOffset = ahora - Math.floor(Date.now() / 1000);

        actualizarBannerBm(data.bm_status, ahora);
        renderPanelControl(data);

        const slotsEl = document.getElementById("live-slots");
        if (data.slots && data.slots.length > 0) {
          slotsEl.innerHTML = data.slots.map(s => renderCard(s, ahora)).join("");
        } else {
          slotsEl.innerHTML = '<div class="card"><div class="tg-empty">Esperando datos del monitor...</div></div>';
        }

        const extSec = document.getElementById("ext-section");
        const extEl = document.getElementById("live-ext");
        if (data.externos && data.externos.length > 0) {
          extSec.style.display = "block";
          extEl.innerHTML = data.externos.map(e => renderCard(e, ahora)).join("");
        } else {
          extSec.style.display = "none";
        }
      } catch (err) {
        const dot = document.getElementById("conn-dot");
        dot.classList.remove("warn");
        dot.classList.add("offline");
        document.getElementById("conn-txt").textContent = "Sin conexión";
      }
    }

    function renderHistorico() {
      const q = (document.getElementById("filtro").value || "").trim().toLowerCase();
      const tbody = document.getElementById("hist-body");
      const filtrados = historicoCache.filter(ev => {
        if (!q) return true;
        const txt = [
          ev.tipo_evento,
          ev.rep_nombre,
          ev.slot_txt,
          String(ev.tg),
          ev.tg_nombre,
          (ev.participantes || []).join(" ")
        ].join(" ").toLowerCase();
        return txt.includes(q);
      });

      if (filtrados.length === 0) {
        tbody.innerHTML = '<tr><td colspan="7" class="empty-msg">No hay resúmenes de QSO registrados en las últimas horas.</td></tr>';
        return;
      }

      tbody.innerHTML = filtrados.map(ev => `
        <tr>
          <td class="mono">${fmtFechaUtc(ev.timestamp_fin)}</td>
          <td>${esc(ev.tipo_evento)}</td>
          <td>${esc(ev.rep_nombre)} · <strong>${esc(ev.slot_txt)}</strong></td>
          <td><strong>TG ${esc(ev.tg)}</strong>${ev.tg_nombre ? " - " + esc(ev.tg_nombre) : ""}</td>
          <td>${esc((ev.participantes || []).join(", "))}</td>
          <td class="mono">${esc(ev.cambios)}</td>
          <td>${esc(ev.ultimo_rf || "-")}</td>
        </tr>
      `).join("");
    }

    async function actualizarHistorico() {
      try {
        const r = await fetch("/api/historico", { cache: "no-store" });
        if (!r.ok) throw new Error("HTTP " + r.status);
        const data = await r.json();
        historicoCache = data.eventos || [];
        renderHistorico();
      } catch (err) {
        console.error(err);
      }
    }

    function actualizarReloj() {
      const ahora = new Date((Math.floor(Date.now() / 1000) + serverOffset) * 1000);
      const hh = String(ahora.getUTCHours()).padStart(2, "0");
      const mi = String(ahora.getUTCMinutes()).padStart(2, "0");
      const ss = String(ahora.getUTCSeconds()).padStart(2, "0");
      document.getElementById("utc-clock").textContent = `${hh}:${mi}:${ss} UTC`;
    }

    document.getElementById("filtro").addEventListener("input", renderHistorico);

    actualizarReloj();
    actualizarVivo();
    actualizarHistorico();
    setInterval(actualizarReloj, 1000);
    setInterval(actualizarVivo, 1000);
    setInterval(actualizarHistorico, 15000);
  </script>
</body>
</html>
"""


@app.route("/")
def index():
    titulo = getattr(cfg, "web_titulo", "Monitor DMR BrandMeister")
    horas = int(getattr(cfg, "historico_horas", 48))
    return render_template_string(HTML_DASHBOARD, titulo=titulo, horas=horas)


@app.route("/api/live")
def api_live():
    datos = db.obtener_estado_vivo()
    ctrl = obtener_config_control()
    datos["control"] = {
        "habilitado": ctrl["habilitado"],
        "admin_habilitado": ctrl["admin_habilitado"],
        "autenticado": es_admin_autenticado(),
        "slots_permitidos": ctrl["slots"],
        "tiempo_minutos": ctrl["tiempo_minutos"],
        "cooldown_segundos": ctrl["cooldown_segundos"],
        "tgs_rapidos": ctrl["tgs_rapidos"],
    }
    return jsonify(datos)


@app.route("/api/historico")
def api_historico():
    horas = int(getattr(cfg, "historico_horas", 48))
    return jsonify(db.obtener_historico(horas=horas, limite=200))


@app.route("/api/control/login", methods=["POST"])
def api_control_login():
    ctrl = obtener_config_control()
    if not ctrl["admin_habilitado"]:
        return jsonify({"ok": False, "error": "Acceso protegido no configurado en config.py."}), 400

    body = request.get_json(silent=True) or {}
    pw = str(body.get("password") or "")
    if hmac.compare_digest(pw, ctrl["admin_pw"]):
        session["admin_ok"] = True
        return jsonify({"ok": True})
    return jsonify({"ok": False, "error": "Contraseña de administrador incorrecta."}), 401


@app.route("/api/control/logout", methods=["POST"])
def api_control_logout():
    session.pop("admin_ok", None)
    return jsonify({"ok": True})


@app.route("/api/control/ranking")
def api_control_ranking():
    ctrl = obtener_config_control()
    if not ctrl["admin_habilitado"]:
        resp = jsonify({"ok": False, "error": "Sección protegida no configurada en config.py."})
        resp.headers["Cache-Control"] = "no-store"
        return resp, 400
    if not es_admin_autenticado():
        resp = jsonify({"ok": False, "error": "Sesión no autorizada. Desbloqueá el panel primero."})
        resp.headers["Cache-Control"] = "no-store"
        return resp, 401

    datos = db.obtener_ranking_tg(limite=5)
    resp = jsonify({"ok": True, **datos})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/api/control/conectar", methods=["POST"])
def api_control_conectar():
    ctrl = obtener_config_control()
    if not ctrl["habilitado"]:
        return jsonify({"ok": False, "error": "Control remoto no configurado en config.py."}), 400
    if not es_admin_autenticado():
        return jsonify({"ok": False, "error": "Sesión no autorizada. Desbloqueá el control primero."}), 401

    body = request.get_json(silent=True) or {}
    try:
        rep_id = int(body.get("rep_id") or ctrl["reps"][0])
        slot = int(body.get("slot") or 0)
        tg = int(body.get("tg") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Parámetros inválidos."}), 400

    if rep_id not in ctrl["reps"]:
        return jsonify({"ok": False, "error": f"Repetidora {rep_id} no permitida."}), 400
    if slot not in ctrl["slots"]:
        return jsonify({"ok": False, "error": f"El TS{slot} no está habilitado para control remoto."}), 400

    tgs_locales = set(getattr(cfg, "tg_locales", [9]))
    tgs_fijos = set(getattr(cfg, "tg_estaticos", []))
    if tg <= 0 or tg == 4000 or tg in tgs_locales:
        return jsonify({"ok": False, "error": f"El TG {tg} no puede enlazarse por red (local o reservado)."}), 400

    ahora = int(time.time())
    clave = f"rep_{rep_id}_ts{slot}"
    previo = db.obtener_control_enlace(clave)
    if previo and ctrl["cooldown_segundos"] > 0:
        transcurrido = ahora - int(previo.get("ultimo_cambio_en") or 0)
        if transcurrido < ctrl["cooldown_segundos"]:
            falta = ctrl["cooldown_segundos"] - transcurrido
            return jsonify({"ok": False, "error": f"Esperá {falta}s antes de realizar otro cambio en TS{slot}."}), 429

    # Si había otro TG enlazado por control web en este slot, quitarlo primero para no apilarlos
    if previo and int(previo["tg"]) != tg and int(previo["tg"]) not in tgs_fijos:
        desvincular_tg_bm_api(ctrl["bm_key"], rep_id, slot, int(previo["tg"]), hacer_drop=False)

    # Si el TG pedido ya está en tg_estaticos, no hace falta re-agregarlo en BM; solo aseguramos enlace
    if tg not in tgs_fijos:
        headers = {
            "Authorization": f"Bearer {ctrl['bm_key']}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        try:
            url_post = f"https://api.brandmeister.network/v2/device/{rep_id}/talkgroup"
            r = requests.post(url_post, headers=headers, json={"slot": slot, "group": tg}, timeout=8)
            if r.status_code not in (200, 201, 204):
                return jsonify({
                    "ok": False,
                    "error": f"BrandMeister rechazó el enlace (HTTP {r.status_code}). Verificá tu bm_api_key."
                }), 502
        except Exception as e:
            return jsonify({"ok": False, "error": f"Error conectando con BrandMeister: {e}"}), 502

    tg_nombre = obtener_nombre_tg_bm(tg)
    rep_nombre = obtener_nombre_rep_bm(rep_id)
    slot_txt = f"TS{slot}"

    if tg not in tgs_fijos:
        db.registrar_control_enlace(rep_id, slot, tg, tg_nombre, ctrl["tiempo_minutos"])

    db.sincronizar_slot_enlazado(
        clave=clave,
        rep_id=rep_id,
        rep_nombre=rep_nombre,
        slot=slot,
        slot_txt=slot_txt,
        tg=tg,
        tg_nombre=tg_nombre,
        tg_tipo="ESTATICO" if tg in tgs_fijos else "DINAMICO",
        mantener_rueda=False,
        forzar=True,
    )

    tg_label = f"{tg} - {tg_nombre}" if tg_nombre else str(tg)
    tiempo_msg = f" (auto-desconexión en {ctrl['tiempo_minutos']} min)" if (ctrl["tiempo_minutos"] > 0 and tg not in tgs_fijos) else ""
    enviar_telegram_aviso(
        f"🎛️ Enlace remoto desde Panel Web\n"
        f"🗼 Repetidora: {rep_nombre} | 🔀 {slot_txt}\n"
        f"📢 TG conectado: {tg_label}\n"
        f"⏱️ Tiempo de inactividad: {ctrl['tiempo_minutos']} min"
    )

    return jsonify({"ok": True, "mensaje": f"✅ TG {tg_label} conectado en {slot_txt}{tiempo_msg}."})


@app.route("/api/control/desconectar", methods=["POST"])
def api_control_desconectar():
    ctrl = obtener_config_control()
    if not ctrl["habilitado"]:
        return jsonify({"ok": False, "error": "Control remoto no configurado en config.py."}), 400
    if not es_admin_autenticado():
        return jsonify({"ok": False, "error": "Sesión no autorizada. Desbloqueá el control primero."}), 401

    body = request.get_json(silent=True) or {}
    try:
        rep_id = int(body.get("rep_id") or ctrl["reps"][0])
        slot = int(body.get("slot") or 0)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Parámetros inválidos."}), 400

    if rep_id not in ctrl["reps"] or slot not in ctrl["slots"]:
        return jsonify({"ok": False, "error": "Repetidora o TimeSlot no permitido."}), 400

    tgs_fijos = set(getattr(cfg, "tg_estaticos", []))
    tgs_locales = getattr(cfg, "tg_locales", [9])
    clave = f"rep_{rep_id}_ts{slot}"
    slot_txt = f"TS{slot}"

    previo = db.obtener_control_enlace(clave)
    tg_objetivo = int(previo["tg"]) if previo else 0

    if tg_objetivo <= 0:
        ok_api, enlaces = consultar_enlaces_bm_rep(rep_id)
        if ok_api:
            for cand in enlaces.get(slot, []):
                if cand not in tgs_fijos:
                    tg_objetivo = int(cand)
                    break
            if tg_objetivo <= 0 and enlaces.get(slot):
                tg_objetivo = int(enlaces[slot][0])

    if tg_objetivo <= 0:
        db.eliminar_control_enlace(clave)
        db.marcar_slot_libre(clave, rep_id=rep_id, slot=slot, slot_txt=slot_txt)
        return jsonify({"ok": True, "mensaje": f"ℹ️ {slot_txt} ya se encontraba libre."})

    if tg_objetivo in tgs_fijos:
        return jsonify({
            "ok": False,
            "error": f"🛡️ El TG {tg_objetivo} está protegido en tg_estaticos y no puede desconectarse."
        }), 403

    ok_del, err_msg = desvincular_tg_bm_api(ctrl["bm_key"], rep_id, slot, tg_objetivo, hacer_drop=True)
    if not ok_del:
        return jsonify({"ok": False, "error": err_msg}), 502

    db.eliminar_control_enlace(clave)
    rep_nombre = obtener_nombre_rep_bm(rep_id)

    # Revisar si queda algún TG estático protegido en ese slot
    ok_api, enlaces_rest = consultar_enlaces_bm_rep(rep_id)
    restantes = enlaces_rest.get(slot, []) if ok_api else []
    tg_rem = next((int(x) for x in restantes if int(x) != tg_objetivo), 0)

    if tg_rem > 0:
        db.sincronizar_slot_enlazado(
            clave=clave,
            rep_id=rep_id,
            rep_nombre=rep_nombre,
            slot=slot,
            slot_txt=slot_txt,
            tg=tg_rem,
            tg_nombre=obtener_nombre_tg_bm(tg_rem),
            tg_tipo="ESTATICO" if tg_rem in tgs_fijos else "DINAMICO",
            mantener_rueda=False,
            forzar=True,
        )
    else:
        db.marcar_slot_libre(clave, rep_id=rep_id, rep_nombre=rep_nombre, slot=slot, slot_txt=slot_txt)

    enviar_telegram_aviso(
        f"🔌 Desconexión manual desde Panel Web\n"
        f"🗼 Repetidora: {rep_nombre} | 🔀 {slot_txt}\n"
        f"📢 TG liberado: {tg_objetivo}"
    )

    return jsonify({"ok": True, "mensaje": f"🔌 TG {tg_objetivo} desconectado de {slot_txt}."})


if __name__ == "__main__":
    db.inicializar_db()
    host = getattr(cfg, "web_host", "0.0.0.0")
    port = int(getattr(cfg, "web_port", 8080))
    print(f"🌐 Iniciando panel web en http://{host}:{port}", flush=True)
    app.run(host=host, port=port, debug=False, threaded=True)
