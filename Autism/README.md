# Behavior Monitor: device software

Software for the Raspberry Pi unit. It records video in short segments,
looks for repetitive motion, and serves the results to a caregiver through
an on-device web UI and a phone companion app. The processes share one
SQLite database (`data/app.db`) and never call each other directly.

| Module | What it does | Port |
|---|---|---|
| `capture/capture.py` | Records chunked video segments and logs each to the DB. Also runs the live-view frame server and the optional person-detection overlay | 8090 (live view) |
| `analysis/worker.py` | Polls for finished recordings and runs the motion-energy detector on each. Flags a recording when repetitive motion is found | none |
| `file_manager/app.py` | Password-protected web UI: play, flag, delete (one or many), pause or resume recording, export to USB, show the pairing QR code | 8080 |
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
update_pi.sh        run on the Mac: sends the code to the Pi over SSH
apply_update.sh     runs on the Pi: checks, migrates, restarts, health-checks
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

## Updating over SSH

From the Mac, inside the project folder:

```bash
./update_pi.sh                    # raspberrypi.local
./update_pi.sh 10.121.181.83      # by IP, which can change after a reboot
./update_pi.sh --dry-run          # list what would change, send nothing
./update_pi.sh --rollback         # restore the code from before the last update
```

The Pi needs `rsync` (`sudo apt install -y rsync`). One SSH connection is
reused for every step, so a password is typed once at most. To skip it
entirely, run `ssh-copy-id raspberrypi@raspberrypi.local` once.

What an update does:

1. Saves the current code on the Pi to `~/Autism-backups/` (the last 5 are kept).
2. Sends the changed files. `venv/`, `data/`, `recordings/` and `models/` are never sent or deleted, so the password, certificate, database and footage stay as they are.
3. Runs `apply_update.sh` on the Pi: checks every `.py` file compiles, updates the database schema, refreshes any installed service files, restarts the services and checks that the sync server and file manager answer.

If a service fails to come up, the script says so and prints the rollback command. `--rollback` restores the code only. New files added by the bad update stay in the folder, which is harmless.

Change `PI_USER`, `PI_HOST` or `PI_DIR` through environment variables if the Pi is set up differently.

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

The dashboard can draw boxes around people on the live view. On the Pi, run
`./get_models.sh` once. It installs OpenCV if it is missing, downloads the
MobileNet-SSD files into `models/` and restarts `capture`. If a download
fails it says which file to place in `models/` by hand. Without the files
the rest of the system runs normally.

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
