#!/usr/bin/env python3
"""Технический разбор референса Reels.

Использование:
    python3 tools/analyze_reference.py references/video.mp4 [--transcribe]
    python3 tools/analyze_reference.py references/          # все видео в папке

Результат: references/_analysis/<имя>/
    report.json        — метаданные, склейки, длины планов, темп, громкость
    contact_sheet.jpg  — по кадру из каждого плана (с таймкодами)
    hook_sheet.jpg     — первые 3 секунды по 0.5 с (анализ хука)
    frames/            — отдельные кадры для детального просмотра
    transcript.txt     — расшифровка речи (с --transcribe)
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def probe(path):
    out = run(["ffprobe", "-v", "error", "-print_format", "json",
               "-show_format", "-show_streams", str(path)]).stdout
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), {})
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    num, den = (v.get("avg_frame_rate", "0/1").split("/") + ["1"])[:2]
    fps = float(num) / float(den) if float(den) else 0
    w, h = v.get("width", 0), v.get("height", 0)
    rot = 0
    for sd in v.get("side_data_list", []):
        rot = abs(int(sd.get("rotation", 0)))
    if rot in (90, 270):
        w, h = h, w
    return {
        "duration": round(float(data["format"].get("duration", 0)), 2),
        "width": w, "height": h,
        "aspect": f"{w}:{h}" if w else None,
        "vertical": h > w,
        "fps": round(fps, 2),
        "video_codec": v.get("codec_name"),
        "has_audio": a is not None,
        "bitrate_kbps": int(int(data["format"].get("bit_rate", 0)) / 1000),
    }


def detect_scenes(path, threshold):
    from scenedetect import detect, ContentDetector
    scenes = detect(str(path), ContentDetector(threshold=threshold))
    return [(round(s.seconds, 2), round(e.seconds, 2)) for s, e in scenes]


def loudness(path):
    r = run(["ffmpeg", "-hide_banner", "-i", str(path), "-af",
             "ebur128=peak=true", "-f", "null", "-"])
    res = {}
    for line in r.stderr.splitlines()[-15:]:
        line = line.strip()
        if line.startswith("I:"):
            res["integrated_lufs"] = float(line.split()[1])
        elif line.startswith("LRA:"):
            res["loudness_range_lu"] = float(line.split()[1])
        elif line.startswith("Peak:"):
            res["true_peak_dbfs"] = float(line.split()[1])
    return res


def extract_frame(path, t, dst):
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(path),
         "-frames:v", "1", "-vf", "scale=360:-2", str(dst)])
    return dst if dst.exists() else None


def sheet(images, labels, dst, cols=6):
    images = [(Image.open(p), l) for p, l in zip(images, labels) if p]
    if not images:
        return
    w, h = images[0][0].size
    rows = (len(images) + cols - 1) // cols
    canvas = Image.new("RGB", (cols * w, rows * (h + 28)), "white")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype(FONT, 18)
    for i, (img, label) in enumerate(images):
        x, y = (i % cols) * w, (i // cols) * (h + 28)
        canvas.paste(img.resize((w, h)), (x, y + 28))
        draw.text((x + 6, y + 4), label, fill="black", font=font)
    canvas.save(dst, quality=85)


def color_stats(frames):
    """Средняя яркость, насыщенность и тёплый/холодный баланс по кадрам."""
    import numpy as np
    bright, sat, warm = [], [], []
    for p in frames:
        if not p:
            continue
        img = Image.open(p).convert("RGB")
        arr = np.asarray(img).astype(float)
        hsv = np.asarray(img.convert("HSV")).astype(float)
        bright.append(hsv[..., 2].mean() / 255)
        sat.append(hsv[..., 1].mean() / 255)
        warm.append((arr[..., 0].mean() - arr[..., 2].mean()) / 255)
    if not bright:
        return {}
    m = lambda x: round(float(sum(x) / len(x)), 3)
    return {"brightness": m(bright), "saturation": m(sat),
            "warmth": m(warm),
            "note": "brightness/saturation 0..1; warmth >0 тёплый, <0 холодный"}


def analyze(path, transcribe=False, threshold=27.0):
    out = path.parent / "_analysis" / path.stem
    frames_dir = out / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)
    meta = probe(path)
    dur = meta["duration"]

    scenes = detect_scenes(path, threshold) or [(0.0, dur)]
    shots = [round(e - s, 2) for s, e in scenes]
    cuts = [s for s, _ in scenes[1:]]

    # Кадр из середины каждого плана
    shot_frames, labels = [], []
    for i, (s, e) in enumerate(scenes[:48]):
        t = s + (e - s) / 2
        shot_frames.append(extract_frame(path, t, frames_dir / f"shot_{i:02d}.jpg"))
        labels.append(f"#{i+1} {s:.1f}s ({e-s:.1f}s)")
    sheet(shot_frames, labels, out / "contact_sheet.jpg")

    # Хук: первые 3 секунды
    hook_t = [x / 2 for x in range(0, 7) if x / 2 < dur]
    hook_frames = [extract_frame(path, t, frames_dir / f"hook_{t:.1f}.jpg") for t in hook_t]
    sheet(hook_frames, [f"{t:.1f}s" for t in hook_t], out / "hook_sheet.jpg", cols=7)

    report = {
        "file": path.name,
        "meta": meta,
        "editing": {
            "shots_count": len(scenes),
            "cuts_per_second": round(len(cuts) / dur, 2) if dur else 0,
            "avg_shot_sec": round(sum(shots) / len(shots), 2),
            "min_shot_sec": min(shots), "max_shot_sec": max(shots),
            "first_cut_sec": cuts[0] if cuts else None,
            "cuts_sec": cuts,
            "shots": [{"start": s, "end": e, "len": round(e - s, 2)} for s, e in scenes],
        },
        "color": color_stats(shot_frames),
        "audio": loudness(path) if meta["has_audio"] else None,
    }

    if transcribe and meta["has_audio"]:
        try:
            import whisper
            model = whisper.load_model("small")
            res = model.transcribe(str(path))
            lines = [f"[{s['start']:.1f}-{s['end']:.1f}] {s['text'].strip()}"
                     for s in res["segments"]]
            (out / "transcript.txt").write_text("\n".join(lines), encoding="utf-8")
            report["speech"] = {"language": res.get("language"),
                                "has_speech": bool(lines)}
        except Exception as e:  # noqa: BLE001
            report["speech"] = {"error": str(e)}

    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(f"✓ {path.name}: {dur}s, планов {len(scenes)}, "
          f"средний план {report['editing']['avg_shot_sec']}s → {out}")
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("target")
    ap.add_argument("--transcribe", action="store_true")
    ap.add_argument("--threshold", type=float, default=27.0,
                    help="чувствительность поиска склеек (меньше = больше склеек)")
    a = ap.parse_args()
    t = Path(a.target)
    files = sorted(p for p in t.iterdir() if p.suffix.lower() in VIDEO_EXT) \
        if t.is_dir() else [t]
    if not files:
        sys.exit("Видео не найдены")
    for f in files:
        analyze(f, a.transcribe, a.threshold)


if __name__ == "__main__":
    main()
