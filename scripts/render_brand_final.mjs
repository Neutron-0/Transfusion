#!/usr/bin/env node
// Rasterize the editable social artwork and build a visual review board.
import {spawn} from "node:child_process";
import {mkdtemp,readFile,writeFile,rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join,resolve} from "node:path";
import {once} from "node:events";
const profile=await mkdtemp(join(tmpdir(),"tf-brand-"));
const edge=process.env.TRANSFUSION_BROWSER || "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe";
const browser=spawn(edge,["--headless","--disable-gpu","--no-first-run","--remote-debugging-port=0",
  "--user-data-dir="+profile,"about:blank"],{stdio:"ignore"});
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
let ws;
try {
  let port;
  for(let i=0;i<150;i++){
    try {port=(await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0];break}
    catch {await sleep(200)}
  }
  if(!port)throw Error("Browser startup failed");
  const pages=await (await fetch("http://127.0.0.1:"+port+"/json/list")).json();
  ws=new WebSocket(pages.find(p=>p.type==="page").webSocketDebuggerUrl);
  await once(ws,"open");
  let id=0;const pending=new Map();
  ws.addEventListener("message",e=>{
    const msg=JSON.parse(e.data), p=pending.get(msg.id);
    if(p){pending.delete(msg.id);msg.error?p.reject(Error(msg.error.message)):p.resolve(msg.result)}
  });
  const send=(method,params)=>new Promise((resolve,reject)=>{
    const n=++id;pending.set(n,{resolve,reject});ws.send(JSON.stringify({id:n,method,params}));
  });
  const evaluate=async expression=>{
    const r=await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
    if(r.exceptionDetails)throw Error(JSON.stringify(r.exceptionDetails));
    return r.result.value;
  };
  async function uri(path){
    const mime=path.endsWith(".svg")?"image/svg+xml":path.endsWith(".jpg")?"image/jpeg":"image/png";
    return "data:"+mime+";base64,"+(await readFile(resolve(path))).toString("base64");
  }
  async function render(path,w,h){
    const data=await uri(path);
    return evaluate(`(async()=>{const im=new Image();im.src=${JSON.stringify(data)};await im.decode();
      const c=document.createElement('canvas');c.width=${w};c.height=${h};
      c.getContext('2d').drawImage(im,0,0,${w},${h});return c.toDataURL('image/png').split(',')[1]})()`);
  }
  await writeFile("docs/assets/social.png",Buffer.from(await render("docs/assets/social.svg",1200,630),"base64"));
  const files=[
    ["Opening · film","docs/assets/film-stills/opening.jpg"],
    ["Source · film","docs/assets/film-stills/source.jpg"],
    ["Verification · film","docs/assets/film-stills/verification.jpg"],
    ["Mismatch · film","docs/assets/film-stills/mismatch.jpg"],
    ["Identity · film","docs/assets/transfusion-intro-v3.2-poster.png"],
    ["Wordmark","docs/assets/logo-dark.svg"],
    ["README hero","docs/assets/hero.svg"],
    ["Social / Open Graph","docs/assets/social.png"],
    ["Verification path","docs/assets/hero-pipeline.svg"],
    ["Pixelmatch evidence","docs/assets/cover.svg"],
    ["Captured terminal","docs/assets/terminal.svg"],
    ["Measured benchmarks","docs/assets/hosted.svg"]
  ];
  const entries=await Promise.all(files.map(async ([label,path])=>({label,src:await uri(path)})));
  const board=await evaluate(`(async()=>{
    const entries=${JSON.stringify(entries)}, c=document.createElement('canvas');
    c.width=1500;c.height=1120;const g=c.getContext('2d');g.fillStyle='#10090c';g.fillRect(0,0,c.width,c.height);
    for(let i=0;i<entries.length;i++){
      const im=new Image();im.src=entries[i].src;await im.decode();
      const x=18+(i%3)*494,y=18+Math.floor(i/3)*275;
      g.fillStyle='#d19a91';g.font='16px monospace';g.fillText(entries[i].label,x,y+17);
      const scale=Math.min(472/im.width,236/im.height);
      g.drawImage(im,x,y+28,im.width*scale,im.height*scale);
    }return c.toDataURL('image/png').split(',')[1]})()`);
  await writeFile("docs/design/review/final-identity-review.png",Buffer.from(board,"base64"));
} finally {
  ws?.close();browser.kill();await sleep(500);
  await rm(profile,{recursive:true,force:true,maxRetries:4,retryDelay:300}).catch(()=>{});
}
