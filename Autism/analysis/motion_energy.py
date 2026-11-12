# Detects repetitive motion from the oscillation in frame-to-frame change.
# MediaPipe has no install path on 32-bit Pi OS; analyze_segment()'s return shape is what the app relies on.

import subprocess

import numpy as np

import config


def _gray_frames(filepath, fps, width, height):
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


# Mean pixel change between consecutive frames; with a mask, only pixels inside it count.
def _motion_energy(frames, mask=None):
    diffs = np.abs(np.diff(frames.astype(np.int16), axis=0))
    if mask is not None:
        return diffs[:, mask].mean(axis=1)
    return diffs.reshape(diffs.shape[0], -1).mean(axis=1)


# Same as _motion_energy for pixels outside the mask. High values mean camera shake.
def _background_energy(frames, mask):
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


def _edge_masks(height, width, border_frac=0.15):
    border_h = int(height * border_frac)
    border_w = int(width * border_frac)
    center = np.zeros((height, width), dtype=bool)
    center[border_h: height - border_h, border_w: width - border_w] = True
    border = ~center
    return center, border


# Returns {"detected": bool, "peak_freq_hz": float, "band_ratio": float}.
def analyze_segment(filepath):
    width, height = config.ANALYSIS_FRAME_SIZE
    frames = _gray_frames(filepath, config.ANALYSIS_SAMPLE_FPS, width, height)

    if len(frames) < 8:
        return {"detected": False, "peak_freq_hz": 0.0, "band_ratio": 0.0}

    energy = _motion_energy(frames)
    center_mask, border_mask = _edge_masks(height, width)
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
