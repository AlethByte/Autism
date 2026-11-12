#!/usr/bin/env bash
# Runs on the Pi after new code has landed. update_pi.sh calls it over SSH,
# and it works on its own too (./apply_update.sh).

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$PROJECT_DIR"
CURRENT_USER="$(whoami)"
UNIT_DIR="/etc/systemd/system"
SERVICES=(capture file_manager sync_server analysis kiosk)

echo "== Checking the new code compiles =="
# Cheaper to stop here than to restart into a crash loop.
find . -name venv -prune -o -name '*.py' -print0 | xargs -0 /usr/bin/python3 -c "
import sys
for path in sys.argv[1:]:
    compile(open(path, encoding='utf-8').read(), path, 'exec')
"

echo "== Updating the database schema =="
/usr/bin/python3 -c "import storage; storage.init_db()"

echo "== Refreshing service files =="
units_changed=0
for svc in "${SERVICES[@]}"; do
    # Only touch services this Pi already has; kiosk stays off unless it was installed.
    [ -f "${UNIT_DIR}/${svc}.service" ] || continue
    rendered="$(mktemp)"
    sed "s#/home/pi/autism-behavior-monitor#${PROJECT_DIR}#g; s/User=pi/User=${CURRENT_USER}/" \
        "systemd/${svc}.service" > "$rendered"
    if ! cmp -s "$rendered" "${UNIT_DIR}/${svc}.service"; then
        sudo cp "$rendered" "${UNIT_DIR}/${svc}.service"
        echo "   ${svc}: updated"
        units_changed=1
    fi
    rm -f "$rendered"
done
[ "$units_changed" = 1 ] && sudo systemctl daemon-reload
chmod +x kiosk/*.sh apply_update.sh update_pi.sh setup_pi.sh run_all.sh get_models.sh 2>/dev/null || true

echo "== Restarting services =="
installed=()
for svc in "${SERVICES[@]}"; do
    [ -f "${UNIT_DIR}/${svc}.service" ] && installed+=("$svc")
done
if [ "${#installed[@]}" -eq 0 ]; then
    echo "   No services installed. Run ./setup_pi.sh --enable-services first."
    exit 1
fi
sudo systemctl restart "${installed[@]}"
sleep 4

failed=0
for svc in "${installed[@]}"; do
    state="$(systemctl is-active "$svc" || true)"
    printf '   %-13s %s\n' "$svc" "$state"
    [ "$state" = "active" ] || failed=1
done

echo "== Health checks =="
if curl -sk --max-time 5 https://localhost:8443/health > /dev/null; then
    echo "   sync server    ok"
else
    echo "   sync server    no answer"
    failed=1
fi
code="$(curl -s --max-time 5 -o /dev/null -w '%{http_code}' http://localhost:8080/login || true)"
echo "   file manager   HTTP ${code}"
[ "$code" = "200" ] || failed=1

if [ "$failed" = 1 ]; then
    echo
    echo "Something did not come up. Logs: journalctl -u <service> -n 30 --no-pager"
    echo "Roll back from your Mac with: ./update_pi.sh --rollback"
    exit 1
fi
echo
echo "Update applied."
