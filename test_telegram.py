import importlib
import sys
from pathlib import Path
import requests


def cargar_config(ruta_config: str = "config.py"):
    path = Path(ruta_config).resolve()
    if not path.exists():
        raise FileNotFoundError(f"No se encontró el archivo de configuración: {path}")

    directorio = str(path.parent)
    if directorio not in sys.path:
        sys.path.insert(0, directorio)

    modulo_nombre = path.stem
    if modulo_nombre in sys.modules:
        return importlib.reload(sys.modules[modulo_nombre])
    return importlib.import_module(modulo_nombre)


def obtener_credenciales(cfg):
    token = getattr(cfg, "telegram_api_hash", None)
    chat_id = getattr(cfg, "telegram_api_id", None)
    habilitado = getattr(cfg, "telegram", True)
    return token, chat_id, habilitado


def enviar_prueba_desde_config(
    texto: str = "🧪 Prueba desde FlechaBerry usando config.py",
    ruta_config: str = "config.py",
    forzar: bool = True,
) -> bool:
    try:
        cfg = cargar_config(ruta_config)
    except Exception as e:
        print(f"❌ Error cargando {ruta_config}: {e}")
        return False

    token, chat_id, habilitado = obtener_credenciales(cfg)
    if not habilitado and not forzar:
        print("ℹ️ La variable 'telegram' está en False en config.py (se omitió el envío).")
        return False

    if not token or chat_id is None:
        print("❌ No encontré 'telegram_api_hash' y/o 'telegram_api_id' en config.py.")
        return False

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": texto,
    }

    try:
        resp = requests.post(url, json=payload, timeout=10)
        print(f"HTTP Status: {resp.status_code}")
        print(f"Respuesta Telegram: {resp.text}")
        resp.raise_for_status()
        data = resp.json()
        if data.get("ok"):
            print("✅ Mensaje de prueba enviado usando config.py.")
            return True
        print("⚠️ Telegram respondió ok=false.")
        return False
    except requests.exceptions.Timeout:
        print("❌ Timeout al conectar con la API de Telegram.")
        return False
    except requests.exceptions.RequestException as e:
        print(f"❌ Error de red/HTTP al enviar a Telegram: {e}")
        return False


if __name__ == "__main__":
    ruta = "config.py"
    args = sys.argv[1:]

    if args and args[0].endswith(".py"):
        ruta = args[0]
        args = args[1:]

    mensaje = " ".join(args) if args else "🧪 Prueba desde FlechaBerry usando config.py"
    ok = enviar_prueba_desde_config(mensaje, ruta, forzar=True)
    sys.exit(0 if ok else 1)
