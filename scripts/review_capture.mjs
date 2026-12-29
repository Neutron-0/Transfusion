#!/usr/bin/env node
import {spawn} from "node:child_process";
import {mkdtemp,readFile,writeFile,rm,readdir,mkdir} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join,resolve} from "node:path";
import {pathToFileURL} from "node:url";
import {once} from "node:events";
const [folder,out]=process.argv.slice(2);
const browserPath=process.env.TRANSFUSION_BROWSER ||
  (process.platform==="win32"?"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe":"chromium");
const profile=await mkdtemp(join(tmpdir(),"tf-review-"));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
let browser,ws;
try {
  browser=spawn(browserPath,["--headless","--disable-gpu","--no-first-run","--remote-debugging-port=0",
    `--user-data-dir=${profile}`,"about:blank"],{stdio:"ignore"});
  let port;
  for(let i=0;i<150;i++){
    try{port=(await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0];break}
    catch{await sleep(200)}
  }
  if(!port) throw Error("No browser debugging port");
  const tabs=await(await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  ws=new WebSocket(tabs.find(t=>t.type==="page").webSocketDebuggerUrl);
  await once(ws,"open");
  let id=0; const pending=new Map();
  ws.addEventListener("message",e=>{
    const m=JSON.parse(e.data), p=pending.get(m.id);
    if(p){pending.delete(m.id);m.error?p.reject(Error(m.error.message)):p.resolve(m.result)}
  });
  const send=(method,params={})=>new Promise((resolve,reject)=>{
    const n=++id;pending.set(n,{resolve,reject});ws.send(JSON.stringify({id:n,method,params}));
  });
  const evaluate=async expression=>{
    const r=await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true});
    if(r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
    return r.result.value;
  };
  await send("Emulation.setEmulatedMedia",{features:[{name:"prefers-color-scheme",value:"light"}]});
  for(const state of ["before","after"]){
    for(const [size,width,height] of [["desktop",1100,850],["mobile",390,844]]){
      await send("Emulation.setDeviceMetricsOverride",{width,height,deviceScaleFactor:1,mobile:false});
      await send("Page.navigate",{url:pathToFileURL(resolve(folder,state+".html")).href});
      for(let i=0;i<100;i++){
        if(await evaluate(`location.href === ${JSON.stringify(pathToFileURL(resolve(folder,state+".html")).href)} && document.readyState === 'complete' && [...document.images].every(i=>i.complete)`))break;
        await sleep(100);
      }
      await sleep(250);
      const shot=await send("Page.captureScreenshot",{format:"png",captureBeyondViewport:false});
      await writeFile(join(out,`${state}-${size}.png`),Buffer.from(shot.data,"base64"));
    }
  }
  const svg=await readFile(resolve("docs/assets/social.svg"),"utf8");
  const png=await evaluate(`(async()=>{
    const img=new Image();img.src=${JSON.stringify("data:image/svg+xml;base64,"+Buffer.from(svg).toString("base64"))};
    await img.decode();const c=document.createElement("canvas");c.width=1200;c.height=630;
    c.getContext("2d").drawImage(img,0,0);return c.toDataURL("image/png").split(",")[1];
  })()`);
  await writeFile(resolve("docs/assets/social.png"),Buffer.from(png,"base64"));
  if(process.env.TF_ASSET_REVIEW){
    const target=resolve("asset-review");
    await mkdir(target,{recursive:true});
    for(const dir of ["docs/assets","docs/design"]){
      for(const name of (await readdir(resolve(dir))).filter(n=>n.endsWith(".svg"))){
        const source=await readFile(resolve(dir,name),"utf8");
        const uri="data:image/svg+xml;base64,"+Buffer.from(source).toString("base64");
        const raster=await evaluate(`(async()=>{
          const img=new Image();img.src=${JSON.stringify(uri)};await img.decode();
          const c=document.createElement("canvas");c.width=img.width;c.height=img.height;
          c.getContext("2d").drawImage(img,0,0);return c.toDataURL("image/png").split(",")[1];
        })()`);
        await writeFile(join(target,name+".png"),Buffer.from(raster,"base64"));
      }
    }
  }
} finally {
  ws?.close();browser?.kill();await sleep(500);
  await rm(profile,{recursive:true,force:true,maxRetries:4,retryDelay:300}).catch(()=>{});
}
