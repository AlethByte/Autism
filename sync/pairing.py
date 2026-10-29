"""
QR pairing.

The QR code (shown on file_manager's /pair page) encodes a URL that opens
the companion page - served by this same device over plain HTTP on the
file manager's port - with the connection details as query params. The
page auto-pairs on load using those params, so scanning is a one-step
connect. The URL/QR is just a shortcut for typing an IP and token by
hand - the actual authentication is the one-time token exchange with the
sync server, not the QR code or URL themselves.
"""

import io
import socket
from urllib.parse import urlencode

import qrcode

import config
import storage


def get_local_ip() -> str:
    """Best-effort LAN IP for this device. Doesn't actually send traffic -
    just asks the OS which interface would be used to reach the internet."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def create_pairing_payload() -> dict:
    token, expires = storage.create_pairing_token(config.PAIRING_TOKEN_TTL_SEC)
    return {
        "device_ip": get_local_ip(),
        "sync_port": config.SYNC_PORT,
        "file_manager_port": config.FILE_MANAGER_PORT,
        "token": token,
        "expires_at": expires.isoformat(),
        "ttl_sec": config.PAIRING_TOKEN_TTL_SEC,
    }


def build_pairing_url(payload: dict) -> str:
    """The URL the QR code actually encodes: the companion page, served by
    this device's own file manager, with connection details as query
    params so it can auto-pair the moment it loads."""
    query = urlencode({
        "ip": payload["device_ip"],
        "port": payload["sync_port"],
        "token": payload["token"],
    })
    return f"http://{payload['device_ip']}:{payload['file_manager_port']}/companion?{query}"


def generate_qr_png_bytes(data: str) -> bytes:
    img = qrcode.make(data)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()
