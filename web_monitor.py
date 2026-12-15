from flask import Flask, jsonify, render_template_string
import config as cfg
import db

app = Flask(__name__)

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

    .tg-info { font-size: 0.98rem; font-weight: 600; margin-bottom: 10px; color: #f8fafc; }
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
        const tgLabel = item.tg
          ? `📢 TG ${esc(item.tg)}${item.tg_nombre ? " — " + esc(item.tg_nombre) : ""}`
          : "";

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
        } else if (item.estado === "ENLAZADO" && !item.tx_activo) {
          ruedaHtml = `
            <div class="linked-idle">
              🔗 Conectado en BrandMeister · En espera de actividad
            </div>
          `;
        }

        bodyHtml = `
          <div class="tg-info">${tgLabel}</div>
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
        const ahora = data.ahora || Math.floor(Date.now() / 1000);
        serverOffset = ahora - Math.floor(Date.now() / 1000);

        actualizarBannerBm(data.bm_status, ahora);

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
    return jsonify(db.obtener_estado_vivo())


@app.route("/api/historico")
def api_historico():
    horas = int(getattr(cfg, "historico_horas", 48))
    return jsonify(db.obtener_historico(horas=horas, limite=200))


if __name__ == "__main__":
    db.inicializar_db()
    host = getattr(cfg, "web_host", "0.0.0.0")
    port = int(getattr(cfg, "web_port", 8080))
    print(f"🌐 Iniciando panel web en http://{host}:{port}", flush=True)
    app.run(host=host, port=port, debug=False, threaded=True)
