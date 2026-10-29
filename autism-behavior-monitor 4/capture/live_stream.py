"""
On-demand live-view frame server.

The camera can only be opened by one process at a time, so this has to
run inside capture.py (the process that already owns the camera)
rather than the separate sync_server. It exposes one endpoint that
always returns the most recently captured low-res JPEG frame; the
companion app polls it on an interval instead of holding a streaming
connection open. That's a deliberate choice over "real" MJPEG
(multipart/x-mixed-replace): it has patchy support in mobile Safari,
and this project doesn't have a real device to test that against.

Encoding on the camera side only runs while viewers.count > 0 - see
camera_backends.py's PiCameraBackend._watch_live_viewers(). An idle
companion app costs nothing beyond this small HTTP server sitting
there.

Run alongside capture.py automatically - no separate service needed.
"""

import time
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
import storage

class LatestFrame(io.BufferedIOBase):
    """Holds the most recent JPEG frame. picamera2's FileOutput calls
    .write() on this like it would a file, once per encoded frame."""

    def __init__(self):
        super().__init__()
        self._frame = None
        self._lock = threading.Lock()

    def write(self, buf):
        with self._lock:
            self._frame = bytes(buf)
        return len(buf)

    def read(self):
        with self._lock:
            return self._frame


class ViewerTracker:
    """Tracks distinct phones actively polling, keyed by session token.
    Polling has no persistent connection to notice a closed tab, so a
    viewer is dropped after LIVE_STREAM_VIEWER_TIMEOUT_SEC without a
    poll - camera_backends.py uses .count to decide whether it's safe
    to stop encoding the lores stream."""

    def __init__(self, timeout_sec=None):
        self._timeout = timeout_sec or config.LIVE_STREAM_VIEWER_TIMEOUT_SEC
        self._last_seen = {}
        self._lock = threading.Lock()

    def touch(self, client_id):
        with self._lock:
            self._last_seen[client_id] = time.time()

    @property
    def count(self):
        with self._lock:
            cutoff = time.time() - self._timeout
            self._last_seen = {k: v for k, v in self._last_seen.items() if v >= cutoff}
            return len(self._last_seen)


# Module-level singletons - camera_backends.py imports these directly so
# both the HTTP handler (below) and the camera-side encoder loop are
# looking at the same frame buffer and viewer count.
output = LatestFrame()
viewers = ViewerTracker()


def _valid_token(token):
    return bool(token) and storage.validate_session(token)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # keep console output focused on capture/analysis logs

    def _cors_headers(self):
        # The companion page (served from file_manager on a different
        # port, e.g. :8080) is a different origin from this server
        # (:8090), so without this the browser silently blocks
        # JavaScript from reading the response - it shows up client-side
        # as fetch() throwing "Failed to fetch", not as an HTTP error.
        # Matches the same "*" policy sync_server.py already uses for
        # the same reason (see its add_cors_headers).
        self.send_header("Access-Control-Allow-Origin", "*")

    def do_GET(self):
        path, _, query = self.path.partition("?")
        params = dict(p.split("=", 1) for p in query.split("&") if "=" in p)

        if path == "/live/frame":
            return self._handle_frame(params)
        if path == "/live/boxes":
            return self._handle_boxes(params)

        self.send_response(404)
        self._cors_headers()
        self.end_headers()

    def _handle_frame(self, params):
        token = params.get("token")
        if not _valid_token(token):
            self.send_response(401)
            self._cors_headers()
            self.end_headers()
            return

        viewers.touch(token)
        frame = output.read()
        if frame is None:
            # Encoder loop hasn't produced a frame yet - normal for the
            # first ~1-2s after a viewer connects while it spins up.
            self.send_response(503)
            self.send_header("Content-Type", "text/plain")
            self._cors_headers()
            self.end_headers()
            self.wfile.write(b"no frame yet")
            return

        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(frame)))
        self._cors_headers()
        self.end_headers()
        try:
            self.wfile.write(frame)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle_boxes(self, params):
        # Imported here, not at module top - person_detection.py imports
        # `output`/`viewers` from this module, so a top-level import here
        # would be circular.
        from capture.person_detection import output_boxes, box_viewers

        token = params.get("token")
        if not _valid_token(token):
            self.send_response(401)
            self._cors_headers()
            self.end_headers()
            return

        box_viewers.touch(token)
        body = json.dumps(output_boxes.read()).encode("utf-8")

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self._cors_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def run_server():
    """Starts the frame server in a background thread. Safe to call
    even for backends without live view (webcam/synthetic) - it'll just
    serve 503s forever since nothing ever calls output.write()."""
    server = ThreadingHTTPServer((config.LIVE_STREAM_HOST, config.LIVE_STREAM_PORT), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"[live] frame server listening on :{config.LIVE_STREAM_PORT}")
    return server
