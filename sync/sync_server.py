"""
Sync server for the companion app.

Runs on its own port (config.SYNC_PORT) over TLS, separate from the
on-device file manager UI. Endpoints:

    POST /pair              exchange a one-time pairing token for a session key
    GET  /results            lightweight recording metadata (always sent)
    GET  /footage/<id>       full video file (gated by network-quality policy)
    GET  /health              no-auth liveness check

Run directly:
    python3 sync/sync_server.py
"""

import sys
import time
from functools import wraps
from pathlib import Path

from flask import Flask, jsonify, request, send_file, abort

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import storage
from sync.tls_utils import ensure_self_signed_cert
from sync.network_quality import monitor as network_monitor

app = Flask(__name__)


@app.after_request
def add_cors_headers(response):
    # Lets a browser-based companion page (a different origin from the
    # sync server itself) call these endpoints. Fine for a device on a
    # trusted home network; tighten to a specific origin if you ever
    # expose this beyond your own LAN.
    response.headers["Access-Control-Allow-Origin"] = "*"
    response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization, X-Network-Type"
    response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return response


def auth_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            abort(401, description="Missing bearer token")
        session_key = auth_header.removeprefix("Bearer ").strip()
        if not storage.validate_session(session_key):
            abort(401, description="Invalid or expired session")
        return view(*args, **kwargs)
    return wrapped


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


@app.route("/pair", methods=["POST"])
def pair():
    data = request.get_json(silent=True) or {}
    token = data.get("token", "")
    if not token or not storage.consume_pairing_token(token):
        abort(400, description="Invalid, expired, or already-used pairing token")

    device_label = data.get("device_label", "companion-app")
    session_key = storage.create_session(device_label=device_label)
    return jsonify({"session_key": session_key})


@app.route("/results")
@auth_required
def results():
    """Lightweight metadata only - no video bytes. This is what always
    gets sent regardless of connection quality."""
    recordings = storage.list_recordings()
    lightweight = []
    for r in recordings:
        detection = storage.get_detection(r["id"])
        lightweight.append({
            "id": r["id"],
            "filename": r["filename"],
            "start_time": r["start_time"],
            "end_time": r["end_time"],
            "duration_sec": r["duration_sec"],
            "size_bytes": r["size_bytes"],
            "synced": bool(r["synced"]),
            "flagged": bool(r["flagged"]),
            "detected": bool(detection["detected"]) if detection else None,
            "peak_freq_hz": detection["peak_freq_hz"] if detection else None,
        })
    return jsonify({"recordings": lightweight})


@app.route("/footage/<int:recording_id>")
@auth_required
def footage(recording_id):
    rec = storage.get_recording(recording_id)
    if not rec:
        abort(404, description="No such recording")

    network_type = request.headers.get("X-Network-Type")  # "wifi" | "cellular" | None
    force = request.args.get("force") == "true"
    if not network_monitor.allow_full_footage(network_type, force=force):
        return jsonify({
            "error": "footage_withheld",
            "reason": "Connection doesn't look strong enough for full video. "
                      "Retry on wifi, or pass ?force=true to override.",
        }), 409

    filepath = Path(rec["filepath"])
    if not filepath.exists():
        abort(404, description="Recording file missing on disk")

    start = time.monotonic()
    response = send_file(filepath, mimetype="video/mp4", as_attachment=True)
    elapsed = time.monotonic() - start
    network_monitor.record_transfer(rec["size_bytes"] or 0, elapsed)
    storage.mark_synced(recording_id)
    return response


def main():
    storage.init_db()
    ensure_self_signed_cert(config.SYNC_CERT_PATH, config.SYNC_KEY_PATH)
    app.run(
        host=config.SYNC_HOST,
        port=config.SYNC_PORT,
        ssl_context=(str(config.SYNC_CERT_PATH), str(config.SYNC_KEY_PATH)),
    )


if __name__ == "__main__":
    main()
