# Records fixed-length segments and logs each finished one to the recordings database.
# Force a backend with CAMERA_BACKEND=pi|webcam|synthetic.

import os
import signal
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import storage
from capture.camera_backends import backend_order, CameraBackend
from capture.live_stream import run_server as run_live_stream_server
from capture.person_detection import run_detection_loop as run_person_detection


class Recorder:
    def __init__(self):
        self.backend = None
        self._stop_event = None

    def run(self, stop_event):
        self._stop_event = stop_event
        self.backend = self._open_camera()

        segments_since_cleanup = 0
        try:
            while not stop_event.is_set():
                self._check_disk_space(stop_event)
                if stop_event.is_set():
                    break
                if storage.is_recording_paused():
                    self._wait_while_paused(stop_event)
                    continue
                self._record_one_segment()

                segments_since_cleanup += 1
                if segments_since_cleanup >= 20:  # roughly hourly at 2min/segment
                    removed = storage.prune_recordings()
                    if removed:
                        print(f"[capture] retention cleanup removed {removed} old recording(s)")
                    segments_since_cleanup = 0
        finally:
            self.backend.close()
            print("[capture] stopped cleanly")

    def _open_camera(self) -> CameraBackend:
        last_error = None
        for backend in backend_order():
            print(f"[capture] trying backend: {backend.name}")
            try:
                backend.open()
            except Exception as exc:
                print(f"[capture] {backend.name} failed to open ({exc}), trying next")
                last_error = exc
                continue
            print(f"[capture] using backend: {backend.name}")
            return backend
        raise RuntimeError(f"no camera backend could be opened: {last_error}")

    def _wait_while_paused(self, stop_event):
        print("[capture] paused from the file manager, not recording")
        while storage.is_recording_paused() and not stop_event.is_set():
            stop_event.wait(1)
        if not stop_event.is_set():
            print("[capture] resumed, recording again")

    def _check_disk_space(self, stop_event):
        free_mb = storage.free_space_mb()
        if free_mb < config.MIN_FREE_SPACE_MB:
            print(
                f"[capture] low disk space ({free_mb:.0f} MB free, "
                f"minimum {config.MIN_FREE_SPACE_MB} MB) - pausing recording"
            )
            # Wait for space rather than hammering a full disk.
            stop_event.wait(30)

    def _record_one_segment(self):
        start_dt = datetime.now(timezone.utc)
        filename = start_dt.strftime("%Y-%m-%d_%H-%M-%S") + ".mp4"
        filepath = config.RECORDINGS_DIR / filename

        self.backend.start_recording(filepath)
        # Sleep in short increments so a stop signal interrupts promptly
        # instead of waiting out the full segment length.
        elapsed = 0
        step = 1
        while elapsed < config.SEGMENT_DURATION_SEC and not self._stop_event.is_set():
            if storage.is_recording_paused():
                break  # keep what was recorded so far as a short segment
            time.sleep(step)
            elapsed += step
        self.backend.stop_recording()

        end_dt = datetime.now(timezone.utc)
        duration = (end_dt - start_dt).total_seconds()
        size_bytes = filepath.stat().st_size if filepath.exists() else 0

        if size_bytes == 0:
            print(f"[capture] warning: {filename} is empty, skipping manifest entry")
            return

        recording_id = storage.add_recording(
            filename=filename,
            filepath=filepath,
            start_time=start_dt.isoformat(),
            end_time=end_dt.isoformat(),
            duration_sec=duration,
            size_bytes=size_bytes,
        )
        if getattr(self.backend, "_live_flagged", False):
            storage.set_flagged(recording_id, True)
            print(f"[capture] {filename} flagged live (erratic motion detected during recording)")
        print(f"[capture] saved {filename} ({duration:.0f}s, {size_bytes/1_000_000:.1f} MB)")


def main():
    storage.init_db()
    run_live_stream_server()  # harmless no-op traffic-wise if nobody polls it
    run_person_detection()

    stop_event = _Stopper()

    def handle_signal(signum, frame):
        print(f"[capture] received signal {signum}, finishing current segment...")
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    Recorder().run(stop_event)


class _Stopper:
    def __init__(self):
        self._flag = False

    def set(self):
        self._flag = True

    def is_set(self):
        return self._flag

    def wait(self, seconds):
        # Simple polling wait; fine at this granularity (called with
        # small values only) and keeps this dependency-free.
        end = time.time() + seconds
        while time.time() < end and not self._flag:
            time.sleep(min(0.5, end - time.time()))


if __name__ == "__main__":
    main()
