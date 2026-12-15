# 📻 Monitor Inteligente de Repetidora DMR (BrandMeister -> Telegram + Panel Web)

Sistema en Python diseñado para correr en **Raspberry Pi** que monitorea en tiempo real el tráfico de repetidoras, hotspots y Talkgroups en la red **BrandMeister**, enviando notificaciones inteligentes a **Telegram**, ofreciendo un **Panel Web en Vivo (Live View) con histórico de QSOs de 48 horas** y, de forma opcional, **control remoto de Talkgroups por TimeSlot (`TS1` / `TS2`)**.

A diferencia de los monitores tradicionales que envían una alerta en cada cambio de PTT, este sistema combina el flujo **WebSocket en tiempo real** con consultas periódicas a la **API v2 de BrandMeister** para mantener una **máquina de estados independiente por ranura (`TS1` y `TS2`)** que distingue entre Talkgroups estáticos, dinámicos, locales (como el TG 9) y externos.

---

## ✨ Características principales

* **Separación independiente de ranuras (`TS1` y `TS2`):** La actividad en un slot no bloquea ni silencia las alertas del otro.
* **Verificación real de enlaces con la API v2 de BrandMeister:**
  * Consulta `/v2/device/{id}/talkgroup` y `/v2/device/{id}` al iniciar y de forma periódica (`bm_api_sync_segundos`) para mostrar en el panel web qué Talkgroups (estáticos o dinámicos) están realmente **enlazados** en cada TimeSlot, incluso sin tráfico de voz o tras reiniciar la Raspberry Pi.
  * Al cumplirse el tiempo teórico de caída de un TG dinámico (`tiempo_perdida_tg + 60s`), verifica contra la API si BrandMeister sigue manteniendo el enlace antes de emitir el aviso de desconexión, evitando falsas alertas. También detecta desconexiones hechas desde el panel/SelfCare de BrandMeister.
* **Control remoto opcional por TimeSlot (`TS1` y `TS2` por separado):**
  * Permite enlazar y desconectar Talkgroups de forma independiente en `TS1`, `TS2` o ambos (`control_slots`) desde el panel web protegido con contraseña de administrador (`web_admin_password`) y `bm_api_key`.
  * Incluye **temporizador automático de desconexión por inactividad** (`control_tiempo_minutos`) que se reinicia cada vez que hay actividad en ese TG/slot para no cortar ruedas activas, protección contra borrado de los TGs declarados en `tg_estaticos`, enfriamiento anti-zapping (`control_cooldown_segundos`) y compatibilidad con desconexión por radio mediante `TG 4000`.
  * Si no se configuran `bm_api_key` o `web_admin_password`, esta función queda deshabilitada sin generar errores y el panel funciona en modo solo lectura.
* **Diferenciación de TGs Estáticos, Dinámicos y Locales:**
  * **TG Local (ej. `TG 9`):** Se monitorea exclusivamente en RF de tu repetidora sin suscribirse al tráfico global de internet ni emitir avisos falsos de conexión/desconexión.
  * **TG Estático:** Reporta el inicio de actividad y el fin de la charla tras un tiempo de silencio, manteniendo el estado **Enlazado** en la web sin emitir falsos avisos de desconexión.
  * **TG Dinámico:** Detecta los 4 estados reales del enlace:
    1. 📡 **Pedido de conexión:** Toque corto de PTT menor a `tiempo_solicitud` (ej. `< 3s`).
    2. ✅ **Confirmación / Inicio de actividad:** Transmisión hablada (`>= 3s`) que confirma el QSO.
    3. ⏸️ **Actividad finalizada:** Silencio prolongado (`tiempo_fin_qso`) donde termina la charla pero el TG sigue enlazado.
    4. 🔌 **Conexión finalizada:** Liberación total del TS confirmada tras cumplirse el tiempo de caída dinámica o desconexión manual (`TG 4000` / SelfCare / Control Web).
* **Panel Web en Vivo + Histórico de 48 hs (`web_monitor.py`):**
  * **Live View:** Muestra qué estación está modulando en vivo (`🔴 TX EN VIVO` con cronómetro), los TGs enlazados en reposo (`ENLAZADO`), cuenta regresiva de auto-desconexión cuando fue enlazado por control web, quiénes participan en la rueda actual (*posiblemente a la escucha*), señal en escala S / dBm y tasa de pérdida (`Loss %`).
  * **Histórico de QSOs:** Guarda únicamente los resúmenes finales de cada rueda (sin saturar con cada cambio individual) y purga automáticamente los registros con más de 48 horas.
* **Detección automática de demoras/fallas en BrandMeister:** Si el feed de BrandMeister supera el retraso configurado (`max_lag_segundos`), descarta los paquetes viejos, avisa por Telegram y muestra una alerta en el panel web; vuelve a notificar automáticamente cuando la red se normaliza.
* **Vigilancia de TG externo:** Avisa si alguien llama a un TG específico desde internet cuando la repetidora no está conectada.
* **Telemetría RF:** Convierte RSSI a escala S (`S1` a `S9+dB`) e incluye porcentaje de pérdida de paquetes (`Loss`).

