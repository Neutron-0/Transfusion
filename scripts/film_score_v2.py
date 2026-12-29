"""Original sample-free, beat-synchronized V2 score and effects."""
from array import array
import math
from pathlib import Path
import random
import sys
import wave

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"docs/assets/film-audio-v2"
RATE=48000
SECONDS=36
N=RATE*SECONDS
BEAT=.5
TAU=math.tau

def bus(): return (array("f",[0])*N,array("f",[0])*N)
def hz(n): return 440*2**((n-69)/12)
def add(dst,start,duration,pan,fn):
    first=round(start*RATE)
    left,right=math.sqrt((1-pan)/2),math.sqrt((1+pan)/2)
    for i in range(max(0,min(round(duration*RATE),N-first))):
        v=fn(i/RATE,duration)
        dst[0][first+i]+=v*left
        dst[1][first+i]+=v*right

def kick(level):
    def sample(t,d):
        p=TAU*(47*t+95*(1-math.exp(-24*t))/24)
        env=min(1,t/.002)*math.exp(-7*t)*min(1,max(0,(d-t)/.04))
        return level*env*(math.sin(p)+.17*math.sin(2*p))
    return sample

def snare(level,seed):
    rng=random.Random(seed)
    low=0.
    def sample(t,d):
        nonlocal low
        raw=rng.uniform(-1,1)
        low=.72*low+.28*raw
        env=min(1,t/.002)*math.exp(-15*t)*min(1,max(0,(d-t)/.03))
        return level*env*(.8*(raw-low)+.32*math.sin(TAU*185*t))
    return sample

def hat(level,seed,decay=55):
    rng=random.Random(seed)
    prev=0.
    def sample(t,d):
        nonlocal prev
        raw=rng.uniform(-1,1)
        v=raw-prev;prev=raw
        return level*min(1,t/.0015)*math.exp(-decay*t)*v*min(1,max(0,(d-t)/.015))
    return sample

def bass(note,level):
    f=hz(note)
    def sample(t,d):
        p=TAU*f*t
        env=min(1,t/.008)*min(1,max(0,(d-t)/.06))*math.exp(-1.6*t)
        return level*env*(math.sin(p)+.35*math.sin(2*p)+.19*math.sin(3*p)+.09*math.sin(4*p))
    return sample

def lead(note,level):
    f=hz(note)
    def sample(t,d):
        p=TAU*f*t
        env=min(1,t/.006)*math.exp(-5*t)*min(1,max(0,(d-t)/.07))
        return level*env*(math.sin(p)+.32*math.sin(2*p)+.16*math.sin(3*p)+.08*math.sin(p*1.003))
    return sample

def bed(note,level):
    f=hz(note)
    def sample(t,d):
        p=TAU*f*t
        env=min(1,t/.15)*min(1,max(0,(d-t)/.3))
        return level*env*(.55*math.sin(p)+.28*math.sin(p*1.002)+.17*math.sin(2*p))
    return sample

def sweep(level,seed):
    rng=random.Random(seed)
    state=0.
    def sample(t,d):
        nonlocal state
        state=.92*state+.08*rng.uniform(-1,1)
        env=math.sin(math.pi*t/d)**2
        return level*env*(state+ .2*math.sin(TAU*(100*t+110*t*t)))
    return sample

def space(dst):
    src=(array("f",dst[0]),array("f",dst[1]))
    for ch in (0,1):
        for sec,level in ((.125,.10),(.25,.07),(.375,.045),(.5,.025)):
            off=round(sec*RATE)
            for i in range(off,N): dst[ch][i]+=src[1-ch][i-off]*level

