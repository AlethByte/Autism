#!/usr/bin/env bash
# Starts every module and shows all their output in this one terminal,
# each line tagged with the module name. Ctrl+C stops all of them.
#
#   ./run_all.sh

cd "$(dirname "${BASH_SOURCE[0]}")"

if [ ! -d venv ]; then
    echo "No venv folder found. Create it first:"
    echo "  python3 -m venv venv && source venv/bin/activate && python3 -m pip install -r requirements.txt"
    exit 1
fi
source venv/bin/activate

export PYTHONUNBUFFERED=1
pids=()

start() {
    local tag
    tag="$(dirname "$1")"
    python3 "$1" > >(awk -v tag="[$tag]" '{ print tag, $0; fflush() }') 2>&1 &
    pids+=($!)
}

stop_all() {
    echo
    echo "Stopping everything..."
    kill "${pids[@]}" 2>/dev/null
    wait 2>/dev/null
    exit 0
}
trap stop_all INT TERM

start capture/capture.py
start analysis/worker.py
start file_manager/app.py
start sync/sync_server.py

wait
