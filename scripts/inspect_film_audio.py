#!/usr/bin/env python3
"""Compare decoded MP4 PCM with the intended stereo mix, in one-second windows."""
import argparse
from array import array
import json
import math
import subprocess
import sys

RATE=48000

def decode(path):
    raw=subprocess.check_output(["ffmpeg","-v","error","-i",str(path),"-map","0:a:0",
                                 "-ar",str(RATE),"-ac","2","-f","f32le","-"])
    data=array("f")
    data.frombytes(raw)
    if sys.byteorder!="little": data.byteswap()
    return data

def db(v):
    return round(20*math.log10(max(v,1e-10)),2)

def analyze(video,source):
    a,b=decode(video),decode(source)
    count=min(len(a),len(b))//2
    # Search small encoder delays on a sparse sample set, then refine by one sample.
    def corr(lag):
        aa=bb=ab=0.
        for i in range(4096,count-4096,113):
            x=a[2*(i+lag)]; y=b[2*i]
            aa+=x*x;bb+=y*y;ab+=x*y
        return ab/math.sqrt(max(aa*bb,1e-30))
    coarse=max(range(-1024,1025,16),key=corr)
    lag=max(range(coarse-15,coarse+16),key=corr)
    rows=[]
    channel_energy=[0.,0.]
    lr=0.;total=0;peak=0.;dot=aa=bb=0.
    for start in range(0,count,RATE):
        end=min(count,start+RATE)
        e=[0.,0.]; cross=0.; pk=0.
        for i in range(start,end):
            l,r=a[2*i],a[2*i+1]
            e[0]+=l*l;e[1]+=r*r;cross+=l*r
            pk=max(pk,abs(l),abs(r))
            if 0<=i+lag<count and i<count:
                for ch in (0,1):
                    x=a[2*(i+lag)+ch];y=b[2*i+ch]
                    dot+=x*y;aa+=x*x;bb+=y*y
        for ch in (0,1): channel_energy[ch]+=e[ch]
        lr+=cross;total+=end-start;peak=max(peak,pk)
        rows.append(dict(second=start/RATE,left_rms_db=db(math.sqrt(e[0]/(end-start))),
                         right_rms_db=db(math.sqrt(e[1]/(end-start))),peak_db=db(pk)))
    return dict(decoded_frames=count,source_frames=len(b)//2,decoded_seconds=len(a)/2/RATE,
                source_seconds=len(b)/2/RATE,lag_samples=lag,
                source_correlation=round(dot/math.sqrt(max(aa*bb,1e-30)),5),
                gain_ratio=round(dot/max(bb,1e-30),5),
                stereo_correlation=round(lr/math.sqrt(max(channel_energy[0]*channel_energy[1],1e-30)),5),
                channel_rms_db=[db(math.sqrt(e/total)) for e in channel_energy],
                peak_db=db(peak),seconds=rows)

if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("video");p.add_argument("source");p.add_argument("--out",required=True)
    args=p.parse_args()
    result=analyze(args.video,args.source)
    with open(args.out,"w",encoding="utf-8") as f: json.dump(result,f,indent=2);f.write("\n")
    print(json.dumps({k:v for k,v in result.items() if k!="seconds"},indent=2))
