"""
Central configuration for the behavior-monitoring device software.

Everything you're likely to want to tweak lives here instead of being
scattered across modules. All three subsystems (capture, file_manager,
sync) import from this file.
"""

from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
RECORDINGS_DIR = BASE_DIR / "recordings"

DATA_DIR.mkdir(exist_ok=True)
RECORDINGS_DIR.mkdir(exist_ok=True)

DB_PATH = DATA_DIR / "app.db"

# ---------------------------------------------------------------------------
# Capture settings
# ---------------------------------------------------------------------------
# Batch/chunked recording: record fixed-length segments instead of one
# continuous stream. Bounds memory use and matches the "batch over
# real-time" tradeoff from the brief.
SEGMENT_DURATION_SEC = 120          # 2 min per file; brief suggests 1-5 min

# Pi 3B has 1GB RAM and no hardware headroom to spare. Start conservative;
# 1280x720 is a reasonable ceiling to try first. Drop to (640, 480) if you
# see dropped frames, memory pressure, or the encoder falling behind.
VIDEO_RESOLUTION = (1280, 720)
VIDEO_FRAMERATE = 30
VIDEO_BITRATE = 4_000_000           # bits/sec, tune for quality vs. storage

MIN_FREE_SPACE_MB = 500             # pause new recording below this
RETENTION_DAYS = 30                 # auto-delete UNFLAGGED recordings older than this

# ---------------------------------------------------------------------------
# Motion analysis (rule-based frequency detector)
# ---------------------------------------------------------------------------
# Pose estimation (MediaPipe) has no working install on 32-bit ARM Bookworm
# yet - official wheels only cover aarch64/x86_64. This is the interim
# approach: frame-differencing + FFT instead of skeletal tracking. See
# analysis/motion_energy.py.
ANALYSIS_SAMPLE_FPS = 10            # frames/sec sampled; Nyquist = 5 Hz
ANALYSIS_FRAME_SIZE = (160, 120)    # downscaled (w, h) - keeps this cheap on the 3B
ANALYSIS_POLL_INTERVAL_SEC = 15     # how often the worker checks for new segments

# Starting points, not clinically validated - expect to tune these against
# real recorded footage once you have some.
STIM_FREQ_MIN_HZ = 0.5              # lower bound of "repetitive motion" band
STIM_FREQ_MAX_HZ = 5.0              # upper bound
STIM_BAND_RATIO_THRESHOLD = 0.15    # peak-in-band power / total power to flag
STIM_MIN_MOTION_STD = 1.5           # filters out near-static clips

# ---------------------------------------------------------------------------
# Live view (on-demand, polled JPEG snapshots from a second low-res
# "lores" camera stream - not a persistent MJPEG connection). Runs
# inside capture.py's process since the camera can only be opened by
# one process at a time. Only encodes while a phone is actively polling
# - see capture/live_stream.py and camera_backends.py's
# _watch_live_viewers().
# ---------------------------------------------------------------------------
LIVE_STREAM_HOST = "0.0.0.0"
LIVE_STREAM_PORT = 8090
LIVE_STREAM_RESOLUTION = (320, 240)   # kept small - this runs on top of normal recording
LIVE_STREAM_JPEG_QUALITY = 60         # 0-100, lower = less CPU/bandwidth per frame
LIVE_STREAM_VIEWER_TIMEOUT_SEC = 8    # a poller that stops calling in is dropped after this

# ---------------------------------------------------------------------------
# File manager (on-device web UI) settings
# ---------------------------------------------------------------------------
FILE_MANAGER_HOST = "0.0.0.0"
FILE_MANAGER_PORT = 8080
FILE_MANAGER_SECRET_KEY_PATH = DATA_DIR / "flask_secret.key"
FILE_MANAGER_PASSWORD_HASH_PATH = DATA_DIR / "password.hash"
SESSION_LIFETIME_HOURS = 12

USB_MOUNT_SEARCH_PATHS = ["/media", "/mnt"]

# ---------------------------------------------------------------------------
# Sync server (companion app) settings
# ---------------------------------------------------------------------------
SYNC_HOST = "0.0.0.0"
SYNC_PORT = 8443
SYNC_CERT_PATH = DATA_DIR / "cert.pem"
SYNC_KEY_PATH = DATA_DIR / "key.pem"

PAIRING_TOKEN_TTL_SEC = 300          # QR code / pairing token validity window
SESSION_IDLE_TIMEOUT_DAYS = 90       # companion app session expiry

# Rough throughput floor (bytes/sec) below which we treat the connection as
# "cellular-like" and hold back full footage by default. See
# sync/network_quality.py for the full policy.
FULL_FOOTAGE_THROUGHPUT_FLOOR = 300_000

LIVE_ANALYSIS_SAMPLE_FPS = 5
LIVE_ANALYSIS_WINDOW_SEC = 6

STIM_BACKGROUND_RATIO_THRESHOLD = 0.3

STIM_MIN_FOREGROUND_DOMINANCE = 1.5  # person motion must exceed background motion by this factor

DISPLAY_TZ = "Asia/Manila"

# ---------------------------------------------------------------------------
# Person detection (dashboard-only bounding box overlay)
# ---------------------------------------------------------------------------
# Runs on the same lores JPEG frames already produced for live view - see
# capture/person_detection.py. Only active while the dashboard's "Show
# bounding boxes" toggle is on; never applied to recordings or the phone.
PERSON_DETECTION_MODEL_DIR = BASE_DIR / "models"
PERSON_DETECTION_PROTOTXT = PERSON_DETECTION_MODEL_DIR / "MobileNetSSD_deploy.prototxt"
PERSON_DETECTION_CAFFEMODEL = PERSON_DETECTION_MODEL_DIR / "MobileNetSSD_deploy.caffemodel"
PERSON_DETECTION_INTERVAL_SEC = 1.0     # inference cadence; Pi 3B can't do this per-frame
PERSON_DETECTION_CONFIDENCE_THRESHOLD = 0.5
PERSON_DETECTION_INPUT_SIZE = 300       # MobileNet-SSD's expected square input
