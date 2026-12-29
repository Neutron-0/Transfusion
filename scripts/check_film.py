#!/usr/bin/env python3
"""Validate the current introduction, artwork, evidence and encoded audio."""
import json
from pathlib import Path
import re
import struct
import sys
import subprocess
import wave
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
ASSETS=ROOT/"docs/assets"

def require(condition,message):
    if not condition: raise SystemExit(message)

def webp_frames(path):
    data=path.read_bytes()
    require(data[:4]==b"RIFF" and data[8:12]==b"WEBP","Invalid WebP header")
    pos=12
    frames=0
    while pos+8<=len(data):
        tag=data[pos:pos+4]
        size=int.from_bytes(data[pos+4:pos+8],"little")
        if tag==b"ANMF": frames+=1
        pos+=8+size+(size%2)
    return frames

def main(v2=False):
    stem="transfusion-intro-v2" if v2 else "transfusion-intro"
    duration=36 if v2 else 58
    for name in ("logo.svg","logo-light.svg","logo-dark.svg","logo-mono.svg","favicon.svg","avatar.svg","social.svg"):
        ET.parse(ASSETS/name)
    for name in ("logo-2048.png","logo-dark-2048.png","avatar.png","social.png",
                 stem+"-poster.png",stem+"-thumbnail.png"):
        data=(ASSETS/name).read_bytes()
        require(data[:8]==b"\x89PNG\r\n\x1a\n" and len(data)>100,f"Invalid {name}")
        w,h=struct.unpack(">II",data[16:24])
        require(w>0 and h>0,f"Invalid dimensions {name}")
    frames=webp_frames(ASSETS/(stem+".webp"))
    require(frames>1,"Preview must be animated")
    for name in (("music","effects") if v2 else ("music","effects","mix")):
        with wave.open(str(ASSETS/("film-audio-v2" if v2 else "film-audio")/f"{name}.wav")) as f:
            require((f.getframerate(),f.getnchannels(),f.getnframes())==
                    (48000,2,48000*duration),f"Invalid {name} stem")
    evidence=json.loads((ASSETS/"film-vm-evidence.json").read_text(encoding="utf-8"))
    require("failed=0" in evidence["initial_vm"] and "failed=1" in evidence["mismatch_vm"]
            and "failed=0" in evidence["repaired_vm"],"Invalid VM evidence")
    film=str(ASSETS/(stem+".mp4"))
    meta=json.loads(subprocess.check_output(["ffprobe","-v","error","-show_streams","-show_format","-of","json",film]))
    video=next(s for s in meta["streams"] if s["codec_type"]=="video")
    audio=next(s for s in meta["streams"] if s["codec_type"]=="audio")
    require((video["codec_name"],video["width"],video["height"],video["r_frame_rate"])==
            ("h264",1920,1080,"30/1"),"Unexpected video format")
    require((audio["codec_name"],audio["sample_rate"],audio["channels"])==
            ("aac","48000",2),"Unexpected audio format")
    require(abs(float(meta["format"]["duration"])-duration)<.1,"Unexpected duration")
    subprocess.run(["ffmpeg","-v","error","-xerror","-i",film,"-f","null","-"],
                   check=True,stdout=subprocess.DEVNULL)
    result=subprocess.run(["ffmpeg","-hide_banner","-i",film,"-af","ebur128=peak=true",
                           "-f","null","-"],capture_output=True,text=True,check=True)
    summary=result.stderr.rsplit("Summary:",1)[-1]
    loudness=float(re.search(r"I:\s*(-?[\d.]+) LUFS",summary).group(1))
    peak=float(re.search(r"Peak:\s*(-?[\d.]+) dBFS",summary).group(1))
    require(-23<=loudness<=-13.5 and peak<=-1,f"Audio level out of range {loudness}, {peak}")
    if v2:
        from inspect_film_audio import analyze
        pcm=analyze(film,ASSETS/(stem+"-soundtrack.wav"))
        require(abs(pcm["decoded_seconds"]-duration)<.1 and abs(pcm["lag_samples"])<8,
                "Audio duration or synchronization mismatch")
        require(pcm["source_correlation"]>.995 and .98<pcm["gain_ratio"]<1.02,
                "Decoded audio differs from intended mix")
        require(all(max(r["left_rms_db"],r["right_rms_db"])>-45 for r in pcm["seconds"][:-1]),
                "Unexpected quiet section")
        require(all(x>-30 for x in pcm["channel_rms_db"]),"Quiet audio channel")
    print(f"Film {duration} s, 1920×1080 H.264 30 fps, AAC 48 kHz stereo; {loudness} LUFS, {peak} dBFS true peak")
    print(f"Full decode passed; {frames} animated WebP frames; SVG, PNG, stems and VM evidence valid")
if __name__=="__main__": main("--v2" in sys.argv)
