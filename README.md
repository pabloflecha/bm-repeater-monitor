# bm-repeater-monitor
# 📻 Monitor Inteligente de Repetidora DMR (BrandMeister -> Telegram)

Script en Python diseñado para correr en Raspberry Pi que monitorea en tiempo real el tráfico de repetidoras, hotspots y Talkgroups en la red **BrandMeister**, enviando notificaciones inteligentes a **Telegram** (chat privado o grupo).

A diferencia de los monitores tradicionales que envían una alerta en cada cambio de PTT, este sistema utiliza una **máquina de estados independiente por ranura (`TS1` y `TS2`)** que distingue entre Talkgroups estáticos y dinámicos.

---

## ✨ Características principales

* **Separación independiente de ranuras (`TS1` y `TS2`):** La actividad en un slot no bloquea ni silencia las alertas del otro.
* **Diferenciación de TGs Estáticos vs. Dinámicos:**
  * **TG Estático:** Reporta el inicio de actividad y el fin de la charla tras un tiempo de silencio, sin emitir falsos avisos de desconexión.
  * **TG Dinámico:** Detecta los 4 estados reales del enlace:
    1. 📡 **Pedido de conexión:** Toque corto de PTT menor a `tiempo_solicitud` (ej. `< 3s`).
    2. ✅ **Confirmación / Inicio de actividad:** Transmisión hablada (`>= 3s`) que confirma el QSO.
    3. ⏸️ **Actividad finalizada:** Silencio prolongado (`tiempo_fin_qso`) donde termina la charla pero el TG sigue enlazado.
    4. 🔌 **Conexión finalizada:** Liberación total del TS tras cumplirse el tiempo de caída dinámica de BrandMeister (`tiempo_perdida_tg + 60s`).
* **Vigilancia de TG externo:** Avisa si alguien llama a un TG específico desde afuera cuando la repetidora no está conectada.
* **Filtros anti-duplicados:** Evita mensajes repetidos o ecos del historial ante microcortes de red.

---

## 🛠️ Instalación en Raspberry Pi OS

### 1. Instalar dependencias del sistema
Actualiza los repositorios e instala Git junto con las librerías necesarias de Python:

```bash
sudo apt update && sudo apt install -y git python3-socketio python3-websocket python3-requests
```

### 2. Clonar el repositorio
Descarga el proyecto en tu carpeta personal (reemplaza `TU_USUARIO` y `TU_REPOSITORIO` por los tuyos):

```bash
cd ~
git clone https://github.com bm_monitor
cd bm_monitor
```

### 3. Configurar tus datos
Crea tu archivo privado `config.py` a partir de la plantilla de ejemplo y edítalo con tus parámetros:

```bash
cp config_ejemplo.py config.py
nano config.py
```

#### Variables principales en `config.py`:
* `repeater`: Lista con el ID numérico de tu repetidora o hotspot (ej. `[748101]`).
* `tg_estaticos`: Lista de TGs fijos que no deben reportar desconexión (ej. `[748021]`).
* `talkgroups`: Lista de TGs externos a vigilar si la repetidora está desconectada.
* `tiempo_solicitud`: Segundos límite para clasificar un toque como pedido de conexión (por defecto `3`).
* `tiempo_fin_qso`: Segundos de silencio para dar por terminada una rueda (por defecto `300`).
* `tiempo_perdida_tg`: Tiempo en segundos que tarda BrandMeister en soltar un TG dinámico (por defecto `600`).
* `telegram_api_id`: Tu Chat ID personal o el ID negativo del grupo de Telegram.
* `telegram_api_hash`: Token completo de tu bot generado con `@BotFather`.

Guarda los cambios en `nano` con `Ctrl + O`, `Enter` y sal con `Ctrl + X`.

---

## 🚀 Ejecutar como servicio automático (`systemd`)

Para que el monitor se inicie solo al encender la Raspberry Pi y se reinicie automáticamente ante cualquier corte:

### 1. Crear el archivo de servicio
```bash
sudo nano /etc/systemd/system/mi_monitor.service
```

### 2. Pegar la configuración del servicio
*(Ajusta `User` y las rutas si tu usuario no es `flecha`)*:

```ini
[Unit]
Description=Monitor BrandMeister Propio en Telegram
After=network-online.target
Wants=network-online.target

[Service]
User=flecha
WorkingDirectory=/home/flecha/bm_monitor
ExecStart=/usr/bin/python3 /home/flecha/bm_monitor/mi_monitor.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Guarda y sal (`Ctrl + O`, `Enter`, `Ctrl + X`).

### 3. Activar e iniciar el servicio
```bash
sudo systemctl daemon-reload
sudo systemctl enable mi_monitor.service
sudo systemctl start mi_monitor.service
```

### Comandos útiles de mantenimiento
* **Ver estado del servicio:** `sudo systemctl status mi_monitor.service`
* **Ver registros en tiempo real:** `sudo journalctl -u mi_monitor.service -f`
* **Actualizar el código desde GitHub:**
  ```bash
  cd ~/bm_monitor && git pull && sudo systemctl restart mi_monitor.service
  ```

---

## 📄 Licencia
Distribuido bajo la licencia **MIT**. Libre para uso y adaptación por la comunidad de radioaficionados. 73!
