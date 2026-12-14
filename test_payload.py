import json
import socketio
import config as cfg

sio = socketio.Client(reconnection=True)


def normalizar_repetidoras(valor):
    if isinstance(valor, (list, tuple, set)):
        return {int(x) for x in valor}
    if valor is not None:
        return {int(valor)}
    return set()


REPEATER_IDS = normalizar_repetidoras(getattr(cfg, "repeater", []))


@sio.event
def connect():
    print("Conectado a BrandMeister para prueba de payload...", flush=True)
    for rep in REPEATER_IDS:
        sio.emit("join", f"con_{rep}")
        print(f"Escuchando repetidora ID {rep}", flush=True)


@sio.event
def disconnect():
    print("Desconectado de BrandMeister.", flush=True)


@sio.on("mqtt")
def on_mqtt(data):
    try:
        raw_payload = data.get("payload") if isinstance(data, dict) else data
        llamada = json.loads(raw_payload) if isinstance(raw_payload, str) else raw_payload
    except Exception as e:
        print(f"[AVISO] No se pudo parsear payload: {e} | data={data!r}", flush=True)
        return

    if not isinstance(llamada, dict):
        return

    rep_id = int(llamada.get("ContextID") or llamada.get("LinkID") or 0)
    if rep_id in REPEATER_IDS:
        print("\n--- PAYLOAD RECIBIDO ---", flush=True)
        print(json.dumps(llamada, indent=2, ensure_ascii=False), flush=True)
        print("RSSI:", llamada.get("RSSI"), "| BER:", llamada.get("BER"), flush=True)


@sio.on("*")
def catch_all(event, data):
    print(f"[EVENTO] {event}: {str(data)[:250]}", flush=True)


if __name__ == "__main__":
    sio.connect(
        url="https://api.brandmeister.network",
        socketio_path="/lh/socket.io",
        transports=["polling", "websocket"],
    )
    sio.wait()
