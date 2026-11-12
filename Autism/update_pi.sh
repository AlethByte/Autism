#!/usr/bin/env bash
# Pushes this folder to the Pi over SSH and restarts the services.
# Run it from the Mac, inside the project folder.
#
#   ./update_pi.sh                    # update raspberrypi.local
#   ./update_pi.sh 10.121.181.83      # update by IP (it changes after reboots)
#   ./update_pi.sh --dry-run          # list what would change, touch nothing
#   ./update_pi.sh --rollback         # restore the code from before the last update
#
# Environment overrides: PI_HOST, PI_USER, PI_DIR.

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

PI_USER="${PI_USER:-raspberrypi}"
PI_HOST="${PI_HOST:-raspberrypi.local}"
PI_DIR="${PI_DIR:-/home/${PI_USER}/Autism}"
BACKUP_DIR="/home/${PI_USER}/Autism-backups"
KEEP_BACKUPS=5

dry_run=0
rollback=0
for arg in "$@"; do
    case "$arg" in
        --dry-run)  dry_run=1 ;;
        --rollback) rollback=1 ;;
        -h|--help)  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        -*)         echo "Unknown option: $arg" >&2; exit 2 ;;
        *)          PI_HOST="$arg" ;;
    esac
done

# One connection for every step, so a password is typed once at most.
mkdir -p "$HOME/.ssh"
SSH_OPTS=(-o ConnectTimeout=8 -o ControlMaster=auto -o "ControlPath=$HOME/.ssh/autism-%C" -o ControlPersist=120)
pi() { ssh "${SSH_OPTS[@]}" "${PI_USER}@${PI_HOST}" "$@"; }
# Same, with a terminal so sudo can ask for a password if it needs to.
pi_tty() { ssh -t "${SSH_OPTS[@]}" "${PI_USER}@${PI_HOST}" "$@"; }

echo "== Connecting to ${PI_USER}@${PI_HOST} =="
if ! pi true; then
    echo "Could not reach the Pi. Check it is powered and on the network." >&2
    echo "Its IP can change after a reboot: run 'hostname -I' on the Pi, then ./update_pi.sh <ip>" >&2
    exit 1
fi

if [ "$rollback" = 1 ]; then
    echo "== Restoring the newest backup =="
    latest="$(pi "ls -1t ${BACKUP_DIR}/code-*.tar.gz 2>/dev/null | head -n 1")"
    if [ -z "$latest" ]; then
        echo "No backup found in ${BACKUP_DIR}." >&2
        exit 1
    fi
    echo "   ${latest}"
    pi "tar xzf '${latest}' -C '$(dirname "$PI_DIR")'"
    pi_tty "bash '${PI_DIR}/apply_update.sh'"
    exit 0
fi

if ! pi "command -v rsync > /dev/null"; then
    echo "rsync is missing on the Pi. Install it once with: sudo apt install -y rsync" >&2
    exit 1
fi

# Never sent: the Pi's own venv, passwords, certificates, database and footage.
EXCLUDES=(
    --exclude 'venv/' --exclude 'data/' --exclude 'recordings/' --exclude 'models/'
    --exclude '__pycache__/' --exclude '*.pyc' --exclude '.git/'
    --exclude '.DS_Store' --exclude '__MACOSX/' --exclude '*.zip'
)

if [ "$dry_run" = 1 ]; then
    echo "== Dry run: nothing will change =="
    rsync -rltzni --delete "${EXCLUDES[@]}" -e "ssh ${SSH_OPTS[*]}" ./ "${PI_USER}@${PI_HOST}:${PI_DIR}/"
    exit 0
fi

if pi "[ -d '${PI_DIR}' ]"; then
    echo "== Backing up the current code on the Pi =="
    stamp="$(date +%Y-%m-%d_%H-%M-%S)"
    pi "mkdir -p '${BACKUP_DIR}' && tar czf '${BACKUP_DIR}/code-${stamp}.tar.gz' \
        --exclude=venv --exclude=data --exclude=recordings --exclude=models --exclude=__pycache__ \
        -C '$(dirname "$PI_DIR")' '$(basename "$PI_DIR")' \
        && ls -1t ${BACKUP_DIR}/code-*.tar.gz | tail -n +$((KEEP_BACKUPS + 1)) | xargs -r rm -f"
else
    pi "mkdir -p '${PI_DIR}'"
fi

echo "== Sending files =="
rsync -rltzi --delete "${EXCLUDES[@]}" -e "ssh ${SSH_OPTS[*]}" ./ "${PI_USER}@${PI_HOST}:${PI_DIR}/"

echo "== Applying on the Pi =="
pi_tty "bash '${PI_DIR}/apply_update.sh'"
