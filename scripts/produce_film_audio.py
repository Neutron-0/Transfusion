#!/usr/bin/env python3
"""Render original, sample-free Transfusion music and effects to stereo stems."""
from array import array
import math
from pathlib import Path
import random
import sys
import wave

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"docs/assets/film-audio"
RATE=48000
SECONDS=58
N=RATE*SECONDS
TAU=math.tau

def bus():
    return (array("f",[0])*N,array("f",[0])*N)

def voice(dst,start,duration,pan,fn):
    first=int(start*RATE)
    count=min(int(duration*RATE),N-first)
    left,right=math.sqrt((1-pan)/2),math.sqrt((1+pan)/2)
    for i in range(max(0,count)):
        v=fn(i/RATE,duration)
        dst[0][first+i]+=v*left
        dst[1][first+i]+=v*right

def hz(n):
    return 440*2**((n-69)/12)

def pad(n,level):
    f=hz(n)
    def sample(t,d):
        env=min(1,t/.55)*min(1,max(0,(d-t)/.9))
        phase=TAU*f*t
        return level*env*(.60*math.sin(phase)+.23*math.sin(phase*1.0018)+
                         .12*math.sin(phase*2)+.05*math.sin(phase*3))
    return sample

def pluck(n,level):
    f=hz(n)
    def sample(t,d):
        env=min(1,t/.008)*math.exp(-3.4*t)*min(1,max(0,(d-t)/.1))
        p=TAU*f*t
        return level*env*(math.sin(p)+.28*math.sin(2*p)+.11*math.sin(3*p))
    return sample

def bass(level):
    def sample(t,d):
        p=TAU*(48*t+30*(1-math.exp(-18*t))/18)
        env=min(1,t/.012)*math.exp(-3.2*t)*min(1,max(0,(d-t)/.12))
        return level*env*(math.sin(p)+.22*math.sin(2*p))
    return sample

def noise(level,seed,decay):
    rng=random.Random(seed)
    state=0.
    def sample(t,d):
        nonlocal state
        raw=rng.uniform(-1,1)
        state=.82*state+.18*raw
        env=min(1,t/.007)*math.exp(-decay*t)*min(1,max(0,(d-t)/.06))
        return level*env*(raw-state)
    return sample

def rise(level):
    rng=random.Random(48)
    state=0.
    def sample(t,d):
        nonlocal state
        state=.93*state+.07*rng.uniform(-1,1)
        env=math.sin(math.pi*t/d)**2
        return level*env*(state+ .16*math.sin(TAU*(110*t+65*t*t)))
    return sample

def delay(dst):
    # Cross-channel early reflections, with fixed delays for reproducibility.
    original=(array("f",dst[0]),array("f",dst[1]))
    for ch in range(2):
        for seconds,gain in ((.073,.12),(.127,.09),(.213,.065),(.347,.045),(.51,.025)):
            offset=int(seconds*RATE)
            src=original[1-ch]
            out=dst[ch]
            for i in range(offset,N):
                out[i]+=src[i-offset]*gain

def write(path,data,gain):
    with wave.open(str(path),"wb") as f:
        f.setparams((2,2,RATE,N,"NONE","not compressed"))
        for start in range(0,N,4096):
            pcm=array("h")
            for i in range(start,min(N,start+4096)):
                for ch in data:
                    pcm.append(round(max(-1,min(1,ch[i]*gain))*32767))
            if sys.byteorder!="little": pcm.byteswap()
            f.writeframesraw(pcm.tobytes())

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    music,effects=bus(),bus()
    # D minor, B-flat major, G minor and A suspended. The harmony opens at repair.
    chords=[(0,5,(38,45,53,57)),(5,5,(34,41,50,57)),
            (10,8,(38,45,53,60)),(18,7,(31,38,46,53)),
            (25,7,(38,45,53,57)),(32,7,(33,40,46,52)),
            (39,6,(34,41,50,55)),(45,6,(38,45,53,57)),
            (51,6.6,(38,45,57,62))]
    for start,d,notes in chords:
        for j,n in enumerate(notes):
            voice(music,start,d,(-.55,-.18,.22,.55)[j],pad(n,.028 if j else .038))
    # A composed pulse, with rests through the mismatch and reduction.
    beat=60/92
    motif=(62,57,65,60,62,69,65,57)
    for start,end in ((5.3,31.5),(45.2,54.5)):
        i=0
        while start+i*beat/2<end:
            t=start+i*beat/2
            if i%8 not in (3,6):
                voice(music,t,.65,(-.38,.28,.08)[i%3],pluck(motif[i%8],.035))
            if i%4==0:
                voice(music,t,.72,0,bass(.065))
            if i%4==2:
                voice(music,t,.18,(-.28,.28)[i%2],noise(.025,1000+i,35))
            i+=1
    for t,n in ((32,58),(34,56),(36.5,52),(39,53),(42,57),(45,62),
                (46,65),(47.3,69),(49,65),(51,62),(52.1,69),(53.4,74)):
        voice(music,t,1.6,.12,pluck(n,.045))
    for t in (4.4,9.4,17.4,24.4,31.4,38.4,44.4,50.4):
        voice(effects,t,.6,-.15,rise(.10))
    for j,t in enumerate((5,10,18,25,32,39,45,51)):
        voice(effects,t,1.1,0,bass(.09 if t in (5,32,51) else .055))
        voice(effects,t+.08,.16,(-.3,.3)[j%2],noise(.035,80+j,40))
    for j,t in enumerate((10.6,11.4,12.3,13.2,14.1,15,15.9,18.8,20.2,25.6,26.4,27.2,28,29)):
        voice(effects,t,.10,(-.3,.3)[j%2],noise(.016,200+j,65))
    voice(effects,32.15,.34,0,noise(.07,804,15))
    voice(effects,54,2.8,0,pluck(62,.045))
    delay(music)
    delay(effects)
    mixed=tuple(array("f",(a+b for a,b in zip(music[ch],effects[ch]))) for ch in range(2))
    peak=max(max(abs(x) for x in ch) for ch in mixed)
    gain=.72/peak
    for name,data in (("music",music),("effects",effects),("mix",mixed)):
        write(OUT/f"{name}.wav",data,gain)
    print(f"{SECONDS} s, 48 kHz stereo; sample peak {20*math.log10(peak*gain):.2f} dBFS")
if __name__=="__main__":
    if "--v2" in sys.argv:
        from film_score_v2 import main as render_v2
        render_v2()
    else:
        main()
