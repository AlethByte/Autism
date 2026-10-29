"""
Rule-based repetitive-motion detector.

Pose estimation (MediaPipe) has no working install path on 32-bit ARM
Raspberry Pi OS yet - the official wheels only cover aarch64/x86_64, and
the old community armv7l wheels target Python 3.7, which Bookworm doesn't
ship. This is the interim approach: instead of tracking body joints, it
tracks how much each frame changes from the last one (motion energy), then
looks for a sustained, periodic oscillation in that signal - the
frame-differencing equivalent of watching an arm flap back and forth
rather than tracking the arm itself.

Swap this out for real pose-based detection once running on Pi 4/64-bit;
analyze_segment()'s return shape is what the rest of the app depends on,
not how it gets there.
"""

import subprocess

import numpy as np

import config


def _extract_grayscale_frames(filepath, fps, width, height):
    cmd = [
        "ffmpeg", "-v", "error", "-i", str(filepath),
        "-vf", f"fps={fps},scale={width}:{height}",
        "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed on {filepath}: {proc.stderr.decode(errors='replace')}")

    frame_size = width * height
    n_frames = len(proc.stdout) // frame_size
    if n_frames == 0:
        return np.empty((0, height, width), dtype=np.uint8)
    raw = proc.stdout[: n_frames * frame_size]
    return np.frombuffer(raw, dtype=np.uint8).reshape(n_frames, height, width)


def _motion_energy(frames, mask=None):
    """Mean absolute pixel change between consecutive frames - one scalar
    per frame-pair, so len(energy) == len(frames) - 1. If mask is given
    (boolean array over height/width), only pixels inside it count -
    used to restrict analysis to detected person regions."""
    diffs = np.abs(np.diff(frames.astype(np.int16), axis=0))
    if mask is not None:
        return diffs[:, mask].mean(axis=1)
    return diffs.reshape(diffs.shape[0], -1).mean(axis=1)


def _background_energy(frames, mask):
    """Same as _motion_energy but for pixels OUTSIDE the person mask. If
    this is nearly as high as the foreground energy, the whole frame is
    moving together - camera shake/vibration, not real localized motion -
    and detection should be suppressed."""
    inverse = ~mask
    if not inverse.any():
        return None
    diffs = np.abs(np.diff(frames.astype(np.int16), axis=0))
    return diffs[:, inverse].mean(axis=1)


def _dominant_band(energy, sample_fps, min_hz, max_hz):
    detrended = energy - energy.mean()
    windowed = detrended * np.hanning(len(detrended))
    spectrum = np.abs(np.fft.rfft(windowed))
    freqs = np.fft.rfftfreq(len(windowed), d=1.0 / sample_fps)

    band = (freqs >= min_hz) & (freqs <= max_hz)
    total_power = spectrum[1:].sum()  # exclude DC bin
    if not band.any() or total_power == 0:
        return 0.0, 0.0

    band_spectrum = spectrum[band]
    peak_freq = float(freqs[band][band_spectrum.argmax()])
    band_ratio = float(band_spectrum.max() / total_power)
    return peak_freq, band_ratio


def _border_center_masks(height, width, border_frac=0.15):
    """Static geometric split: outer border as a camera-shake proxy
    background, inner region as foreground. No object detection - camera
    shake moves the whole frame roughly equally (including the border),
    while real localized motion concentrates more centrally."""
    border_h = int(height * border_frac)
    border_w = int(width * border_frac)
    center = np.zeros((height, width), dtype=bool)
    center[border_h: height - border_h, border_w: width - border_w] = True
    border = ~center
    return center, border


def analyze_segment(filepath):
    """Returns {"detected": bool, "peak_freq_hz": float, "band_ratio": float}.
    Analyzes the whole frame (no object detection) - a static center/border
    split is used only to catch camera-shake false positives; everything
    else in the visible frame contributes to detection as before."""
    width, height = config.ANALYSIS_FRAME_SIZE
    frames = _extract_grayscale_frames(filepath, config.ANALYSIS_SAMPLE_FPS, width, height)

    if len(frames) < 8:
        return {"detected": False, "peak_freq_hz": 0.0, "band_ratio": 0.0}

    energy = _motion_energy(frames)
    center_mask, border_mask = _border_center_masks(height, width)
    center_energy = _motion_energy(frames, mask=center_mask)
    border_energy = _motion_energy(frames, mask=border_mask)

    peak_freq, band_ratio = _dominant_band(
        energy, config.ANALYSIS_SAMPLE_FPS, config.STIM_FREQ_MIN_HZ, config.STIM_FREQ_MAX_HZ
    )
    foreground_dominant = (
        border_energy.std() == 0
        or center_energy.std() >= border_energy.std() * config.STIM_MIN_FOREGROUND_DOMINANCE
    )
    detected = bool(
        band_ratio >= config.STIM_BAND_RATIO_THRESHOLD
        and energy.std() >= config.STIM_MIN_MOTION_STD
        and foreground_dominant
    )
    return {"detected": detected, "peak_freq_hz": peak_freq, "band_ratio": band_ratio}
