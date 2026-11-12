# Serves the latest low-res JPEG frame. Runs inside capture.py, which owns the camera.
# Clients poll because MJPEG is patchy on mobile Safari.

import time
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import config
import storage

# picamera2's FileOutput calls write() once per encoded frame, so this keeps only the latest.
class FrameSlot(io.BufferedIOBase):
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


# A viewer is dropped after LIVE_STREAM_VIEWER_TIMEOUT_SEC without a poll.
class ViewerLog:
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


# Shared with camera_backends.py so the HTTP handler and the encoder see the same frame and viewer count.
output = FrameSlot()
viewers = ViewerLog()


def _valid_token(token):
    return bool(token) and storage.validate_session(token)


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # keep console output focused on capture/analysis logs

    def _cors_headers(self):
        # The page on :8080 is another origin, so without this the browser blocks the response.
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
        # Imported here to avoid a circular import with person_detection.py.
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


# Webcam and synthetic backends never write a frame, so they only get 503s.
def run_server():
    server = ThreadingHTTPServer((config.LIVE_STREAM_HOST, config.LIVE_STREAM_PORT), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"[live] frame server listening on :{config.LIVE_STREAM_PORT}")
    return server
