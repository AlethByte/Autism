"""
Polls for recordings that haven't been analyzed yet and runs the
motion-energy detector on each. Runs as its own process/service, decoupled
from capture - a slow or failing analysis pass never blocks recording.

Run directly:
    python3 analysis/worker.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import storage
from analysis.motion_energy import analyze_segment


def process_pending():
    for recording in storage.list_unanalyzed_recordings():
        try:
            result = analyze_segment(recording["filepath"])
        except Exception as exc:
            print(f"[analysis] failed on {recording['filename']}: {exc}")
            storage.add_analysis_error(recording["id"], exc)
            continue

        storage.add_detection(
            recording["id"], result["detected"], result["peak_freq_hz"], result["band_ratio"]
        )
        if result["detected"]:
            storage.set_flagged(recording["id"], True)
        flag = "FLAGGED" if result["detected"] else "clear"
        print(
            f"[analysis] {recording['filename']}: {flag} "
            f"(peak {result['peak_freq_hz']:.2f} Hz, ratio {result['band_ratio']:.2f})"
        )


def run():
    storage.init_db()
    print(f"[analysis] worker started, polling every {config.ANALYSIS_POLL_INTERVAL_SEC}s")
    while True:
        process_pending()
        time.sleep(config.ANALYSIS_POLL_INTERVAL_SEC)


if __name__ == "__main__":
    run()
