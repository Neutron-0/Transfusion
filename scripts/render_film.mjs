#!/usr/bin/env node
// Render the local canvas at exact frame times through Chromium's DevTools protocol.
import {spawn} from "node:child_process";
import {mkdtemp,readFile,writeFile,rm,stat,mkdir} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join,resolve,dirname} from "node:path";
import {fileURLToPath,pathToFileURL} from "node:url";
import {once} from "node:events";

const root=resolve(dirname(fileURLToPath(import.meta.url)),"..");
const assets=join(root,"docs","assets");
const edge=process.env.TRANSFUSION_BROWSER ||
  (process.platform==="win32"?"C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe":"chromium");
const capture=JSON.parse(await readFile(join(assets,"demo-capture.json"),"utf8"));
const profile=await mkdtemp(join(tmpdir(),"tf-film-"));
let browser,encoder,ws;
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
try {
  await stat(join(assets,"film-audio","mix.wav"));
  browser=spawn(edge,["--headless","--disable-gpu","--no-first-run","--no-default-browser-check",
    "--remote-debugging-port=0",`--user-data-dir=${profile}`,"about:blank"],{stdio:"ignore"});
  let port;
  for(let i=0;i<150;i++){
    try {port=(await readFile(join(profile,"DevToolsActivePort"),"utf8")).split("\n")[0];break}
    catch {await sleep(200)}
  }
  if(!port) throw Error("Browser did not expose its local debugging port");
  const targets=await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  ws=new WebSocket(targets.find(t=>t.type==="page").webSocketDebuggerUrl);
  await once(ws,"open");
  let id=0; const pending=new Map();
  ws.addEventListener("message",e=>{
    const msg=JSON.parse(e.data), waiter=pending.get(msg.id);
    if(waiter){pending.delete(msg.id);msg.error?waiter.reject(Error(msg.error.message)):waiter.resolve(msg.result)}
  });
  const send=(method,params={})=>new Promise((resolve,reject)=>{
    const n=++id;pending.set(n,{resolve,reject});ws.send(JSON.stringify({id:n,method,params}));
  });
  const evaluate=async expression=>{
    const r=await send("Runtime.evaluate",{expression,returnByValue:true});
    if(r.exceptionDetails) throw Error(JSON.stringify(r.exceptionDetails));
    return r.result.value;
  };
  await send("Page.navigate",{url:pathToFileURL(join(root,"docs","film","index.html")).href});
  for(let i=0;i<100;i++){
    if(await evaluate("typeof renderFrame === 'function'")) break;
    await sleep(100);
  }
  const data=JSON.stringify(capture);
  await evaluate(`window.capture = ${data}; renderFrame(45, capture)`);
  const poster=await evaluate("document.querySelector('canvas').toDataURL('image/png').split(',')[1]");
  await writeFile(join(assets,"transfusion-film-poster.png"),Buffer.from(poster,"base64"));
  encoder=spawn(process.env.FFMPEG||"ffmpeg",["-y","-hide_banner","-loglevel","error",
    "-f","image2pipe","-framerate","30","-vcodec","mjpeg","-i","-",
    "-i",join(assets,"film-audio","mix.wav"),"-map","0:v:0","-map","1:a:0",
    "-c:v","libx264","-preset","medium","-crf","19","-pix_fmt","yuv420p",
    "-c:a","aac","-b:a","192k","-ar","48000","-movflags","+faststart",
    "-shortest",join(assets,"transfusion-film.mp4")],{stdio:["pipe","ignore","inherit"]});
  const done=once(encoder,"exit");
  for(let frame=0;frame<1440;frame++){
    const b64=await evaluate(`renderFrame(${frame}/30, capture); document.querySelector('canvas').toDataURL('image/jpeg', 0.94).split(',')[1]`);
    if(!encoder.stdin.write(Buffer.from(b64,"base64"))) await once(encoder.stdin,"drain");
    if(frame%180===0) console.log(`Rendered ${frame}/1440`);
  }
  encoder.stdin.end();
  const [code]=await done;
  if(code!==0) throw Error(`ffmpeg exited ${code}`);
  const preview=spawn(process.env.FFMPEG||"ffmpeg",["-y","-hide_banner","-loglevel","error",
    "-i",join(assets,"transfusion-film.mp4"),"-vf","fps=8,scale=800:-2:flags=lanczos",
    "-loop","0","-compression_level","4","-quality","75",join(assets,"transfusion-film-preview.webp")],
    {stdio:"inherit"});
  const [previewCode]=await once(preview,"exit");
  if(previewCode!==0) throw Error("Preview encode failed");
  for(const name of ["transfusion-film.mp4","transfusion-film-poster.png","transfusion-film-preview.webp"])
    if((await stat(join(assets,name))).size<100) throw Error(`Missing output: ${name}`);
} finally {
  ws?.close(); encoder?.kill(); browser?.kill();
  await sleep(500);
  await rm(profile,{recursive:true,force:true,maxRetries:4,retryDelay:300}).catch(()=>{});
}
