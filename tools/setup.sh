#!/usr/bin/env bash
# Установка инструментов для монтажа и анализа Reels
set -e
command -v ffmpeg >/dev/null || (apt-get update && apt-get install -y ffmpeg)
pip install -q opencv-python-headless scenedetect numpy pillow
# Whisper (субтитры/расшифровка речи) — тяжёлый, ставим отдельно
pip install -q openai-whisper || echo "whisper не установлен — субтитры будут недоступны"
echo "Готово"
