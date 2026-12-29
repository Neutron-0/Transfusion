#!/usr/bin/env python3
"""Build a local-only comparison sheet from a user-supplied reference video."""
import argparse
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

PAIRS=((12,4.5),(112,9),(98,14),(130,18),(156,22.5),(178,33.7))
V3_PAIRS=((12,1.8),(112,9.4),(95,13.1),(130,20.7),(156,23.3),(178,40))
V31_PAIRS=((12,1.8),(112,9.4),(95,13.1),(130,20.7),(156,23.3),(178,40))
ROOT=Path(__file__).resolve().parents[1]

def run(args):
    subprocess.run(["ffmpeg","-hide_banner","-loglevel","error","-y",*map(str,args)],check=True)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--reference",type=Path,required=True,help="Authorized local reference video")
    p.add_argument("--film",type=Path,default=ROOT/"docs/assets/transfusion-intro-v2.mp4")
    p.add_argument("--v3",action="store_true",help="Use V3 comparison times and default film")
    p.add_argument("--v31",action="store_true",help="Use V3.1 comparison times and default film")
    p.add_argument("--out",type=Path,required=True,help="Local output outside the repository")
    args=p.parse_args()
    out=args.out.resolve()
    if out.is_relative_to(ROOT):
        raise SystemExit("Keep reference frames outside the repository.")
    out.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix="tf-compare-",dir=out.parent) as tmp:
        frames=[]
        pairs=V31_PAIRS if args.v31 else V3_PAIRS if args.v3 else PAIRS
        film=ROOT/"docs/assets/transfusion-intro-v3.mp4" if args.v3 and args.film==ROOT/"docs/assets/transfusion-intro-v2.mp4" else args.film
        if args.v31 and args.film==ROOT/"docs/assets/transfusion-intro-v2.mp4":
            film=ROOT/"docs/assets/transfusion-intro-v3.1.mp4"
        for i,(a,b) in enumerate(pairs):
            dest=Path(tmp)/f"pair-{i}.png"
            run(["-ss",a,"-i",args.reference,"-ss",b,"-i",film,
                 "-filter_complex","[0:v]scale=640:360[a];[1:v]scale=640:360[b];[a][b]hstack=inputs=2",
                 "-frames:v","1",dest])
            frames.extend(["-i",dest])
        inputs="".join(f"[{i}:v]" for i in range(len(pairs)))
        run([*frames,"-filter_complex",inputs+f"vstack=inputs={len(pairs)}","-frames:v","1",out])
    print(f"Reference left, Transfusion right. Time pairs in seconds: {pairs}")

if __name__=="__main__": main()
