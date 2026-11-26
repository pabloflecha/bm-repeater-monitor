# Adaptar las variables a lo que necesite
talkgroups = []             # Talkgroups externos a monitorear (ej.)
callsigns = []              # Indicativos específicos
repeater =         # ID numérico de tu repetidora
noisy_calls = []            # Indicativos ignorados
min_duration = 1            # Minimo de duración en segundos de un evento
min_silence = 10            # Minimo tiempo de silenncio en segundos
tiempo_solicitud = 3        # Segundos límite para "Pedido de conexión" (< 3s)
tiempo_perdida_tg = 600     # Segundos de caída dinámica en BM (600 = 10 min)
verbose = True

telegram = True
telegram_api_id = "TU_CHAT_ID_O_GRUPO"
telegram_api_hash = "TU_TOKEN_DE_BOTFATHER"
telegram_username = ""
phone = ""