---

## 🗂️ Estructura del proyecto

| Archivo | Función |
| :--- | :--- |
| `mi_monitor.py` | Servicio principal: conecta al WebSocket de BrandMeister, sincroniza enlaces reales vía API v2, gestiona estados y vencimientos del control web, envía alertas a Telegram y actualiza SQLite. |
| `web_monitor.py` | Servicio web independiente (Flask): sirve el dashboard **Live View** e **Histórico**, expone `/api/live` y `/api/historico`, y gestiona la interfaz autenticada de control remoto por TimeSlot. |
| `db.py` | Capa de acceso a la base de datos compartida **SQLite** (`monitor.db` en modo WAL para lectura/escritura simultánea). |
| `diagnostico_bm.py` | Herramienta de consola para verificar reloj/NTP, configuración, base de datos y medir en vivo la demora (lag) de BrandMeister. |
| `example_config.py` | Plantilla de configuración (debe copiarse como `config.py`). |

---

## 🛠️ Instalación en Raspberry Pi OS

### 1. Instalar dependencias del sistema
Actualiza los repositorios e instala Git junto con todas las librerías necesarias de Python (incluyendo **`python3-flask`** para el monitor web; `sqlite3` ya viene integrado en Python):

```bash
sudo apt update && sudo apt install -y git python3-socketio python3-websocket python3-requests python3-flask
```

### 2. Clonar el repositorio
Descarga el proyecto en tu carpeta personal:

```bash
cd ~
git clone https://github.com/pabloflecha/bm-repeater-monitor.git bm_monitor
cd bm_monitor
```

### 3. Configurar tus datos
Crea tu archivo privado `config.py` a partir de la plantilla de ejemplo y edítalo con tus parámetros:

```bash
cp example_config.py config.py
nano config.py
```

#### Variables principales en `config.py`:
* **Repetidora y Talkgroups:**
  * `repeater`: Lista con el ID numérico de tu repetidora o hotspot (ej. `[748021]`).
  * `tg_estaticos`: Lista de TGs fijos que no deben reportar desconexión ni borrarse desde el control web (ej. `[748021]`).
  * `tg_locales`: Lista de TGs estrictamente locales (por defecto `[9]`). Solo se monitorean en RF de tu repetidora; nunca se suscriben por internet.
  * `talkgroups`: Lista de TGs externos a vigilar por internet (**no incluir el `9` aquí**).
  * `noisy_calls`: Lista de indicativos a ignorar (ej. balizas o pruebas).
* **Tiempos y salud de red:**
  * `min_duration`: Duración mínima en segundos de un PTT para TGs estáticos, locales o externos (por defecto `2`).
  * `tiempo_solicitud`: Segundos límite para clasificar un toque como pedido de conexión (por defecto `3`).
  * `tiempo_fin_qso`: Segundos de silencio para dar por terminada una rueda (por defecto `180`).
  * `tiempo_perdida_tg`: Tiempo base en segundos antes de verificar con la API si BrandMeister soltó un TG dinámico (por defecto `600`).
  * `max_lag_segundos`: Retraso máximo aceptable en segundos para paquetes de BrandMeister (por defecto `60`). Si se supera, se descartan eventos atrasados y se emite alerta de demora en Telegram y en la web.
  * `bm_api_sync_segundos`: Intervalo en segundos para consultar la API v2 de BrandMeister (`/v2/device/{id}/talkgroup`) y confirmar los TGs enlazados en cada TimeSlot del panel web (por defecto `60`; usa `0` para desactivar).
* **Telemetría y Telegram:**
  * `s9_dbm`: Nivel de referencia en dBm para `S9` (por defecto `-73.0`).
  * `telegram`: `True` para activar notificaciones por Telegram, `False` para desactivarlas.
  * `telegram_api_id`: Tu Chat ID personal o el ID negativo del grupo de Telegram.
  * `telegram_api_hash`: Token completo de tu bot generado con `@BotFather`.
* **Panel Web e Histórico:**
  * `web_titulo`: Título mostrado en el encabezado de la web (por defecto `"Monitor DMR BrandMeister"`).
  * `web_host`: IP de escucha del servidor web (`"0.0.0.0"` para acceso en red local o con Tailscale Funnel; `"127.0.0.1"` si usás Caddy/Nginx local).
  * `web_port`: Puerto del panel web (por defecto `8080`).
  * `historico_horas`: Horas de retención de los resúmenes de QSO en SQLite (por defecto `48`).
