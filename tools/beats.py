#!/usr/bin/env python3
"""Поиск долей (битов) в музыке для монтажа в такт.

    python3 tools/beats.py music/track.mp3 [--start 0 --dur 30]

Печатает BPM и таймкоды сильных долей — их используют как точки склеек.
"""
import argparse
import subprocess

import numpy as np

SR = 22050


def load(path, start, dur):
    cmd = ["ffmpeg", "-v", "error", "-ss", str(start), "-t", str(dur), "-i", path,
           "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    return np.frombuffer(subprocess.run(cmd, capture_output=True).stdout, np.float32)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--dur", type=float, default=60)
    a = ap.parse_args()
    y = load(a.file, a.start, a.dur)
    hop, win = 512, 1024
    frames = np.lib.stride_tricks.sliding_window_view(y, win)[::hop] * np.hanning(win)
    spec = np.abs(np.fft.rfft(frames, axis=1))
    flux = np.maximum(np.diff(np.log1p(spec), axis=0), 0).sum(axis=1)
    flux = (flux - flux.mean()) / (flux.std() + 1e-9)
    fps = SR / hop
    # темп через автокорреляцию огибающей (60–180 BPM)
    ac = np.correlate(flux, flux, "full")[len(flux) - 1:]
    lags = np.arange(int(fps * 60 / 180), int(fps * 60 / 60))
    lag = lags[np.argmax(ac[lags])]
    bpm = 60 * fps / lag
    # пики онсетов
    thr = np.percentile(flux, 90)
    peaks = [i for i in range(1, len(flux) - 1)
             if flux[i] > thr and flux[i] >= flux[i - 1] and flux[i] >= flux[i + 1]]
    times, last = [], -1
    for i in peaks:
        t = i / fps
        if t - last > 60 / bpm * 0.45:
            times.append(round(t + a.start, 2))
            last = t
    print(f"BPM ≈ {bpm:.0f}  (доля = {60 / bpm:.3f} с)")
    print("Сильные доли:", ", ".join(map(str, times)))


if __name__ == "__main__":
    main()
