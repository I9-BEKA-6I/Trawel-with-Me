#!/usr/bin/env python3
"""Сборка Reels из монтажного плана (JSON).

Использование:
    python3 tools/make_reel.py plans/my_reel.json

Пример плана — tools/plan_example.json. Поля:
{
  "output": "output/reel.mp4",
  "fit": "crop" | "blur",          # горизонталь → 9:16: обрезка по центру или размытый фон
  "color": "none|warm|cold|punchy|moody|clean_glass",
  "music": {"file": "music/track.mp3", "start": 0, "volume": 1.0},
  "original_audio": 0.0,            # громкость звука с камеры (0..1)
  "fade": 0.3,                      # затемнение в начале/конце (сек)
  "clips": [
    {"src": "raw/travel/a.mp4", "in": 3.2, "out": 5.0, "speed": 1.0,
     "text": "Текст на экране", "text_pos": "top|center|bottom",
     "crop_x": 0.5}               # 0..1 — где кадрировать по горизонтали
  ]
}
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

W, H, FPS = 1080, 1920, 30
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

COLOR = {
    "none": "",
    "warm": "eq=contrast=1.06:saturation=1.15:gamma=1.02,colorbalance=rm=0.06:bm=-0.06",
    "cold": "eq=contrast=1.05:saturation=1.05,colorbalance=rm=-0.05:bm=0.07",
    "punchy": "eq=contrast=1.15:saturation=1.3:brightness=0.01,unsharp=5:5:0.6",
    "moody": "eq=contrast=1.12:saturation=0.85:brightness=-0.03,"
             "colorbalance=rs=-0.04:bs=0.05:rh=0.05:bh=-0.03,vignette=PI/5",
    # для стекла: нейтральный баланс, читаемые блики и детали гравировки
    "clean_glass": "eq=contrast=1.1:saturation=0.95:gamma=0.97,unsharp=7:7:0.9",
}


def run(cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        sys.exit(f"ffmpeg error:\n{' '.join(cmd)}\n{r.stderr[-2000:]}")


def has_audio(src):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a",
                        "-show_entries", "stream=index", "-of", "csv=p=0", src],
                       capture_output=True, text=True)
    return bool(r.stdout.strip())


def clip_filter(c, plan, txtfile):
    speed = float(c.get("speed", 1.0))
    cx = float(c.get("crop_x", 0.5))
    color = COLOR.get(plan.get("color", "none"), plan.get("color", ""))
    if plan.get("fit", "crop") == "blur":
        v = (f"[0:v]setpts=PTS/{speed},split[a][b];"
             f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
             f"boxblur=30:3,eq=brightness=-0.08[bg];"
             f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease[fg];"
             f"[bg][fg]overlay=(W-w)/2:(H-h)/2")
    else:
        v = (f"[0:v]setpts=PTS/{speed},"
             f"scale={W}:{H}:force_original_aspect_ratio=increase,"
             f"crop={W}:{H}:(iw-{W})*{cx}:(ih-{H})/2")
    v += f",fps={FPS},setsar=1"
    if color:
        v += "," + color
    if txtfile:
        y = {"top": "h*0.14", "center": "(h-text_h)/2",
             "bottom": "h*0.78"}[c.get("text_pos", "top")]
        size = int(c.get("text_size", 64))
        v += (f",drawtext=fontfile={FONT}:textfile='{txtfile}':fontsize={size}"
              f":fontcolor=white:borderw=4:bordercolor=black@0.6"
              f":line_spacing=12:x=(w-text_w)/2:y={y}")
    v += ",format=yuv420p[v]"
    return v, speed


def render_clip(c, plan, i, tmp):
    dur_src = float(c["out"]) - float(c["in"])
    txtfile = None
    if c.get("text"):
        txtfile = tmp / f"t{i}.txt"
        txtfile.write_text(c["text"], encoding="utf-8")
    vf, speed = clip_filter(c, plan, txtfile)
    dur = dur_src / speed
    out = tmp / f"c{i:03d}.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error", "-ss", str(c["in"]), "-t", str(dur_src),
           "-i", c["src"]]
    if has_audio(c["src"]) and 0.5 <= speed <= 2.0:
        af = f"[0:a]atempo={speed},aresample=48000,aformat=channel_layouts=stereo[a]"
    else:
        cmd += ["-f", "lavfi", "-t", str(dur), "-i", "anullsrc=r=48000:cl=stereo"]
        af = "[1:a]anull[a]"
    cmd += ["-filter_complex", f"{vf};{af}", "-map", "[v]", "-map", "[a]",
            "-t", f"{dur:.3f}", "-c:v", "libx264", "-preset", "medium", "-crf", "16",
            "-c:a", "aac", "-b:a", "192k", str(out)]
    run(cmd)
    return out, dur


def main():
    plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = Path(plan.get("output", "output/reel.mp4"))
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="reel_"))
    try:
        parts, total = [], 0.0
        for i, c in enumerate(plan["clips"]):
            p, d = render_clip(c, plan, i, tmp)
            parts.append(p)
            total += d
            print(f"  клип {i+1}/{len(plan['clips'])}: {d:.2f}s")
        lst = tmp / "list.txt"
        lst.write_text("".join(f"file '{p}'\n" for p in parts))
        joined = tmp / "joined.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
             "-i", str(lst), "-c", "copy", str(joined)])

        fade = float(plan.get("fade", 0.3))
        orig = float(plan.get("original_audio", 0.0 if plan.get("music") else 1.0))
        vf = (f"fade=t=in:d={fade},fade=t=out:st={max(total - fade, 0):.2f}:d={fade}"
              if fade else "null")
        cmd = ["ffmpeg", "-y", "-v", "error", "-i", str(joined)]
        music = plan.get("music")
        if music:
            cmd += ["-ss", str(music.get("start", 0)), "-i", music["file"]]
            mv = float(music.get("volume", 1.0))
            af = (f"[0:a]volume={orig}[o];[1:a]volume={mv},"
                  f"afade=t=out:st={max(total - 1.0, 0):.2f}:d=1.0[m];"
                  f"[o][m]amix=inputs=2:duration=first:normalize=0,"
                  f"loudnorm=I=-14:TP=-1.5:LRA=11[a]")
        else:
            af = f"[0:a]volume={orig},loudnorm=I=-14:TP=-1.5:LRA=11[a]"
        cmd += ["-filter_complex", f"[0:v]{vf}[v];{af}", "-map", "[v]", "-map", "[a]",
                "-t", f"{total:.3f}", "-c:v", "libx264", "-preset", "slow",
                "-crf", "18", "-profile:v", "high", "-pix_fmt", "yuv420p",
                "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                "-movflags", "+faststart", str(out)]
        run(cmd)
        print(f"✓ Готово: {out} ({total:.1f}s, {W}x{H}, {FPS}fps)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