* **Control remoto de Talkgroups desde la Web (Opcional):**
  *(Si dejas `bm_api_key` o `web_admin_password` vacíos `""`, la función permanece deshabilitada sin generar errores).*
  * `bm_api_key`: API Key (Bearer Token) generada en `brandmeister.network` -> Perfil -> *API Keys* con permisos sobre tu repetidora.
  * `web_admin_password`: Contraseña de administrador para desbloquear los controles en la web.
  * `control_slots`: Lista de TimeSlots habilitados para control independiente (ej. `[1]` para controlar solo TS1, `[2]` para solo TS2, o `[1, 2]` para ambos).
  * `control_tiempo_minutos`: Minutos de inactividad tras los cuales se desconecta automáticamente un TG enlazado desde la web (se reinicia con cada transmisión; por defecto `15`, usa `0` para desactivar).
  * `control_cooldown_segundos`: Tiempo mínimo en segundos entre cambios en un mismo TimeSlot (por defecto `20`).
  * `control_tgs_rapidos`: Lista opcional de TGs favoritos para mostrar botones rápidos en el panel (ej. `[748, 722, 91]`).

Guarda los cambios en `nano` con `Ctrl + O`, `Enter` y sal con `Ctrl + X`.

---

## 🚀 Ejecutar como servicios automáticos (`systemd`)

El sistema corre en **dos servicios independientes** para que puedas reiniciar o actualizar el panel web sin cortar la conexión en tiempo real con BrandMeister.

### 1. Servicio del monitor principal (`mi_monitor.service`)
Crea el archivo de servicio:

```bash
sudo nano /etc/systemd/system/mi_monitor.service
```

Pega la siguiente configuración *(reemplaza `flecha` si tu usuario en la Raspberry Pi es otro)*:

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

### 2. Servicio del panel web (`web_monitor.service`)
Crea el segundo archivo de servicio:

```bash
sudo nano /etc/systemd/system/web_monitor.service
```

Pega la siguiente configuración:

```ini
[Unit]
Description=Panel Web Monitor BrandMeister
After=network-online.target mi_monitor.service
Wants=network-online.target

[Service]
User=flecha
WorkingDirectory=/home/flecha/bm_monitor
ExecStart=/usr/bin/python3 /home/flecha/bm_monitor/web_monitor.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

### 3. Activar e iniciar ambos servicios

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now mi_monitor.service web_monitor.service
```

Una vez iniciado, podés abrir el panel desde cualquier navegador en tu red local entrando a:
`http://<IP_DE_TU_RASPBERRY>:8080`

---

## 🌐 Acceso externo desde Internet (Opcional)

### Opción A: Tailscale Funnel (Portátil entre routers, sin abrir puertos ni dominio propio)
Ideal si llevás la Raspberry Pi a distintos lugares o no querés configurar Port Forwarding en el router:

1. Instala Tailscale en la Raspberry Pi y vincúlala a tu cuenta:
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up
   ```
2. Publica el puerto `8080` de forma persistente (`--bg`) con HTTPS automático:
   ```bash
   sudo tailscale funnel --bg 8080
   ```
3. Consulta tu URL pública fija (`https://...ts.net`) con:
   ```bash
   sudo tailscale funnel status
   ```
   *(El túnel queda guardado y arranca solo al reiniciar la Raspberry Pi).*

### Opción B: DDNS (DuckDNS) + Caddy (En router fijo con puertos 80/443)
1. Configura una tarea en `crontab -e` para actualizar tu subdominio cada 5 minutos:
   ```bash
   */5 * * * * curl -s "https://www.duckdns.org/update?domains=TU_DOMINIO&token=TU_TOKEN&ip=" >/dev/null 2>&1
   ```
2. Fija la IP local de la Raspberry Pi en tu router y redirige los puertos externos **80** y **443** (TCP) hacia ella.
3. Instala `caddy` (`sudo apt install -y caddy`) y edita `/etc/caddy/Caddyfile`:
   ```caddy
   TU_DOMINIO.duckdns.org {
       reverse_proxy 127.0.0.1:8080
   }
   ```
   Luego configura `web_host = "127.0.0.1"` en `config.py` y reinicia ambos servicios (`sudo systemctl reload caddy && sudo systemctl restart web_monitor.service`).

---

## 🔍 Diagnóstico y mantenimiento

### Script de diagnóstico (`diagnostico_bm.py`)
Si notas que no llegan alertas o sospechas que BrandMeister está con demora en la entrega de paquetes, ejecuta el script de diagnóstico (no hace falta detener los servicios):

```bash
cd ~/bm_monitor
python3 diagnostico_bm.py --canary
```

Este comando verifica la sincronización horaria (NTP) de la Raspberry Pi, la base de datos SQLite y mide en tiempo real el atraso (`Lag`) de tu repetidora y del tráfico global (`TG 91`), indicando si algún paquete fue descartado y el motivo exacto.

### Comandos útiles de `systemd` y Git
* **Ver estado de los servicios:**
  ```bash
  sudo systemctl status mi_monitor.service web_monitor.service
  ```
* **Ver registros en tiempo real:**
  ```bash
  sudo journalctl -u mi_monitor.service -f
  sudo journalctl -u web_monitor.service -f
  ```
* **Actualizar el código desde GitHub:**
  ```bash
  cd ~/bm_monitor && git pull && sudo systemctl restart mi_monitor.service web_monitor.service
  ```

---

## 📄 Licencia
Distribuido bajo la licencia **MIT**. Libre para uso y adaptación por la comunidad de radioaficionados. 73!
