/* Deterministic, frame-addressable Transfusion film. Coordinates use a 960 × 540 stage. */
const C = {paper:"#f4f1e9", ink:"#202328", red:"#a51e38", dim:"#565d65", rule:"#c9c6be", dark:"#292d33", pale:"#d94a63", white:"#ffffff"};
const clamp = x => Math.max(0, Math.min(1,x));
const ease = x => {x=clamp(x); return x*x*(3-2*x)};
const enter = (t,start,d=.7) => ease((t-start)/d);
function renderFrame(seconds, capture) {
  const c=document.querySelector("canvas"), g=c.getContext("2d");
  g.setTransform(c.width/960,0,0,c.height/540,0,0);
  const rect=(x,y,w,h,col)=>{g.fillStyle=col;g.fillRect(x,y,w,h)};
  const line=(x,y,xx,yy,col=C.rule,w=1)=>{g.strokeStyle=col;g.lineWidth=w;g.beginPath();g.moveTo(x,y);g.lineTo(xx,yy);g.stroke()};
  const txt=(s,x,y,size=18,col=C.ink,weight=400,mono=false)=>{
    g.font=`${weight} ${size}px ${mono?"Consolas, monospace":"Arial, sans-serif"}`;
    g.fillStyle=col;g.fillText(s,x,y);
  };
  const mark=(x,y,z,a,b)=>{
    g.save();g.translate(x,y);g.scale(z/64,z/64);
    const shape=(p,col)=>{g.fillStyle=col;g.fill(new Path2D(p))};
    shape("M4 12h38v9H13v23h19v9H4z",a);
    shape("M32 12h28v40H22v-9h29V21H32z",b);
    shape("M23 27h18v9H23z",a);g.restore();
  };
  const label=(s,x,y,col=C.dim)=>txt(s,x,y,13,col,500,true);
  const code=(lines,x,y,size=19,col=C.ink,accent=-1,progress=1)=>{
    g.save();g.beginPath();g.rect(x-4,y-size-5,720,Math.max(0,(lines.length*size*1.5+10)*progress));g.clip();
    lines.forEach((s,i)=>txt(s,x,y+i*size*1.5,size,i===accent?C.red:col,400,true));g.restore();
  };
  let t=Math.min(47.999,Math.max(0,seconds));
  const dark=t<6 || (t>=22 && t<35) || t>=42;
  const bg=dark?C.ink:C.paper, fg=dark?C.paper:C.ink, dim=dark?C.rule:C.dim, accent=dark?C.pale:C.red;
  rect(0,0,960,540,bg);
  // A quiet registration grid anchors every scene to the same coordinates.
  line(48,58,912,58,dark?C.dim:C.rule);
  label("TRANSFUSION  /  FIELD STUDY 01",48,37,dim);
  label("CODE IN. BLOOD OUT.",734,37,dim);
  line(48,490,912,490,dark?C.dim:C.rule);
  label("TRANSLATE  /  VERIFY  /  MEASURE",48,517,dim);
  const scene=t<6?0:t<14?1:t<22?2:t<29?3:t<35?4:t<42?5:6;
  label(`0${scene+1} / 07`,844,517,dim);
  if(scene===0){
    const p=enter(t,.15,1.3);
    g.save();g.translate(0,12*(1-p));g.globalAlpha=p;
    txt("Same code.",70,172,55,fg,700);
    txt("Same behaviour?",70,235,55,fg,700);
    g.restore();
    label("SOURCE EXPRESSION",72,318,dim);
    txt("x * x",72,374,35,fg,400,true);
    const q=enter(t,1.1,3.5);
    line(260,360,260+q*360,360,accent,2);
    rect(612+q*85,344,3,32,accent);
    label("CHECK THE RESULT",690,318,dim);
    txt("?",690,374,35,accent,400,true);
  } else if(scene===1){
    const u=t-6, p=enter(u,.3,1.5), q=enter(u,2.5,2);
    txt("Translate into editable Blood.",48,112,34,fg,700);
    label("01 / PYTHON",48,161);
    code(capture.python_source.split("\n").slice(0,2),48,202,18,fg,-1,p);
    line(48,263,912,263,C.rule);
    const x=48+q*414;
    rect(x,261,Math.max(2,450*q),3,accent);
    label("02 / GENERATED PORT",48,306,accent);
    code(capture.blood_code.split("\n").slice(0,4),48,344,18,fg,2,enter(u,2,1.8));
    label("TRANSLATION IS STATIC",650,346);
    txt("1 / 1",650,390,34,accent,700);
    txt("function emitted",650,418,16,dim);
    // The moving registration rule follows the source-to-port handoff.
    rect(48+864*clamp((u-4)/4),260,3,8,accent);
  } else if(scene===2){
    const u=t-14;
    txt("Build. Run. Compare.",48,112,36,fg,700);
    label("BLOOD COMPILER",48,158);
    code(capture.build_ok.split("\n"),48,198,19,fg,-1,enter(u,.3,1.2));
    line(48,252,912,252,C.rule);
    label("SAME INPUTS",48,293);
    label("PYTHON",48,336); label("BLOOD",48,396);
    const p=enter(u,1.5,3);
    line(160,330,160+500*p,330,accent,2);
    line(160,390,160+500*p,390,accent,2);
    for(let i=0;i<4;i++){
      let x=200+i*130;
      if(p>(x-160)/500){
        rect(x,325,8,10,accent);rect(x,385,8,10,accent);
        label(["0","1","3","-4"][i],x-3,359);
        line(x+4,341,x+4,372,C.rule);
      }
    }
    if(u>4.4) txt(capture.initial_cmp.split("\n")[0],48,451,18,fg,600);
  } else if(scene===3){
    const u=t-22;
    txt("Introduce a defect.",48,113,36,fg,700);
    label("CONTROLLED MUTATION",48,163,dim);
    txt("return (v_x * v_x)",48,210,24,dim,400,true);
    line(48,235,48+864*enter(u,.3,1.4),235,C.dim);
    txt("return (v_x + v_x)",48,286,24,accent,600,true);
    const focus=enter(u,.8,1);
    rect(236,294,20*focus,3,accent);
    if(u>2){
      const p=enter(u,2,1);
      rect(48,328,864*p,2,accent);
      label("OBSERVED MISMATCH",48,364,accent);
      txt(capture.mismatch_out.split("\n")[1],48,414,36,fg,700);
    }
  } else if(scene===4){
    txt("Reduce to the failure.",48,113,36,fg,700);
    label("REPLAYABLE COUNTEREXAMPLE",48,164,accent);
    const p=enter(t-29,.5,1.6);
    txt("1",48,265,76,fg,700);
    line(130,242,130+520*p,242,accent,2);
    txt("1",690,232,34,fg,700);txt("2",790,232,34,accent,700);
    label("EXPECTED",690,264,dim);label("ACTUAL",790,264,dim);
    txt(capture.mismatch_out.split("\n")[2].split(" · ")[0],48,350,20,dim,400,true);
    txt("The mismatch is saved for replay.",48,413,21,fg);
  } else if(scene===5){
    txt("Repair and verify again.",48,113,36,fg,700);
    label("RESTORED EXPRESSION",48,163);
    txt("return (v_x * v_x)",48,209,24,fg,600,true);
    line(48,244,48+864*enter(t-35,.5,1.4),244,accent,2);
    label("REBUILT",48,293);
    code(capture.build_fix.split("\n"),48,331,18,fg,-1,enter(t-35,.7,1));
    if(t>38) {
      label("RECHECKED",48,417,accent);
      txt(capture.repaired_cmp.split("\n")[0],48,453,19,fg,600);
    }
    rect(48+864*clamp((t-39)/3),240,3,8,accent);
  } else {
    const p=enter(t-42,.2,1.2);
    g.save();g.translate(0,10*(1-p));g.globalAlpha=p;
    g.save();g.beginPath();g.rect(68,120,600*p+2,120);g.clip();
    mark(70,132,112,fg,accent);
    txt("TRANSFUSION",205,216,55,fg,700);g.restore();
    line(72,260,888,260,C.dim);
    txt("Code in. Blood out.",72,327,34,fg,700);
    txt("Translate. Verify. Measure.",72,369,21,dim);
    g.restore();
    const q=enter(t-42,1.2,2);
    rect(72,404,200*q,3,accent);
  }
  // A brief registration shutter joins cuts while preserving the shared stage.
  const boundaries=[6,14,22,29,35,42];
  for(const cut of boundaries){
    const d=t-cut;
    if(d>=0 && d<.28) rect(48,488,864*(1-ease(d/.28)),2,accent);
  }
}
