/* Frame-addressable V3. Coordinates are in a 960 × 540 camera space. */
function renderFrameV3(seconds, e) {
  prepare();
  const t=Math.max(0,Math.min(41.249,seconds)), beat=t*128/60;
  const edges=[0,8,16,24,32,40,48,54,62,68,76,82,88];
  const c=document.querySelector("canvas"), g=c.getContext("2d");
  const red="#ff514b", hot="#ff7460", pale="#ffe4d9", dim="#a63d40", muted="#d19a91", black="#10090c";
  const clamp=x=>Math.max(0,Math.min(1,x)), S=x=>{x=clamp(x);return x*x*(3-2*x)};
  const mix=(a,b,x)=>a+(b-a)*x;
  const rect=(x,y,w,h,col)=>{g.fillStyle=col;g.fillRect(x,y,w,h)};
  const stroke=(x,y,X,Y,col,w=1)=>{g.strokeStyle=col;g.lineWidth=w;g.beginPath();g.moveTo(x,y);g.lineTo(X,Y);g.stroke()};
  const text=(s,x,y,size,col=pale,serif=false,align="left")=>{
    g.font=serif ? size+'px Georgia, "Times New Roman", serif' : size+'px Consolas, "Courier New", monospace';
    g.fillStyle=col;g.textAlign=align;g.fillText(s,x,y);g.textAlign="left";
  };
  const display=(s,x,y,size,col=red)=>{
    g.save();g.translate(x,y);g.scale(.86,1);
    g.shadowColor="#f8392b";g.shadowBlur=22;text(s,0,0,size,col,true);g.restore();
  };
  const label=(s,x,y)=>text(s,x,y,15,muted);
  const code=(rows,x,y,size=25,focus=-1)=>{
    rows.forEach((s,i)=>text(s,x,y+i*size*1.45,size,i===focus?red:pale));
  };
  const py=e.source.split("\n").slice(0,2), blood=e.generated.split("\n").slice(0,4);
  const firstFailure=e.reduction.probes[0].output.match(/assertion_failed: (\d+) != (\d+)/);
  const camX=46*Math.sin(t*.32)+17*Math.sin(t*.71), camY=12*Math.sin(t*.27);
  const F=680;
  // Project a plane's local tangent onto the camera. Each layer has its own
  // depth and yaw. The shared camera runs continuously across every cut.
  function plane(x,y,z,yaw,roll,draw) {
    if(z<120)return;
    const X=x-camX,Y=y-camY, co=Math.cos(yaw),si=Math.sin(yaw);
    const sx=480+F*X/z, sy=270+F*Y/z;
    g.save();
    g.transform(F*(co*z-X*si)/(z*z),-F*Y*si/(z*z),0,F/z,sx,sy);
    g.rotate(roll);g.translate(-480,-270);draw();g.restore();
  }
  function hero(p,yaw,draw,offsetX=0,offsetY=0) {
    const z=835-175*p, sx=offsetX+mix(78,-70,S(p)), sy=offsetY+mix(17,-14,S(p));
    plane(camX+sx*z/F,camY+sy*z/F,z,yaw,0,draw);
  }
  function route(points, colour, width, progress=1) {
    const q=clamp(progress)*(points.length-1);
    g.save();g.strokeStyle=colour;g.lineWidth=width;g.lineCap="round";
    g.shadowColor=colour;g.shadowBlur=9;g.beginPath();
    g.moveTo(points[0][0],points[0][1]);
    for(let i=1;i<points.length;i++){
      if(q>=i)g.lineTo(...points[i]);
      else if(q>i-1){
        const a=points[i-1],b=points[i],f=q-(i-1);
        g.lineTo(mix(a[0],b[0],f),mix(a[1],b[1],f));break;
      } else break;
    }
    g.stroke();g.restore();
  }
  function fit(s,x,y,size,col,right=865) {
    g.font=size+'px Consolas, "Courier New", monospace';
    const z=Math.min(size,size*(right-x)/Math.max(1,g.measureText(s).width));
    text(s,x,y,z,col);
  }
  function translationField(scan) {
    const from=(py.join(" ")+" ").replace(/\s/g," ");
    const to=(blood.join(" ")+" ").replace(/\s/g," ");
    g.save();g.beginPath();g.rect(75,190,785,147);g.clip();
    g.font='18px Consolas, "Courier New", monospace';
    for(let row=0;row<8;row++){
      for(let col=0;col<68;col++){
        const x=80+col*12, y=207+row*18;
        const d=(scan-x)/55, target=d>0;
        const str=target?to:from;
        const ch=str[(col+row*17)%str.length];
        if(ch===" ")continue;
        const wave=Math.exp(-Math.abs(d)*1.7);
        g.globalAlpha=.31+.61*wave;
        g.fillStyle=wave>.35?hot:red;
        g.fillText(ch,x,y+Math.sin(row*1.9+beat*.8+col*.13)*wave*3);
      }
    }
    g.restore();
  }
  function word(x,y,w) {
    const h=w*112/(WORDMARK.width+12);
    g.save();g.shadowColor="#ff4036";g.shadowBlur=26;g.drawImage(wordLayer,x,y,w,h);g.restore();
    for(let i=0;i<32;i++){
      g.save();g.globalAlpha=.34*(1-i/32);
      const shift=Math.sin(i*.75+t*3.8)*(1+i*.36);
      g.drawImage(wordLayer,0,112-(i+1)*112/32,wordLayer.width,112/32,
                  x+shift,y+h+2+i*2.6,w,2.8);g.restore();
    }
  }
  g.setTransform(c.width/960,0,0,c.height/540,0,0);
  rect(0,0,960,540,black);
  const light=g.createRadialGradient(500+140*Math.sin(t*.26),245+35*Math.cos(t*.31),8,480,270,585);
  light.addColorStop(0,"#301015");light.addColorStop(.42,"#190b10");light.addColorStop(1,"#090608");
  g.fillStyle=light;g.fillRect(0,0,960,540);
  // Distant and near planes contain only captured source and generated text.
  const rows=[...blood,...py,...e.generated.split("\n").slice(8,13)];
  for(let j=0;j<14;j++){
    const side=j%2?1:-1;
    const phase=((j/14-t*.085)%1+1)%1;
    const z=210+phase*1650;
    const x=side*(390+(j%4)*105), y=(j%5-2)*94;
    g.save();g.globalAlpha=(.13+.15*(1-phase))*Math.sin(Math.PI*phase);
    plane(x,y,z,side*.22,side*.018,()=>{
      for(let r=0;r<4;r++)text(rows[(j+r)%rows.length],-80,218+r*23,17,red);
    });g.restore();
  }
  // A continuous illuminated baseline, projected through the same space.
  const baseY=420+54*Math.sin(t*.45);
  g.save();g.shadowColor=red;g.shadowBlur=12;
  const trace=g.createLinearGradient(0,0,960,0);
  trace.addColorStop(0,"rgba(166,61,64,0)");
  trace.addColorStop(.23,"#733039");trace.addColorStop(.7,"#a63d40");
  trace.addColorStop(1,"rgba(166,61,64,0)");
  stroke(-20,baseY+18,980,baseY-18,trace,1);
  g.restore();
  const cursor=((beat%8)/8)*1100-70;
  stroke(cursor-45,baseY+18-(cursor-45)*.0375,cursor+14,baseY+18-(cursor+14)*.0375,red,2);

  const b=t*128/60;
  for(let k=0;k<12;k++){
    const start=edges[k],end=edges[k+1], overlap=.48;
    if(b<start-overlap||b>end+overlap)continue;
    const p=clamp((b-start)/(end-start));
    const enter=k===0?1:S((b-start+overlap)/(2*overlap));
    const leave=k===11?1:1-S((b-end+overlap)/(2*overlap));
    if(enter*leave<=0)continue;
    g.save();
    // A traveling edge replaces the previous plane. At the mismatch the
    // cut is instantaneous, so the failed comparison lands on the beat.
    let left=0,right=960;
    if(k>0 && start!==48)left=960*(1-enter);
    if(k<11 && end!==48)right=960*leave;
    if((start===48 && b<48)||(end===48 && b>=48)){g.restore();continue}
    g.beginPath();g.rect(left,0,Math.max(0,right-left),540);g.clip();
    switch(k){
      case 0: hero(p,-.22,()=>{
        g.save();g.globalAlpha*=.22;display("x * x",460,402,220);g.restore();
        label("PYTHON  /  SOURCE",76,101);
        display("Change the language.",72,190,75);
        g.save();g.beginPath();g.rect(72,206,820*S((p-.12)/.55),100);g.clip();
        display("Keep the behavior?",72,271,75,pale);g.restore();
        code([py[1]],100,397,32,0);
        stroke(98,410,98+640*S(p),410,red,2);
      });break;
      case 1: hero(p,.32,()=>{
        label("SOURCE  /  square.py",145,114);
        const scan=145+650*S(p*1.3);
        code(py,145,210,36,1);
        g.save();g.beginPath();g.rect(145,160,scan-145,100);g.clip();
        code(py,145,210,36,1);g.restore();
        // The operator grows out of the selected source line.
        g.save();g.globalAlpha*=S((p-.12)/.55)*.88;
        g.translate(120*(1-S(p)),0);display("x * x",390,412,140);g.restore();
        stroke(145,230,scan,230,red,2);
      },-12,-8);break;
      case 2: hero(p,-.34,()=>{
        const scan=75+785*S(p);
        label("PYTHON",75,95);code(py,75,130,24,1);
        translationField(scan);
        label("BLOOD  /  GENERATED",75,370);
        code(blood,75,405,23,2);
        g.save();g.shadowBlur=28;g.shadowColor=red;stroke(scan,180,scan,342,hot,2);g.restore();
      });break;
      case 3: hero(p,.29,()=>{
        label("BLOOD  /  port_square",185,100);
        code(blood.slice(0,2),185,151,26);
        const q=S(p*1.2);
        g.save();g.translate(55*(1-q),0);display("(v_x * v_x)",155,324,130);g.restore();
        code(["}"],185,416,28);
        route([[155,345],[400,345],[490,338],[845,338]],red,2,q);
      },18,0);break;
      case 4: hero(p,-.27,()=>{
        label("BLOOD  /  VM EXECUTION",145,95);
        text("blood check",145,150,28,pale);
        if(p>.12)text(e.check,145,188,28,red);
        stroke(145,212,145+650*S(p*1.8),212,red,2);
        if(p>.28)text("blood test --engine vm",220,268,28,pale);
        if(p>.52)fit(e.initial_vm,220,311,20,red);
        g.save();g.globalAlpha*=S((p-.48)/.25);display("Executed.",415,430,86);g.restore();
      },-12,0);break;
      case 5: hero(p,.12,()=>{
        label("SAMPLED COMPARISON",125,87);
        text("INPUT",125,140,17,muted);
        e.samples.forEach((v,i)=>text(String(v.input),300+i*130,140,28,pale,false,"center"));
        label("PYTHON",125,228);label("BLOOD VM",125,328);
        for(let row=0;row<2;row++){
          const y=244+row*100, q=S(p*1.25-row*.05);
          const points=[[240,y],[300,y],[430,y],[560,y],[690,y],[805,y]];
          route(points,red,2,q);
          e.samples.forEach((v,i)=>{
            if(q>(i+.3)/4){
              const x=300+i*130;
              text(String(v.python_output),x,y-15,32,pale,false,"center");
              g.save();g.shadowColor=red;g.shadowBlur=12;g.fillStyle=red;
              g.beginPath();g.arc(x,y,3,0,Math.PI*2);g.fill();g.restore();
            }
          });
          if(q>0 && q<1){
            const x=240+565*q;
            g.save();g.shadowColor=hot;g.shadowBlur=15;g.fillStyle=hot;
            g.beginPath();g.arc(x,y,4,0,Math.PI*2);g.fill();g.restore();
          }
        }
        text("Sampled agreement only.",125,428,23,muted);
      });break;
      case 6: {
        const flash=1-S(p/.36);
        if(flash>0){g.save();g.globalAlpha*=.88*flash;rect(0,0,960,540,red);g.restore()}
        hero(p,-.13,()=>{
          display("Mismatch.",95,118,64,pale);
          label("CONTROLLED CHANGE  /  INPUT "+e.reduction.initial,95,150);
          display(firstFailure[1],105,323,170,pale);
          display("≠",410,302,130,muted);
          display(firstFailure[2],570,323,170,red);
          label("ACTUAL",165,365);label("EXPECTED",655,365);
          text("BLOOD VM  /  ASSERTION FAILED",95,430,21,muted);
        });break;
      }
      case 7: hero(p,.32,()=>{
        label("TRANSFUSION  /  REDUCE",105,90);
        code(["return (v_x * v_x)","return (v_x + v_x)"],105,148,26,1);
        display(String(e.reduction.initial),110,290,96,pale);
        display("→",355,282,76,muted);
        display(String(e.reduction.reduced),550,290,96,red);
        label("PROBE 0  /  PASSES",105,333);
        fit(e.reduction_probes[0].result,105,370,20,pale);
        route([[105,390],[300,390],[510,390],[650,372],[785,372]],red,2,S(p));
      });break;
      case 8: hero(p,-.32,()=>{
        label("REDUCED PROBE  /  INPUT",95,118);
        display("1",100,360,260);
        label("BLOOD VM",365,180);
        text(e.mismatch_vm.split("\n")[2].trim(),365,224,20,red);
        text("2 != 1",365,313,48,pale);
        stroke(365,339,365+460*S(p),339,red,2);
      });break;
      case 9: hero(p,.26,()=>{
        label("REPAIR  /  RESTORED EXPRESSION",155,112);
        g.save();g.beginPath();g.rect(145,140,740*S(p*2),65);g.clip();
        code(["return (v_x * v_x)"],155,184,34,0);g.restore();
        label("BLOOD VM  /  RECHECK",225,285);
        if(p>.38)fit(e.repaired_vm,225,327,21,pale);
        stroke(155,352,155+690*S(p),352,red,2);
      });break;
      case 10: hero(p,-.12,()=>{
        label("SAMPLED AGREEMENT",230,110);
        display("Verified.",220,249,125);
        fit(e.repaired_vm,150,308,20,pale);
        const gap=36*(1-S(p));
        route([[75,358],[260,358+gap],[470,358+gap],[660,358],[865,358]],red,2,S(p*1.5));
      });break;
      case 11: hero(p,0,()=>{
        const reveal=S(p/.42);
        g.save();g.beginPath();g.rect(64,130,835*reveal,220);g.clip();
        word(75,165,810);g.restore();
        g.save();g.globalAlpha*=S((p-.20)/.30);
        text("Code in. Blood out.",480,370,32,pale,true,"center");g.restore();
        g.save();g.globalAlpha*=S((p-.42)/.28);
        text("Translate. Verify. Measure.",480,408,18,muted,false,"center");g.restore();
      });break;
    }
    g.restore();
  }
  // A close source plane passes the camera at selected joins. Its motion
  // carries the code texture across the edit and reveals the next plane.
  for(const at of [8,16,24,32,40,54,62,68,76,82]){
    const q=(beat-at+.7)/1.4;
    if(q<=0||q>=1)continue;
    const z=mix(1100,150,q), side=at%16===0?-1:1;
    const x=side*mix(360,-460,q), y=side*mix(120,-90,q);
    g.save();g.globalAlpha=.29*Math.sin(Math.PI*q);
    plane(camX+x*z/F,camY+y*z/F,z,side*.38,side*.025,()=>{
      const fragment=at<16?py:blood;
      code(fragment,-80,210,38,2);
    });g.restore();
  }
  // Near-camera code runs along the top and bottom edges during the
  // transformation and investigation. The center stays clear for reading.
  for(const [start,finish,side] of [[4,15,1],[15,24,-1],[54,68,1],[68,76,-1]]){
    const q=(beat-start)/(finish-start);
    if(q<=0||q>=1)continue;
    const z=mix(950,270,q), x=mix(-530,480,q)*side;
    const y=side*mix(330,410,q);
    g.save();g.globalAlpha=.34*Math.sin(Math.PI*q);
    plane(camX+x*z/F,camY+y*z/F,z,side*.42,side*.035,()=>{
      text(blood[1],-110,270,31,red);
      text(blood[2],-110,312,31,red);
    });g.restore();
  }
  g.save();g.globalAlpha=.13;g.fillStyle=g.createPattern(grain,"repeat");g.fillRect(0,0,960,540);g.restore();
  if(t>40.95){g.save();g.globalAlpha=S((t-40.95)/.30);rect(0,0,960,540,black);g.restore()}
}
