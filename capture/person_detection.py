"""
Lightweight person detection for the dashboard's bounding-box overlay.

Runs MobileNet-SSD (OpenCV's DNN module, Caffe weights, CPU-only) against
the same low-res JPEG frames already being produced for live view - see
live_stream.py's LatestFrame. Deliberately NOT wired into recordings or
the companion app: this exists purely so the dashboard can draw boxes on
top of its own live view.

A Pi 3B has no realistic way to run this per-frame, so it only runs
while box_viewers.count > 0 (dashboard's toggle is on), and even then
only every PERSON_DETECTION_INTERVAL_SEC - the dashboard just holds the
last box set on screen between updates. See config.py for the knobs.

Run alongside capture.py automatically - no separate service needed.
"""

import threading
import time

import config
from capture.live_stream import output as live_frame_output, viewers as live_viewers, ViewerTracker

PERSON_CLASS_ID = 15  # MobileNet-SSD's VOC label index for "person"

# Fixed key so the detector's own frame reads count as a "viewer" of the
# live stream - without this, frame encoding could stop (see
# camera_backends.py's _watch_live_viewers) even while box_viewers is
# still watching, since box viewers poll /live/boxes, not /live/frame.
_DETECTOR_VIEWER_KEY = "__person_detector__"


class LatestBoxes:
    """Holds the most recent set of detected person boxes, as relative
    (0-1) coordinates so the dashboard can scale them to whatever size
    it displays the live-view image at."""

    def __init__(self):
        self._boxes = []
        self._lock = threading.Lock()

    def set(self, boxes):
        with self._lock:
            self._boxes = boxes

    def read(self):
        with self._lock:
            return list(self._boxes)


output_boxes = LatestBoxes()
box_viewers = ViewerTracker(timeout_sec=config.LIVE_STREAM_VIEWER_TIMEOUT_SEC)

_net = None


def _load_net():
    global _net
    if _net is None:
        import cv2
        _net = cv2.dnn.readNetFromCaffe(
            str(config.PERSON_DETECTION_PROTOTXT),
            str(config.PERSON_DETECTION_CAFFEMODEL),
        )
    return _net


def _detect_people(jpeg_bytes):
    import cv2
    import numpy as np

    arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
    frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if frame is None:
        return []

    net = _load_net()
    size = config.PERSON_DETECTION_INPUT_SIZE
    blob = cv2.dnn.blobFromImage(frame, 0.007843, (size, size), 127.5)
    net.setInput(blob)
    detections = net.forward()

    boxes = []
    for i in range(detections.shape[2]):
        confidence = float(detections[0, 0, i, 2])
        class_id = int(detections[0, 0, i, 1])
        if class_id != PERSON_CLASS_ID or confidence < config.PERSON_DETECTION_CONFIDENCE_THRESHOLD:
            continue
        x1, y1, x2, y2 = detections[0, 0, i, 3:7]  # already normalized 0-1
        x1, y1 = max(0.0, float(x1)), max(0.0, float(y1))
        x2, y2 = min(1.0, float(x2)), min(1.0, float(y2))
        boxes.append({
            "x": x1, "y": y1, "w": x2 - x1, "h": y2 - y1,
            "confidence": round(confidence, 2),
        })
    return boxes


def run_detection_loop():
    """Starts the detection loop in a background thread. Safe to call
    even if the model files aren't present yet - logs once and serves
    an empty box list forever rather than crashing capture.py."""
    def _loop():
        model_ready = config.PERSON_DETECTION_PROTOTXT.exists() and config.PERSON_DETECTION_CAFFEMODEL.exists()
        if not model_ready:
            print(
                f"[detect] model files not found in {config.PERSON_DETECTION_MODEL_DIR} - "
                "bounding boxes will stay empty until they're downloaded."
            )

        while True:
            if model_ready and box_viewers.count > 0:
                live_viewers.touch(_DETECTOR_VIEWER_KEY)  # keep frame encoding alive
                frame = live_frame_output.read()
                if frame is not None:
                    try:
                        output_boxes.set(_detect_people(frame))
                    except Exception as exc:
                        print(f"[detect] inference failed: {exc}")
                time.sleep(config.PERSON_DETECTION_INTERVAL_SEC)
            else:
                if output_boxes.read():
                    output_boxes.set([])  # clear stale boxes once nobody's watching
                time.sleep(1.0)

    thread = threading.Thread(target=_loop, daemon=True)
    thread.start()
    print("[detect] person-detection loop started")
    return thread
