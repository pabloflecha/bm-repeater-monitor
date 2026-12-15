# ==============================================================================
# PLANTILLA DE CONFIGURACIÓN - MONITOR DE REPETIDORA BRANDMEISTER
# Renombra o copia este archivo como "config.py" y completa tus datos reales.
# ==============================================================================

# --- REPETIDORA Y GRUPOS (TALKGROUPS) ---

# Lista de IDs numéricos de BrandMeister de las repetidoras a monitorear (ej: [748100])
repeater = []

# Lista de TGs externos a monitorear incluso cuando tu repetidora no esté conectada (ej: [748, 722])
# IMPORTANTE: No incluyas aquí TGs locales como el 9.
talkgroups = []

# Lista de TGs fijos/estáticos configurados en tu repetidora (no generan aviso de desconexión)
tg_estaticos = []

# Lista de TGs estrictamente locales (por defecto [9]).
# Solo se monitorean en RF de tu repetidora; nunca se suscriben ni se reportan por internet.
tg_locales = [9]

# Lista de indicativos a ignorar (ej: balizas, pruebas automáticas o tráfico no deseado: ["CX9TEST"])
noisy_calls = []


# --- TIEMPOS Y FILTROS DE ACTIVIDAD ---

# Duración mínima en segundos de un PTT para ser tomado en cuenta en TGs estáticos, locales o externos
min_duration = 2

# Segundos mínimos de PTT para considerar que un TG dinámico quedó confirmado y no fue solo un toque
tiempo_solicitud = 3

# Segundos de inactividad tras el último PTT para avisar el fin de un QSO
tiempo_fin_qso = 180

# Segundos de inactividad tras los cuales se asume que el TG dinámico se desconectó del repetidor
tiempo_perdida_tg = 600

# Demora máxima aceptable (en segundos) de los paquetes recibidos desde BrandMeister.
# Si los paquetes superan este atraso, se descartan y se emite aviso de falla/demora en BM
# tanto por Telegram como en el panel web, avisando nuevamente cuando se normalice.
max_lag_segundos = 60

# Intervalo en segundos para consultar la API v2 de BrandMeister (/v2/device/{id}/talkgroup)
# y confirmar los TGs enlazados en cada TimeSlot del panel web (0 para desactivar).
bm_api_sync_segundos = 60

# --- TELEMETRÍA RF Y LOGS ---

# Calibración de escala S: nivel en dBm equivalente a S9 (estándar VHF/UHF: -73.0)
# Ajusta este valor si las lecturas de tu módem/repetidora salen desplazadas.
s9_dbm = -73.0

# Mostrar en la consola/journald cada transmisión individual aunque no dispare alerta de Telegram
verbose = False


# --- NOTIFICACIONES POR TELEGRAM (BOT API) ---

# Activar (True) o desactivar (False) el envío de mensajes a Telegram
telegram = False

# ID del chat, usuario o grupo/supergrupo destino (si es grupo, lleva signo menos, ej: "-1001234567890")
telegram_api_id = ""

# Token del Bot entregado por @BotFather (ej: "123456789:ABCdefGHIjklMNOpqrSTUvwxYZ")
telegram_api_hash = ""


# --- PANEL WEB E HISTÓRICO (OPCIONAL) ---

# Título mostrado en el panel web
web_titulo = "Monitor DMR BrandMeister"

# Dirección y puerto de escucha del servidor web (usa "127.0.0.1" si usas Caddy/Nginx como proxy)
web_host = "0.0.0.0"
web_port = 8080

# Horas de retención de los resúmenes de QSO en el histórico web
historico_horas = 48

