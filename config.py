# Adaptar las variables a lo que necesite
talkgroups = []             # Talkgroups externos a monitorear (ej.)
callsigns = []              # Indicativos específicos
repeater =  []       # ID numérico de tu repetidora
tg_estaticos = []    # Talkgroups FIJOS/ESTÁTICOS en tu repetidora (no avisan desconexión)
noisy_calls = []            # Indicativos ignorados
min_duration = 1            # Duración mínima para reportar actividad en TG externo
tiempo_solicitud = 3        # Transmisión menor a este tiempo = "Pedido de conexión" (< 3s)
tiempo_fin_qso = 300        # Silencio para dar por terminada la charla (300s = 5 min)
tiempo_perdida_tg = 600     # Tiempo en que se estima la desconexion de un TG dinamico
verbose = True

telegram = True
telegram_api_id = "TU_CHAT_ID_O_GRUPO"
telegram_api_hash = "TU_TOKEN_DE_BOTFATHER"
telegram_username = ""
phone = ""
