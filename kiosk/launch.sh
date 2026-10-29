#!/usr/bin/env bash
# Acts as the xinitrc: runs inside the X session start_kiosk.sh opens.
set -euo pipefail

FILE_MANAGER_URL="http://localhost:8080"

xset -dpms
xset s off
matchbox-window-manager -use_cursor no &

# file_manager.service can still be starting up when this fires at
# boot, so wait for it rather than showing a dead browser tab.
for _ in $(seq 1 30); do
    curl -sf "$FILE_MANAGER_URL" >/dev/null 2>&1 && break
    sleep 1
done

CHROMIUM_BIN="$(command -v chromium-browser || command -v chromium)"

exec "$CHROMIUM_BIN" \
    --kiosk \
    --noerrdialogs \
    --disable-infobars \
    --no-first-run \
    --disable-translate \
    --check-for-update-interval=31536000 \
    --window-position=0,0 \
    "$FILE_MANAGER_URL"
