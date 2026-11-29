import json
import socketio
import config as cfg

sio = socketio.Client(reconnection=True)


@sio.event
def connect():
    print("Conectado a BrandMeister para prueba de payload...", flush=True)
    for rep in cfg.repeater:
        sio.emit("join", f"con_{rep}")
        print(f"Escuchando repetidora ID {rep}", flush=True)


@sio.on("mqtt")
def on_mqtt(data):
    try:
        llamada = json.loads(data["payload"])
    except Exception:
        return

    rep_id = int(llamada.get("ContextID") or llamada.get("LinkID") or 0)
    if rep_id in cfg.repeater:
        print("\n--- PAYLOAD RECIBIDO ---", flush=True)
        print(json.dumps(llamada, indent=2, ensure_ascii=False), flush=True)
        print("RSSI:", llamada.get("RSSI"), "| BER:", llamada.get("BER"), flush=True)


if __name__ == "__main__":
    sio.connect(
        url="https://api.brandmeister.network",
        socketio_path="/lh/socket.io",
        transports=["websocket"],
    )
    sio.wait()
