# The QR code encodes a link to the companion page; the one-time token is the authentication, not the QR.

import io
import socket
from urllib.parse import urlencode

import qrcode

import config
import storage


# Asks the OS which interface reaches the internet without sending any traffic.
def get_local_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def new_payload() -> dict:
    token, expires = storage.create_pairing_token(config.PAIRING_TOKEN_TTL_SEC)
    return {
        "device_ip": get_local_ip(),
        "sync_port": config.SYNC_PORT,
        "file_manager_port": config.FILE_MANAGER_PORT,
        "token": token,
        "expires_at": expires.isoformat(),
        "ttl_sec": config.PAIRING_TOKEN_TTL_SEC,
    }


def make_url(payload: dict) -> str:
    query = urlencode({
        "ip": payload["device_ip"],
        "port": payload["sync_port"],
        "token": payload["token"],
    })
    return f"http://{payload['device_ip']}:{payload['file_manager_port']}/companion?{query}"


def qr_png(data: str) -> bytes:
    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
