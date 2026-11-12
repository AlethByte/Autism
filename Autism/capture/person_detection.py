# Person boxes for the dashboard overlay (OpenCV MobileNet-SSD, CPU only).
# Runs only while box_viewers has someone, at most every PERSON_DETECTION_INTERVAL_SEC.

import threading
import time

import config
from capture.live_stream import output as live_frame_output, viewers as live_viewers, ViewerLog

PERSON_CLASS_ID = 15  # MobileNet-SSD's VOC label index for "person"

# Fixed key so detector reads count as a live viewer and encoding keeps running.
_DETECTOR_VIEWER_KEY = "__person_detector__"


# Relative (0-1) coordinates, so the dashboard can scale them.
class BoxSlot:
    def __init__(self):
        self._boxes = []
        self._lock = threading.Lock()

    def set(self, boxes):
        with self._lock:
            self._boxes = boxes

    def read(self):
        with self._lock:
            return list(self._boxes)


output_boxes = BoxSlot()
box_viewers = ViewerLog(timeout_sec=config.LIVE_STREAM_VIEWER_TIMEOUT_SEC)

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


# With no model files it logs once and serves empty boxes.
def run_detection_loop():
    def _loop():
        model_ready = config.PERSON_DETECTION_PROTOTXT.exists() and config.PERSON_DETECTION_CAFFEMODEL.exists()
        if not model_ready:
            print(
                f"[detect] model files not found in {config.PERSON_DETECTION_MODEL_DIR} - "
                "bounding boxes will stay empty until they're downloaded."
            )

        last_error = None
        while True:
            if model_ready and box_viewers.count > 0:
                live_viewers.touch(_DETECTOR_VIEWER_KEY)  # keep frame encoding alive
                frame = live_frame_output.read()
                if frame is not None:
                    try:
                        output_boxes.set(_detect_people(frame))
                        last_error = None
                    except Exception as exc:
                        # Same error every second would flood the journal.
                        if str(exc) != last_error:
                            print(f"[detect] inference failed: {exc}")
                            last_error = str(exc)
                time.sleep(config.PERSON_DETECTION_INTERVAL_SEC)
            else:
                if output_boxes.read():
                    output_boxes.set([])  # clear stale boxes once nobody's watching
                time.sleep(1.0)

    thread = threading.Thread(target=_loop, daemon=True)
    thread.start()
    print("[detect] person-detection loop started")
    return thread
