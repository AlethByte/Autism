#!/usr/bin/env bash
# One-shot provisioning for the Behavior Monitor project.
# Safe to re-run any time - every step checks before acting.
#
#   chmod +x setup_pi.sh
#   ./setup_pi.sh                     # installs deps + venv, DB ready
#   ./setup_pi.sh --enable-services   # also autostart capture/file_manager/sync on boot
#   ./setup_pi.sh --enable-kiosk      # also install X11/chromium + autostart the kiosk display
#   ./setup_pi.sh --enable-services --enable-kiosk   # both together

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
CURRENT_USER="$(whoami)"

ENABLE_SERVICES=0
ENABLE_KIOSK=0
for arg in "$@"; do
    case "$arg" in
        --enable-services) ENABLE_SERVICES=1 ;;
        --enable-kiosk) ENABLE_KIOSK=1 ;;
    esac
done

echo "== Installing system packages =="
sudo apt update
sudo apt install -y \
    python3-pip python3-venv ffmpeg \
    python3-flask python3-werkzeug python3-qrcode python3-cryptography python3-numpy

# Best-effort: only exists on Raspberry Pi OS, and only matters once the
# camera module is actually attached. Won't break the script elsewhere.
sudo apt install -y python3-picamera2 --no-install-recommends || \
    echo "(picamera2 not available here - fine if there's no camera attached yet)"

echo "== Setting up virtualenv =="
if [ ! -d venv ]; then
    python3 -m venv venv --system-site-packages
fi
source venv/bin/activate

echo "== Initializing database =="
python3 -c "import storage; storage.init_db(); import config; print('DB ready at', config.DB_PATH)"

if [[ "$ENABLE_SERVICES" == 1 ]]; then
    echo "== Installing systemd services (autostart on boot) =="
    for svc in capture file_manager sync_server analysis; do
        sed "s#/home/pi/autism-behavior-monitor#${PROJECT_DIR}#g; s/User=pi/User=${CURRENT_USER}/" \
            "systemd/${svc}.service" | sudo tee "/etc/systemd/system/${svc}.service" > /dev/null
    done
    sudo systemctl daemon-reload
    sudo systemctl enable --now capture file_manager sync_server analysis
    echo "== Services enabled - check with: =="
    echo "   sudo systemctl status capture file_manager sync_server analysis"
else
    echo "== Skipping autostart (rerun with --enable-services once you're ready for it) =="
fi

if [[ "$ENABLE_KIOSK" == 1 ]]; then
    echo "== Installing kiosk display packages =="
    sudo apt install -y xserver-xorg xinit x11-xserver-utils matchbox-window-manager
    sudo apt install -y chromium-browser || sudo apt install -y chromium
    chmod +x kiosk/start_kiosk.sh kiosk/launch.sh

    echo "== Configuring display overlay (SHCHV 2.4in / MPI2401, ILI9341+XPT2046) =="
    CONFIG_TXT="/boot/firmware/config.txt"
    [ -f "$CONFIG_TXT" ] || CONFIG_TXT="/boot/config.txt"

    sudo sed -i 's/^dtoverlay=vc4-kms-v3d/#dtoverlay=vc4-kms-v3d/' "$CONFIG_TXT"

    grep -q '^dtparam=spi=on' "$CONFIG_TXT" || \
        echo "dtparam=spi=on" | sudo tee -a "$CONFIG_TXT" > /dev/null

    grep -q '^dtoverlay=piscreen' "$CONFIG_TXT" || \
        echo "dtoverlay=piscreen,drm,speed=20000000,rotate=90" | sudo tee -a "$CONFIG_TXT" > /dev/null

    echo "== Installing kiosk systemd service =="
    sed "s#/home/pi/autism-behavior-monitor#${PROJECT_DIR}#g; s/User=pi/User=${CURRENT_USER}/" \
        "systemd/kiosk.service" | sudo tee "/etc/systemd/system/kiosk.service" > /dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable --now kiosk
    echo "== Kiosk enabled - check with: =="
    echo "   sudo systemctl status kiosk"
    echo "== Display overlay needs a reboot to take effect: sudo reboot =="
else
    echo "== Skipping kiosk display (rerun with --enable-kiosk once the screen's driver is installed)"
fi

echo ""
echo "Setup complete."
echo "File manager:  http://$(hostname -I | awk '{print $1}'):8080"
echo "Sync server:   https://$(hostname -I | awk '{print $1}'):8443/health"
