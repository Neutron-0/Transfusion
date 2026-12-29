#!/usr/bin/env python3
"""Validate V3.1's complete video, decoded mix, preview and evidence."""
import json
from pathlib import Path
import re
import subprocess
import wave

from check_film import require, webp_frames
from inspect_film_audio import analyze
from film_timeline_v31 import build

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs/assets"
STEM = "transfusion-intro-v3.1"


def main():
    timeline = json.loads((ROOT / "docs/film/sync-v31.json").read_text(encoding="utf-8"))
    require(timeline == build(), "Regenerate the shared timeline")
    require(all(a["at"] < b["at"] for a,b in zip(timeline["shots"], timeline["shots"][1:])),
            "Scene boundaries must be ordered")
    film = ASSETS / (STEM + ".mp4")
    meta = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(film)]))
    video = next(s for s in meta["streams"] if s["codec_type"] == "video")
    audio = next(s for s in meta["streams"] if s["codec_type"] == "audio")
    require((video["codec_name"], video["width"], video["height"], video["r_frame_rate"],
             video["nb_frames"]) == ("h264", 1920, 1080, "24/1", "990"), "Unexpected video")
    require((audio["codec_name"], audio["profile"], audio["sample_rate"], audio["channels"]) ==
            ("aac", "LC", "48000", 2), "Unexpected audio")
    require(abs(float(meta["format"]["duration"]) - 41.25) < .05, "Unexpected duration")
    subprocess.run(["ffmpeg", "-v", "error", "-xerror", "-i", str(film), "-f", "null", "-"],
                   check=True, stdout=subprocess.DEVNULL)
    frames = webp_frames(ASSETS / (STEM + ".webp"))
    require(frames > 20, "Preview is not animated")
    for path in (ASSETS / (STEM + "-soundtrack.wav"),
                 ASSETS / "film-audio-v31/music.wav", ASSETS / "film-audio-v31/effects.wav"):
        with wave.open(str(path)) as f:
            require((f.getnchannels(), f.getframerate(), f.getnframes()) ==
                    (2, 48000, 1980000), f"Invalid audio: {path}")
    pcm = analyze(film, ASSETS / (STEM + "-soundtrack.wav"))
    require(abs(pcm["lag_samples"]) < 8 and pcm["source_correlation"] > .995
            and .98 < pcm["gain_ratio"] < 1.02, "Encoded audio differs from mix")
    require(min(pcm["channel_rms_db"]) > -30, "Quiet audio channel")
    require(all(max(s["left_rms_db"], s["right_rms_db"]) > -45 for s in pcm["seconds"][:-1]),
            "Unexpected quiet section")
    p = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(film), "-af", "ebur128=peak=true",
                        "-f", "null", "-"], capture_output=True, text=True, check=True)
    summary = p.stderr.rsplit("Summary:", 1)[-1]
    loud = float(re.search(r"I:\s*(-?[\d.]+) LUFS", summary).group(1))
    peak = float(re.search(r"Peak:\s*(-?[\d.]+) dBFS", summary).group(1))
    require(-17 <= loud <= -12 and peak <= -1, "Audio level out of range")
    silence = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(film), "-af",
                              "silencedetect=noise=-45dB:d=0.3", "-f", "null", "-"],
                             capture_output=True, text=True, check=True)
    require("silence_start:" not in silence.stderr, "Unexpected silence in encoded audio")
    e = json.loads((ASSETS / "film-v3-vm-evidence.json").read_text(encoding="utf-8"))
    require(e["reduction"]["reduced"] == 1 and e["reduction"]["probes"][0]["failed"]
            and not e["reduction"]["probes"][1]["failed"]
            and "failed=0" in e["repaired_vm"], "Invalid demonstration evidence")
    print(f"41.25 s, 1920×1080 H.264 24 fps, AAC-LC stereo 48 kHz, {frames} WebP frames")
    print(f"{loud:.1f} LUFS, {peak:.1f} dBFS true peak; PCM correlation {pcm['source_correlation']}, "
          f"lag {pcm['lag_samples']} samples, gain {pcm['gain_ratio']}")
    print("Full decode, audio continuity and demonstration evidence passed")


if __name__ == "__main__":
    main()
