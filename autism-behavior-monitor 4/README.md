# Behavior Monitor: device software

Software for the Raspberry Pi unit. It records video in short segments,
looks for repetitive motion, and serves the results to a caregiver through
an on-device web UI and a phone companion app. The processes share one
SQLite database (`data/app.db`) and never call each other directly.

| Module | What it does | Port |
|---|---|---|
| `capture/capture.py` | Records chunked video segments and logs each to the DB. Also runs the live-view frame server and the optional person-detection overlay | 8090 (live view) |
| `analysis/worker.py` | Polls for finished recordings and runs the motion-energy detector on each. Flags a recording when repetitive motion is found | none |
| `file_manager/app.py` | Password-protected web UI: browse, flag, delete, export to USB, show the pairing QR code | 8080 |
| `sync/sync_server.py` | TLS server the companion app talks to: pairing, lightweight results, gated footage | 8443 |
| `kiosk/` | Optional: starts X and Chromium so the Pi's own screen shows the file manager | none |

## Layout

```
config.py           every tunable value (ports, segment length, thresholds)
storage.py          SQLite access for all modules
security.py         password hashing for the file manager
capture/            camera backends, recording loop, live view, person detection
analysis/           motion-energy detector and its polling worker
file_manager/       Flask app, templates, static files, companion_app.html
sync/               pairing, TLS certificate, network-quality policy, sync API
kiosk/              display launch scripts
systemd/            one service file per module
data/               database, secrets and certificate (git-ignored)
setup_pi.sh         one-shot install script
```

## Quick start

```bash
./setup_pi.sh                     # packages, venv, database
./setup_pi.sh --enable-services   # same, plus autostart on every boot
./setup_pi.sh --enable-kiosk      # also set up the on-screen kiosk display
```

The script checks each step before acting, so it is safe to re-run after
re-flashing an SD card or setting up a second unit. The services it
installs are `capture`, `file_manager`, `sync_server` and `analysis`
(plus `kiosk` with `--enable-kiosk`).

## Manual setup (Debian 12 or Raspberry Pi OS)

`capture.py` picks the first camera that works:

1. `picamera2`, for the Pi camera module
2. A USB webcam through ffmpeg's v4l2 input, if `/dev/video0` exists
3. An ffmpeg test pattern, if there is no camera at all

All three write the same chunked `.mp4` files and database rows, so the
other modules behave the same whichever one is in use.

```bash
sudo apt update
sudo apt install -y python3-pip python3-venv ffmpeg \
    python3-flask python3-werkzeug python3-qrcode python3-cryptography python3-numpy
python3 -m venv venv --system-site-packages
source venv/bin/activate
```

`--system-site-packages` lets the venv use the apt-installed packages
instead of building its own wheels.

Run each piece in its own terminal:

```bash
python3 capture/capture.py        # Ctrl+C stops cleanly
python3 analysis/worker.py
python3 file_manager/app.py       # http://localhost:8080, password printed on first run
python3 sync/sync_server.py       # https://localhost:8443/health
```

To force a camera backend: `CAMERA_BACKEND=synthetic python3 capture/capture.py`.

## Testing the sync API without the app

```bash
TOKEN=$(python3 -c "import storage; print(storage.create_pairing_token()[0])")
SESSION_KEY=$(curl -sk -X POST https://localhost:8443/pair \
  -H "Content-Type: application/json" \
  -d "{\"token\": \"$TOKEN\"}" \
  | python3 -c "import sys, json; print(json.load(sys.stdin)['session_key'])")

# Lightweight results, always sent
curl -sk https://localhost:8443/results -H "Authorization: Bearer $SESSION_KEY"

# Full footage
curl -sk https://localhost:8443/footage/1 -H "Authorization: Bearer $SESSION_KEY" -o test.mp4

# Weak connection: footage comes back withheld (409)
curl -sk https://localhost:8443/footage/1 \
  -H "Authorization: Bearer $SESSION_KEY" -H "X-Network-Type: cellular"
```

`-k` skips certificate checks because the certificate is self-signed
(see the trust-model note in `sync/tls_utils.py`).

## Person-detection overlay (optional)

The dashboard can draw boxes around people on the live view. It needs
OpenCV and the MobileNet-SSD files, which are not in this repo. Put
`MobileNetSSD_deploy.prototxt` and `MobileNetSSD_deploy.caffemodel` in
`models/`. Without them the rest of the system runs normally.

## Moving to the Pi 3B

- Flash Raspberry Pi OS Lite (64-bit). There is no desktop, which keeps RAM free on 1 GB.
- Copy this folder over and run `./setup_pi.sh --enable-services`.
- `capture.py` switches to the Pi camera on its own once `picamera2` and the camera module are present.

## Not built yet

- **Pose estimation.** Motion analysis uses frame differencing plus an FFT in the 0.5 to 5 Hz band. The thresholds are starting points and have not been tuned on real footage.
- **Network-quality detection.** `sync/network_quality.py` relies on the `X-Network-Type` header the app sends, plus recent throughput. Reading real signal strength has to happen on the phone.
- **Encryption at rest.** The sync channel and passwords are covered here. Disk encryption (LUKS or similar) is an OS-level step on the Pi.
- **Consent flow and onboarding UI.**

## Settings you will probably change

All in `config.py`: segment length (2 min), resolution (1280x720), retention
(30 days for unflagged recordings), session lifetimes, ports, display time zone.
