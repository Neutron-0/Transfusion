#!/usr/bin/env python3
"""Validate required film assets, stream properties, decode integrity and audio level."""
import json
from pathlib import Path
import re
import subprocess
import wave
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def main():
    for name in ("transfusion-film.mp4", "transfusion-film-poster.png",
                 "transfusion-film-preview.webp", "social.png"):
        require((ASSETS/name).is_file() and (ASSETS/name).stat().st_size > 100, f"Missing {name}")
    for name in ("music", "effects", "mix"):
        with wave.open(str(ASSETS/"film-audio"/f"{name}.wav")) as f:
            require((f.getframerate(), f.getnchannels(), f.getnframes()) ==
                    (48000, 2, 48000*48), f"Invalid {name} stem")
    for folder in (ASSETS, ROOT/"docs/design"):
        for svg in folder.glob("*.svg"):
            ET.parse(svg)
    film = str(ASSETS/"transfusion-film.mp4")
    meta = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", film]))
    video = next(s for s in meta["streams"] if s["codec_type"] == "video")
    audio = next(s for s in meta["streams"] if s["codec_type"] == "audio")
    require((video["codec_name"], video["width"], video["height"], video["r_frame_rate"]) ==
            ("h264", 1920, 1080, "30/1"), "Unexpected video format")
    require((audio["codec_name"], audio["sample_rate"], audio["channels"]) ==
            ("aac", "48000", 2), "Unexpected audio format")
    require(abs(float(meta["format"]["duration"])-48) < .1, "Unexpected duration")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", film, "-f", "null", "-"],
                   check=True, stdout=subprocess.DEVNULL)
    result = subprocess.run(["ffmpeg", "-hide_banner", "-i", film, "-af", "ebur128=peak=true",
                             "-f", "null", "-"], capture_output=True, text=True, check=True)
    summary = result.stderr.rsplit("Summary:", 1)[-1]
    loudness = float(re.search(r"I:\s*(-?[\d.]+) LUFS", summary).group(1))
    peak = float(re.search(r"Peak:\s*(-?[\d.]+) dBFS", summary).group(1))
    require(-23 <= loudness <= -14 and peak <= -1, f"Audio level out of range: {loudness}, {peak}")
    print(f"Film: 48 s, 1920×1080 H.264 30 fps, AAC 48 kHz stereo; {loudness} LUFS, {peak} dBFS true peak")


if __name__ == "__main__":
    main()