def write(path,data,gain):
    with wave.open(str(path),"wb") as w:
        w.setparams((2,2,RATE,N,"NONE","not compressed"))
        for start in range(0,N,4096):
            pcm=array("h")
            for i in range(start,min(N,start+4096)):
                for ch in data:
                    pcm.append(round(max(-1,min(1,ch[i]*gain))*32767))
            if sys.byteorder!="little": pcm.byteswap()
            w.writeframesraw(pcm.tobytes())

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    music,fx=bus(),bus()
    # The composition is original. All edit boundaries are on this 120 BPM grid.
    chords=[(0,4,(38,45,53)),(4,3,(34,41,50)),(7,6,(38,45,60)),
            (13,4,(31,38,46)),(17,4,(38,45,53)),(21,4,(33,40,48)),
            (25,3,(34,41,50)),(28,4,(38,45,57)),(32,3,(38,45,62))]
    for t,d,notes in chords:
        for j,n in enumerate(notes):
            add(music,t,d,(-.62,0,.62)[j],bed(n,.035))
    motif=(62,65,69,60,62,57,65,69)
    for beat in range(69):
        t=beat*BEAT
        if t>=34.5: break
        breakdown=21<=t<24.5
        build=25<=t<28
        if not breakdown:
            add(music,t,.34,0,kick(.25 if beat%4==0 else .19))
            if beat%4 in (1,3) and not build:
                add(music,t,.25,.08,snare(.16,500+beat))
            if beat%4 in (0,2):
                root=38 if t<4 or 7<=t<13 or 17<=t<21 or t>=28 else 34 if t<7 or t>=25 else 31
                add(music,t+.03,.43,0,bass(root,.17))
            for sub in (0,.25):
                if build and beat%2 and sub==0: continue
                add(music,t+sub,.09,(-.58,.58)[int(sub>0)],hat(.048,800+beat*2+int(sub>0)))
        elif beat%4==0:
            add(music,t,.3,0,kick(.13))
        if not breakdown:
            for sub in (0,.25):
                if (beat+int(sub>0))%4==2: continue
                n=motif[(beat*2+int(sub>0))%len(motif)]
                add(music,t+sub,.24,(-.70,.70)[(beat+int(sub>0))%2],lead(n,.12 if t<13 else .14))
    for i,t in enumerate((0,4,7,13,17,21,25,28,32,34.5)):
        add(fx,t,.65,0,kick(.16 if t in (0,4,21,28,32,34.5) else .10))
        add(fx,t+.015,.25,(-.18,.18)[i%2],snare(.085,1600+i))
    for i,t in enumerate((3.5,6.5,12.5,16.5,20.5,24.5,27.5,31.5,34)):
        add(fx,t,.5,-.15,sweep(.24,2000+i))
    # A short descending dissonance marks the failed comparison.
    for t,n in ((21,58),(21.25,56),(21.5,53),(28,62),(28.25,65),(28.5,69),
                (32,62),(33,69),(34.5,62)):
        add(fx if t<22 else music,t,.8,.12,lead(n,.13))
    space(music)
    space(fx)
    # Stereo-linked peak compressor. The same envelope is applied to both stems.
    raw=tuple(array("f",(a+b for a,b in zip(music[ch],fx[ch]))) for ch in (0,1))
    raw_peak=max(max(abs(v) for v in ch) for ch in raw)
    threshold=raw_peak*.24
    release=math.exp(-1/(RATE*.07))
    env=0.
    for i in range(N):
        env=max(abs(raw[0][i]),abs(raw[1][i]),env*release)
        gain=(threshold+(env-threshold)/4)/env if env>threshold else 1.
        for ch in (0,1):
            music[ch][i]*=gain
            fx[ch][i]*=gain
            raw[ch][i]*=gain
    mix=raw
    peak=max(max(abs(v) for v in ch) for ch in mix)
    gain=.767/peak
    write(OUT/"music.wav",music,gain)
    write(OUT/"effects.wav",fx,gain)
    write(ROOT/"docs/assets/transfusion-intro-v2-soundtrack.wav",mix,gain)
    print(f"V2: {SECONDS}s, 120 BPM, stereo {RATE} Hz, sample peak {20*math.log10(.767):.2f} dBFS")

if __name__=="__main__": main()
