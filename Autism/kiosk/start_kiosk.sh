#!/usr/bin/env bash
# Entry point for the kiosk systemd service. Figures out which
# framebuffer the display driver actually landed on and starts X
# pointed at it - SPI TFT drivers (LCD-show and clones) attach as
# fb1, leaving fb0 as whatever the console was using before, but
# that numbering isn't guaranteed across every driver build, so this
# checks rather than assumes.
set -euo pipefail

FB_DEVICE="/dev/fb1"
[ -e "$FB_DEVICE" ] || FB_DEVICE="/dev/fb0"
echo "[kiosk] X will target framebuffer: ${FB_DEVICE}"

export FRAMEBUFFER="$FB_DEVICE"

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec startx "${PROJECT_DIR}/kiosk/launch.sh" -- :0 vt1
