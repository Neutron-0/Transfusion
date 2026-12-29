/* Beat-addressable V2 edit. The grid is 120 BPM, with cuts on half beats. */
function renderFrameV2(seconds,capture){
  prepare();
  const t=Math.min(35.999,Math.max(0,seconds));
  const c=document.querySelector("canvas"),g=c.getContext("2d");
  const red="#ff514b", pale="#ffe4d9", muted="#d19a91", dark="#10090c", dim="#9d393d";
  const clamp=x=>Math.max(0,Math.min(1,x)), smooth=x=>{x=clamp(x);return x*x*(3-2*x)};
  const cuts=[0,.75,2,3.5,4,5.5,7,8.5,10,11.5,13,14.5,15.5,17,18.5,19.5,
              21,22,23.5,25,26.5,28,29,30,31,32,33.5,34.5,36];
  const k=cuts.findIndex((v,i)=>i<cuts.length-1 && t>=v && t<cuts[i+1]);
  const u=t-cuts[k],dur=cuts[k+1]-cuts[k], p=smooth(u/dur);
  g.setTransform(c.width/960,0,0,c.height/540,0,0);
  const rect=(x,y,w,h,color)=>{g.fillStyle=color;g.fillRect(x,y,w,h)};
  const line=(x,y,X,Y,color=dim,w=1)=>{g.strokeStyle=color;g.lineWidth=w;g.beginPath();g.moveTo(x,y);g.lineTo(X,Y);g.stroke()};
  const txt=(s,x,y,size,color=pale,font="mono",align="left")=>{
    g.font=font==="mono"?size+'px Consolas, "Courier New", monospace':size+'px Georgia, "Times New Roman", serif';
    g.fillStyle=color;g.textAlign=align;g.fillText(s,x,y);g.textAlign="left";
  };
  const display=(s,x,y,z,col=red)=>{
    g.save();g.translate(x,y);g.scale(.86,1);g.shadowColor="#d72c2a";g.shadowBlur=7;
    txt(s,0,0,z,col,"serif");g.restore();
  };
  const code=(rows,x,y,size,focus=-1)=>{
    rows.forEach((s,i)=>txt(s,x,y+i*size*1.4,size,i===focus?red:pale));
  };
  const tag=(s,x,y)=>txt(s,x,y,14,muted);
  const title=(x,y,w)=>{
    const h=w*112/(WORDMARK.width+12);
    g.save();g.shadowColor="#ff4036";g.shadowBlur=12;
    g.save();g.translate(x,y);g.scale(w/(WORDMARK.width+12),h/112);g.translate(6,5);
    g.fillStyle=red;
    for(const v of WORDMARK.glyphs){g.save();g.translate(v.x,0);g.fill(new Path2D(v.path),"evenodd");g.restore()}
    g.restore();g.restore();
    for(let i=0;i<24;i++){
      g.save();g.globalAlpha=.30*(1-i/24);
      const off=Math.sin(i*.85+t*4.5)*(1+i*.30);
      g.drawImage(wordLayer,0,112-(i+1)*112/24,wordLayer.width,112/24,
                  x+off,y+h+2+i*3.1,w,3.2);
      g.restore();
    }
  };
  rect(0,0,960,540,dark);
  const glow=g.createRadialGradient(590+90*Math.sin(t*.7),260,0,480,270,560);
  glow.addColorStop(0,"#341117");glow.addColorStop(.5,"#1d0b10");glow.addColorStop(1,dark);
  g.fillStyle=glow;g.fillRect(0,0,960,540);
  // A cropped view of the actual generated function supplies texture during
  // technical passages. Its scan follows the same half-beat grid as the cut.
  if((t>=7 && t<21)||(t>=25 && t<32)){
    const rows=capture.blood_code.split("\n").slice(0,13);
    g.save();g.beginPath();g.rect(525,24,435,492);g.clip();
    g.globalAlpha=.13;
    const scroll=(t*19)%24;
    rows.forEach((row,j)=>txt(row,535,44+j*24-scroll,17,red));
    g.globalAlpha=.16;
    const scan=36+((t*2)%1)*450;
    line(530,scan,960,scan,red,1);
    g.restore();
  }
  // Small camera moves continue within each shot, with a different framing at each cut.
  g.save();g.translate(480+(k%2?1:-1)*9*p,270);const z=1+([5,8,16,18,25].includes(k)?.055:.028)*p;g.scale(z,z);g.translate(-480,-270);
  const py=capture.python_source.split("\n").slice(0,2);
  const blood=capture.blood_code.split("\n").slice(0,4);
  switch(k){
    case 0:
      tag("PYTHON / SOURCE",65,126);display("Source.",62,250,116);
      code(py,68,320,27);line(68,367,68+640*p,367,red,2);break;
    case 1:
      tag("SOURCE / EXPRESSION",150,150);display("x * x",155,355,190);
      line(70,365,70+780*p,365,red,2);break;
    case 2:
      tag("PYTHON",65,148);code(py,65,235,31,1);
      line(65,305,65+820*p,305,red,2);display("Translate.",420,395,72);break;
    case 3:
      display("Code in.",70,275,105);line(70,305,70+800*p,305,red,2);break;
    case 4:
      title(85,172,790);break;
    case 5:
      title(-40,120,1040);line(55,370,55+850*p,370,red,2);break;
    case 6:
      display("Translate.",65,115,77);tag("PYTHON / SOURCE",68,172);
      code(py,68,215,23);tag("BLOOD / GENERATED",400,307);
      code(blood,400,348,20,2);line(68,252,68+820*p,252,red,2);break;
    case 7:
      display("Blood.",65,150,103);tag("GENERATED FUNCTION",170,205);code(blood,170,250,30,2);
      line(170,420,170+700*p,420,red,2);break;
    case 8:
      display("Multiply.",65,180,87);code([blood[2]],220,302,38,0);
      line(70,315,70+820*p,315,red,2);break;
    case 9:
      tag("PORT / FUNCTION",65,115);code(blood,65,190,28,2);
      display("Blood.",510,435,95);break;
    case 10:
      display("Compile.",65,208,108);tag("BLOOD / RECORDED NATIVE BUILD",70,268);
      code(capture.build_ok.split("\n"),70,317,28,1);break;
    case 11:
      tag("BLOOD / NATIVE BUILD",250,150);code(capture.build_ok.split("\n"),250,230,34,1);
      line(250,310,250+620*p,310,red,2);break;
    case 12:
      display("Built.",210,270,150);txt("blood build --release main",220,344,24,muted);break;
    case 13:
      display("Verify.",65,120,92);tag("SAME INPUTS",70,172);
      ["0","1","3","-4"].forEach((s,i)=>txt(s,250+i*145,224,28));
      tag("PYTHON",70,285);tag("BLOOD",70,351);
      line(180,279,180+670*p,279,red,3);line(180,345,180+670*p,345,red,3);break;
    case 14:
      tag("SAMPLED COMPARISON",200,145);display("4 inputs.",195,265,122);
      txt(capture.initial_cmp.split("\n")[0],200,340,22);break;
    case 15:
      display("Matched.",170,235,128);txt("Sampled agreement only.",180,305,24,muted);
      line(180,339,180+680*p,339,red,2);break;
    case 16:
      rect(0,0,960,540,red);txt("Mismatch.",65,218,98,dark,"serif");
      txt("return (v_x + v_x)",70,300,29,dark);break;
    case 17:
      display("Mismatch.",65,125,86);tag("CONTROLLED CHANGE",70,176);
      code(["return (v_x * v_x)","return (v_x + v_x)"],70,230,27,1);
      line(180,339,180+680*p,339,red,2);break;
    case 18:
      tag("OBSERVED / INPUT 1",70,120);display("1",80,298,165,pale);
      display("≠",370,290,100,muted);display("2",560,298,165);
      tag("EXPECTED",85,350);tag("ACTUAL",565,350);break;
    case 19:
      display("Reduce.",65,140,92);tag("REPLAYABLE COUNTEREXAMPLE",70,197);
      txt(capture.mismatch_out.split("\n")[2].split(" · ")[0],70,277,28);
      display("1",680,360,155);tag("INPUT",710,399);break;
    case 20:
      tag("REDUCTION / RESULT",70,155);display("1 byte.",65,285,105);
      txt("1 byte → 1 byte",70,348,23,muted);break;
    case 21:
      tag("RESTORED EXPRESSION",70,155);code(["return (v_x * v_x)"],70,220,32,0);
      display("Repair.",470,395,105);break;
    case 22:
      tag("REBUILT / NATIVE CAPTURE",250,144);code(capture.build_fix.split("\n"),250,222,32,1);
      line(250,311,250+620*p,311,red,2);break;
    case 23:
      display("Recheck.",165,210,115);txt(capture.repaired_cmp.split("\n")[0],175,290,23);break;
    case 24:
      display("Matched.",210,270,140);tag("SAMPLED AGREEMENT ONLY",220,325);break;
    case 25:
      title(-30,135,1020);line(0,380,960,380,red,2);break;
    case 26:
      title(85,160,790);txt("Code in. Blood out.",480,362,29,pale,"serif","center");
      txt("Translate. Verify. Measure.",480,400,17,muted,"mono","center");break;
    case 27:
      title(85,160,790);txt("Code in. Blood out.",480,362,29,pale,"serif","center");
      txt("Translate. Verify. Measure.",480,400,17,muted,"mono","center");break;
  }
  g.restore();
  // A brief exposure accent follows selected musical downbeats.
  if([4,6,10,13,17,19,21,25,27].includes(k) && u<.13){
    g.save();g.globalAlpha=.38*(1-u/.13);line(0,532,960,532,red,3);g.restore();
  }
  if([4,6,10,13,16,19,21,25,27].includes(k) && u<.14){
    g.save();g.globalAlpha=.24*(1-u/.14);
    const x=960*smooth(u/.14);
    line(x,0,x,540,red,2);g.restore();
  }
  if(t>35.8){g.save();g.globalAlpha=smooth((t-35.8)/.2);rect(0,0,960,540,dark);g.restore()}
}
