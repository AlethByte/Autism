# Pi camera, USB webcam and synthetic backends. Force one with CAMERA_BACKEND=pi|webcam|synthetic.

import os
import signal
import subprocess
import threading
from pathlib import Path

import config


class CameraBackend:
    name = "base"

    def open(self):
        raise NotImplementedError

    def start_recording(self, output_path: Path):
        raise NotImplementedError

    def stop_recording(self):
        raise NotImplementedError

    def close(self):
        raise NotImplementedError


class PiCameraBackend(CameraBackend):
    name = "picamera2"

    def __init__(self):
        from picamera2 import Picamera2
        from picamera2.encoders import H264Encoder, JpegEncoder
        from picamera2.outputs import FfmpegOutput, FileOutput

        self._Picamera2 = Picamera2
        self._H264Encoder = H264Encoder
        self._FfmpegOutput = FfmpegOutput
        self._JpegEncoder = JpegEncoder
        self._FileOutput = FileOutput
        self.picam2 = None
        self._output = None
        self._record_encoder = None

        # Live-view state - see _live_encoder_loop below.
        self._live_encoder = None
        self._live_watch_stop = None
        self._live_watch_thread = None

        self._recording = False
        self._live_flagged = False
        self._live_analysis_stop = None
        self._live_analysis_thread = None

    def open(self):
        # Imported here, not at module level, so backends that don't
        # support live view (webcam/synthetic) never need this module.
        from capture.live_stream import output as live_frame_output, viewers as live_viewers
        self._live_frame_output = live_frame_output
        self._live_viewers = live_viewers

        self.picam2 = self._Picamera2()
        # "main" feeds the H264 recorder; "lores" is only encoded while someone watches live.
        video_config = self.picam2.create_video_configuration(
            main={"size": config.VIDEO_RESOLUTION},
            lores={"size": config.LIVE_STREAM_RESOLUTION, "format": "YUV420"},
        )
        self.picam2.configure(video_config)
        self.picam2.start()

        self._live_watch_stop = threading.Event()
        self._live_watch_thread = threading.Thread(
            target=self._live_encoder_loop, daemon=True
        )
        self._live_watch_thread.start()

        self._live_analysis_stop = threading.Event()
        self._live_analysis_thread = threading.Thread(
            target=self._live_analysis_loop, daemon=True
        )
        self._live_analysis_thread.start()

    def _live_encoder_loop(self):
        encoding = False

        while not self._live_watch_stop.is_set():
            want = self._live_viewers.count > 0
            if want and not encoding:
                try:
                    self._live_encoder = self._JpegEncoder(q=config.LIVE_STREAM_JPEG_QUALITY)
                    self.picam2.start_encoder(
                        self._live_encoder,
                        self._FileOutput(self._live_frame_output),
                        name="lores",
                    )
                    encoding = True
                    print("[capture] live view started")
                except Exception as exc:
                    print(f"[capture] live view failed to start: {exc}")
                    self._live_encoder = None
            elif not want and encoding:
                try:
                    self.picam2.stop_encoder(self._live_encoder)
                except Exception as exc:
                    print(f"[capture] live view failed to stop cleanly: {exc}")
                self._live_encoder = None
                encoding = False
                print("[capture] live view stopped (no viewers)")
            self._live_watch_stop.wait(1.0)

        if encoding and self._live_encoder is not None:
            try:
                self.picam2.stop_encoder(self._live_encoder)
            except Exception:
                pass

    def _live_analysis_loop(self):
        from collections import deque
        import numpy as np
        from analysis.motion_energy import _motion_energy, _dominant_band

        max_frames = config.LIVE_ANALYSIS_SAMPLE_FPS * config.LIVE_ANALYSIS_WINDOW_SEC
        window = deque(maxlen=max_frames)

        while not self._live_analysis_stop.is_set():
            if self._recording:
                arr = self.picam2.capture_array("lores")
                gray = arr[: arr.shape[0] * 2 // 3]
                window.append(gray)

                if len(window) >= 8:
                    frames = np.stack(window)
                    energy = _motion_energy(frames)
                    peak_freq, band_ratio = _dominant_band(
                        energy, config.LIVE_ANALYSIS_SAMPLE_FPS,
                        config.STIM_FREQ_MIN_HZ, config.STIM_FREQ_MAX_HZ,
                    )
                    detected = (
                        band_ratio >= config.STIM_BAND_RATIO_THRESHOLD
                        and energy.std() >= config.STIM_MIN_MOTION_STD
                    )
                    if detected:
                        self._live_flagged = True
                        print(f"[live-analysis] FLAGGED (peak {peak_freq:.2f} Hz, ratio {band_ratio:.2f})")
            else:
                window.clear()
            self._live_analysis_stop.wait(1.0 / config.LIVE_ANALYSIS_SAMPLE_FPS)

    def start_recording(self, output_path: Path):
        self._recording = True
        self._live_flagged = False
        self._record_encoder = self._H264Encoder(bitrate=config.VIDEO_BITRATE)
        self._output = self._FfmpegOutput(str(output_path))
        # start_recording()/stop_recording() would also stop the live encoder
        # and the camera, freezing the live view after the first segment.
        self.picam2.start_encoder(self._record_encoder, self._output, name="main")

    def stop_recording(self):
        self.picam2.stop_encoder(self._record_encoder)
        self._record_encoder = None
        self._output = None

    def close(self):
        if self._live_watch_stop:
            self._live_watch_stop.set()
        if self._live_watch_thread:
            self._live_watch_thread.join(timeout=2)
        if self.picam2:
            self.picam2.close()


def _stop_ffmpeg_process(process, timeout=10):
    if process and process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()


class WebcamBackend(CameraBackend):
    name = "webcam"

    def __init__(self, device="/dev/video0"):
        self.device = device
        self._process = None

    def open(self):
        if not Path(self.device).exists():
            raise RuntimeError(f"WebcamBackend: {self.device} not found")

    def start_recording(self, output_path: Path):
        w, h = config.VIDEO_RESOLUTION
        cmd = [
            "ffmpeg", "-y", "-nostdin", "-loglevel", "error",
            "-f", "v4l2", "-video_size", f"{w}x{h}", "-framerate", str(config.VIDEO_FRAMERATE),
            "-i", self.device,
            "-t", str(config.SEGMENT_DURATION_SEC + 5),
            "-pix_fmt", "yuv420p", str(output_path),
        ]
        self._process = subprocess.Popen(cmd)

    def stop_recording(self):
        _stop_ffmpeg_process(self._process)
        self._process = None

    def close(self):
        self.stop_recording()


class SyntheticBackend(CameraBackend):
    name = "synthetic"

    def __init__(self):
        self._process = None

    def open(self):
        pass

    def start_recording(self, output_path: Path):
        w, h = config.VIDEO_RESOLUTION
        cmd = [
            "ffmpeg", "-y", "-nostdin", "-loglevel", "error",
            "-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate={config.VIDEO_FRAMERATE}",
            "-t", str(config.SEGMENT_DURATION_SEC + 5),
            "-pix_fmt", "yuv420p", str(output_path),
        ]
        self._process = subprocess.Popen(cmd)

    def stop_recording(self):
        _stop_ffmpeg_process(self._process)
        self._process = None

    def close(self):
        self.stop_recording()


def _webcam_available(device="/dev/video0") -> bool:
    return Path(device).exists()


# True only if libcamera sees a sensor; picamera2 imports fine with no camera attached.
def _pi_camera_detected() -> bool:
    try:
        from picamera2 import Picamera2
    except ImportError:
        return False

    try:
        return len(Picamera2.global_camera_info()) > 0
    except RuntimeError:
        # libcamera stack itself couldn't be reached (no CSI device node)
        return False


# Preference order. A forced backend is returned alone so its failure shows.
def backend_order(forced: str = "") -> list[CameraBackend]:
    forced = (forced or os.environ.get("CAMERA_BACKEND", "")).lower().strip()

    if forced == "pi":
        return [PiCameraBackend()]
    if forced in ("webcam", "opencv"):
        return [WebcamBackend()]
    if forced == "synthetic":
        return [SyntheticBackend()]

    candidates = []
    if _pi_camera_detected():
        candidates.append(PiCameraBackend())
    if _webcam_available():
        candidates.append(WebcamBackend())
    candidates.append(SyntheticBackend())
    return candidates
