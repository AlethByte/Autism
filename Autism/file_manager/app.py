# On-device web UI on port 8080: recordings, USB export, pairing QR code.

import os
import shutil
import sys
from datetime import timedelta
from functools import wraps
from pathlib import Path

from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, send_from_directory, abort
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import storage
import security
from sync import pairing

app = Flask(__name__)
app.secret_key = security.load_secret_key()
app.permanent_session_lifetime = timedelta(hours=config.SESSION_LIFETIME_HOURS)


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("authenticated"):
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


# Display only: filenames and database values stay UTC.
def local_time(iso_str):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    dt = datetime.fromisoformat(iso_str).replace(tzinfo=ZoneInfo("UTC"))
    return dt.astimezone(ZoneInfo(config.DISPLAY_TZ)).strftime("%Y-%m-%d %H:%M:%S")


app.jinja_env.filters["local_time"] = local_time


def human_size(num_bytes):
    if not num_bytes:
        return "0 B"
    for unit in ["B", "KB", "MB", "GB"]:
        if num_bytes < 1024:
            return f"{num_bytes:.0f} {unit}" if unit == "B" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} TB"


app.jinja_env.filters["human_size"] = human_size


# Auth

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        password = request.form.get("password", "")
        if security.check_password(password):
            session.permanent = True
            session["authenticated"] = True
            next_url = request.args.get("next") or url_for("dashboard")
            return redirect(next_url)
        flash("Incorrect password.")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# Dashboard

_dashboard_live_session_key = None


def _live_key():
    # Minted once per process so page loads don't pile up session rows; polling keeps it fresh.
    global _dashboard_live_session_key
    if _dashboard_live_session_key is None:
        _dashboard_live_session_key = storage.create_session(device_label="dashboard")
    return _dashboard_live_session_key


@app.route("/")
@login_required
def dashboard():
    recordings = storage.list_recordings()
    free_mb = storage.free_space_mb()
    live_session_key = _live_key()
    return render_template(
        "dashboard.html", recordings=recordings, free_mb=free_mb,
        live_session_key=live_session_key, live_stream_port=config.LIVE_STREAM_PORT,
        recording_paused=storage.is_recording_paused(),
    )


@app.route("/recording/pause", methods=["POST"])
@login_required
def toggle_recording_pause():
    now_paused = not storage.is_recording_paused()
    storage.set_recording_paused(now_paused)
    flash("Recording paused. Nothing is being saved." if now_paused else "Recording resumed.")
    return redirect(url_for("dashboard"))


@app.route("/download/<int:recording_id>")
@login_required
def download(recording_id):
    rec = storage.get_recording(recording_id)
    if not rec:
        abort(404)
    directory = Path(rec["filepath"]).parent
    return send_from_directory(directory, rec["filename"], as_attachment=True)


@app.route("/video/<int:recording_id>")
@login_required
def video(recording_id):
    rec = storage.get_recording(recording_id)
    if not rec:
        abort(404)
    directory = Path(rec["filepath"]).parent
    # Range requests are handled by send_from_directory, so seeking works.
    return send_from_directory(directory, rec["filename"], mimetype="video/mp4")


@app.route("/delete/<int:recording_id>", methods=["POST"])
@login_required
def delete(recording_id):
    if storage.delete_recording(recording_id):
        flash("Recording deleted.")
    else:
        flash("Recording not found.")
    return redirect(url_for("dashboard"))


@app.route("/delete-batch", methods=["POST"])
@login_required
def delete_batch():
    selected_ids = request.form.getlist("recording_ids")
    if not selected_ids:
        flash("No recordings selected.")
        return redirect(url_for("dashboard"))
    deleted, failed = 0, 0
    for rid in selected_ids:
        if storage.delete_recording(int(rid)):
            deleted += 1
        else:
            failed += 1
    flash(f"Deleted {deleted} recording(s)." + (f" {failed} failed." if failed else ""))
    return redirect(url_for("dashboard"))


@app.route("/flag/<int:recording_id>", methods=["POST"])
@login_required
def toggle_flag(recording_id):
    rec = storage.get_recording(recording_id)
    if not rec:
        abort(404)
    storage.set_flagged(recording_id, not rec["flagged"])
    return redirect(url_for("dashboard"))


# USB export

def find_usb_mounts():
    mounts = []
    for base in config.USB_MOUNT_SEARCH_PATHS:
        base_path = Path(base)
        if not base_path.exists():
            continue
        for child in base_path.iterdir():
            if child.is_dir() and os.path.ismount(child):
                mounts.append(child)
                continue
            if child.is_dir():
                for grandchild in child.iterdir():
                    if grandchild.is_dir() and os.path.ismount(grandchild):
                        mounts.append(grandchild)
    return mounts


@app.route("/export", methods=["GET", "POST"])
@login_required
def export():
    mounts = find_usb_mounts()

    if request.method == "POST":
        target = request.form.get("target")
        selected_ids = request.form.getlist("recording_ids")
        if not target or target not in [str(m) for m in mounts]:
            flash("Pick a valid USB drive first.")
            return redirect(url_for("export"))
        if not selected_ids:
            flash("Select at least one recording to export.")
            return redirect(url_for("export"))

        copied, failed = 0, 0
        for rid in selected_ids:
            rec = storage.get_recording(int(rid))
            if not rec:
                failed += 1
                continue
            try:
                shutil.copy2(rec["filepath"], Path(target) / rec["filename"])
                copied += 1
            except OSError:
                failed += 1

        flash(f"Copied {copied} file(s) to {target}." + (f" {failed} failed." if failed else ""))
        return redirect(url_for("export"))

    recordings = storage.list_recordings()
    return render_template("export.html", recordings=recordings, mounts=mounts)


# Pairing

@app.route("/companion")
def companion():
    # No login on purpose: a phone scanning the QR code isn't logged in. The one-time token is the auth.
    return send_from_directory(app.static_folder, "companion_app.html")


@app.route("/pair")
@login_required
def pair():
    payload = pairing.new_payload()
    pairing_url = pairing.make_url(payload)
    qr_data_uri = _qr_data_uri(pairing_url)
    return render_template(
        "pair.html", payload=payload, qr_data_uri=qr_data_uri, pairing_url=pairing_url
    )


@app.route("/pair/refresh")
@login_required
def pair_refresh():
    from flask import jsonify
    payload = pairing.new_payload()
    pairing_url = pairing.make_url(payload)
    return jsonify({
        "pairing_url": pairing_url,
        "token": payload["token"],
        "device_ip": payload["device_ip"],
        "sync_port": payload["sync_port"],
        "ttl_sec": payload["ttl_sec"],
        "qr_data_uri": _qr_data_uri(pairing_url),
    })


def _qr_data_uri(data: str) -> str:
    import base64
    png_bytes = pairing.qr_png(data)
    return "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")


# Settings

@app.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    if request.method == "POST":
        current = request.form.get("current_password", "")
        new = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        if not security.check_password(current):
            flash("Current password is incorrect.")
        elif len(new) < 8:
            flash("New password must be at least 8 characters.")
        elif new != confirm:
            flash("New password and confirmation don't match.")
        else:
            security.set_password(new)
            flash("Password updated.")
        return redirect(url_for("settings"))

    return render_template("settings.html")


def main():
    storage.init_db()
    security.init_password()
    app.run(host=config.FILE_MANAGER_HOST, port=config.FILE_MANAGER_PORT)


if __name__ == "__main__":
    main()
