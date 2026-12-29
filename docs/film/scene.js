/* Frame-addressable original Transfusion film, on a 960 x 540 stage. */
const clamp=x=>Math.max(0,Math.min(1,x));
const ease=x=>{x=clamp(x);return x*x*(3-2*x)};
const ramp=(t,a,d=.7)=>ease((t-a)/d);
const P={black:"#10090c",red:"#ff514b",dim:"#a63d40",muted:"#d19a91",pale:"#ffe4d9"};
let grain,wordLayer;
function prepare(){
  if(grain)return;
  grain=document.createElement("canvas");grain.width=192;grain.height=108;
  const n=grain.getContext("2d"),im=n.createImageData(192,108);
  let seed=14231;
  for(let i=0;i<im.data.length;i+=4){
    seed=(seed*1664525+1013904223)>>>0;
    const v=seed>>>24;im.data.set([v,v,v,24],i);
  }
  n.putImageData(im,0,0);
  wordLayer=document.createElement("canvas");wordLayer.width=WORDMARK.width+12;wordLayer.height=112;
  const w=wordLayer.getContext("2d");w.translate(6,5);w.fillStyle=P.red;
  for(const v of WORDMARK.glyphs){w.save();w.translate(v.x,0);w.fill(new Path2D(v.path),"evenodd");w.restore()}
}
function renderFrame(seconds,capture){
  prepare();
  const c=document.querySelector("canvas"),g=c.getContext("2d");
  const t=Math.max(0,Math.min(57.999,seconds));
  g.setTransform(c.width/960,0,0,c.height/540,0,0);
  const rect=(x,y,w,h,col)=>{g.fillStyle=col;g.fillRect(x,y,w,h)};
  const line=(x,y,xx,yy,col=P.dim,w=1)=>{
    g.strokeStyle=col;g.lineWidth=w;g.beginPath();g.moveTo(x,y);g.lineTo(xx,yy);g.stroke();
  };
  const text=(s,x,y,size=20,col=P.pale,font="mono",align="left")=>{
    g.font=font==="mono"?size+'px Consolas, "Courier New", monospace':
      font==="sans"?size+'px Arial, sans-serif':size+'px Georgia, "Times New Roman", serif';
    g.textAlign=align;g.fillStyle=col;g.fillText(s,x,y);g.textAlign="left";
  };
  const display=(s,x,y,size=64,col=P.red)=>{
    g.save();g.translate(x,y);g.scale(.88,1);
    g.shadowColor="#ff352b";g.shadowBlur=12;text(s,0,0,size,col,"serif");g.restore();
  };
  const tag=(s,x,y)=>text(s,x,y,13,P.muted);
  const code=(lines,x,y,size=20,focus=-1,progress=1)=>{
    g.save();g.beginPath();g.rect(x-3,y-size-4,930,Math.max(0,(lines.length*size*1.43+8)*progress));g.clip();
    lines.forEach((s,i)=>text(s,x,y+i*size*1.43,size,i===focus?P.red:P.pale));g.restore();
  };
  const title=(x,y,w)=>{
    const h=w*112/(WORDMARK.width+12);
    g.save();g.shadowColor="#fc302a";g.shadowBlur=15;g.drawImage(wordLayer,x,y,w,h);g.restore();
    g.save();
    for(let i=0;i<24;i++){
      const off=Math.sin(i*.9+t*2.4)*(1+i*.38);
      g.globalAlpha=.31*(1-i/24);
      g.drawImage(wordLayer,0,112-(i+1)*112/24,wordLayer.width,112/24,x+off,y+h+2+i*2.2,w,2.3);
    }g.restore();
  };
  rect(0,0,960,540,P.black);
  const halo=g.createRadialGradient(640+70*Math.sin(t*.18),260,12,550,265,570);
  halo.addColorStop(0,"#351217");halo.addColorStop(.48,"#1c0b10");halo.addColorStop(1,"#10090c");
  g.fillStyle=halo;g.fillRect(0,0,960,540);
  const cuts=[0,5,10,18,25,32,39,45,51,58];
  const scene=cuts.findIndex((v,i)=>i<9 && t>=v && t<cuts[i+1]);
  const u=t-cuts[scene],dur=cuts[scene+1]-cuts[scene];
  g.save();
  const zoom=1+.065*ease(u/dur);
  const drift=(scene===2?18:scene===6?-14:0)*(ease(u/dur)-.5);
  g.translate(480+drift,270);g.scale(zoom,zoom);g.translate(-480,-270);
  if(scene===0){
    g.save();g.translate(-45*(1-ramp(u,0,3)),0);
    tag("PYTHON  /  SOURCE",85,145);display("Source.",80,253,110);
    code(capture.python_source.split("\n").slice(0,2),88,325,26,-1,ramp(u,.15,1.1));
    line(88,370,88+510*ramp(u,.7,2.6),370,P.red,1.5);g.restore();
  }else if(scene===1){
    title(95,180,770);line(110,312,110+740*ramp(u,.25,2),312,P.dim);
  }else if(scene===2){
    display("Translate.",67,114,76);tag("PYTHON",70,174);
    code(capture.python_source.split("\n").slice(0,2),70,210,22);
    tag("GENERATED BLOOD",410,302);
    code(capture.blood_code.split("\n").slice(0,4),410,341,20,2,ramp(u,1.4,2));
    const scan=70+820*ramp(u,.35,6);
    line(scan,228,scan,252,P.red,2);line(70,252,scan,252,P.dim);
  }else if(scene===3){
    display("Compile.",68,222,105);tag("BLOOD  /  NATIVE BUILD CAPTURE",73,277);
    code(capture.build_ok.split("\n"),73,317,29,1,ramp(u,.3,1.4));
    const p=ramp(u,1.2,4.3);
    line(72,394,880,394,P.dim);line(72,394,72+808*p,394,P.red,2);
    text("blood build --release main",72,438,20,P.muted);
  }else if(scene===4){
    display("Verify.",65,120,89);tag("SAME INPUTS",70,170);
    ["0","1","3","-4"].forEach((v,i)=>{
      const x=240+i*150,p=ramp(u,.4+i*.35,.7);
      text(v,x,199,23,P.pale);line(x,215,x,215+95*p,P.red,1.5);
    });
    tag("PYTHON",70,241);tag("BLOOD",70,309);
    const p=ramp(u,.2,3.4);
    line(180,235,180+680*p,235,P.red,2);line(180,304,180+680*p,304,P.red,2);
    text(capture.initial_cmp.split("\n")[0],70,389,23,P.pale);
    text("Sampled agreement only.",70,425,18,P.muted);
  }else if(scene===5){
    display("Mismatch.",67,125,82);tag("CONTROLLED CHANGE",70,179);
    code(["return (v_x * v_x)"],70,222,24);
    code(["return (v_x + v_x)"],70,270,24,0,ramp(u,.3,.8));
    line(70,302,70+800*ramp(u,.9,1.8),302,P.red,2);
    if(u>1.4){
      tag("OBSERVED",70,350);
      display("1",85,431,87,P.pale);text("expected",145,425,18,P.muted);
      display("≠",373,425,72,P.dim);
      display("2",550,431,87);text("actual",610,425,18,P.muted);
    }
  }else if(scene===6){
    display("Reduce.",67,130,88);tag("REPLAYABLE COUNTEREXAMPLE",70,190);
    text(capture.mismatch_out.split("\n")[2].split(" · ")[0],70,270,25,P.pale);
    line(70,301,70+560*ramp(u,.4,3.7),301,P.red,2);
    text("1 byte → 1 byte",70,345,21,P.muted);
    display("1",690,360,190);tag("INPUT",735,398);
  }else if(scene===7){
    display("Repair.",66,122,90);
    code(["return (v_x * v_x)"],70,194,25,0,ramp(u,.1,.8));
    tag("REBUILT",70,249);code(capture.build_fix.split("\n"),70,289,22,-1,ramp(u,.5,1.3));
    tag("RECHECKED",70,371);text(capture.repaired_cmp.split("\n")[0],70,410,23,P.pale);
  }else{
    title(95,170,770);
    g.save();g.globalAlpha=ramp(u,.45,1.1);
    text("Code in. Blood out.",480,356,28,P.pale,"serif","center");
    text("Translate. Verify. Measure.",480,393,16,P.muted,"mono","center");g.restore();
  }
  g.restore();
  g.save();g.globalAlpha=.16;g.fillStyle=g.createPattern(grain,"repeat");g.fillRect(0,0,960,540);g.restore();
  const entry=scene===0?1:ramp(u,0,.22);
  if(entry<1){g.globalAlpha=(1-entry)*.50;rect(0,0,960,540,P.black);g.globalAlpha=1}
  if(scene>0 && u<.42){
    const q=ease(u/.42), x=-120+1200*q;
    g.save();g.globalAlpha=.55*(1-q);
    line(x,0,x,540,P.red,1.5);
    const flare=g.createLinearGradient(x-65,0,x+10,0);
    flare.addColorStop(0,"transparent");flare.addColorStop(1,"#ff514b");
    g.fillStyle=flare;g.fillRect(x-65,0,75,540);g.restore();
  }
  if(t>57.3){g.globalAlpha=1-ramp(t,57.3,.7);rect(0,0,960,540,P.black);g.globalAlpha=1}
}
