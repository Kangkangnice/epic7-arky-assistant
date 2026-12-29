import { createHash } from "node:crypto";
import { mkdtemp, rm, open } from "node:fs/promises";
import { createReadStream } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const GITHUB="Kangkangnice/epic7-arky-assistant", CNB="Kangkangnice/epic7-arky-assistant", API="https://api.cnb.cool";
const tagPattern=/^v(\d+\.\d+\.\d+)(?:-[0-9A-Za-z][0-9A-Za-z.-]{0,63})?$/;
const ghHosts=new Set(["github.com","release-assets.githubusercontent.com","objects.githubusercontent.com"]);
const cnbHosts=new Set(["cnb.cool","asset.cnb.cool"]);
const MAX=2*1024**3;
const MANIFEST_NAME="arky-update-manifest.json";
function safeURL(value, allowed) {
  const u=new URL(value);
  if(u.protocol!=="https:"||u.username||u.password||u.port||!allowed(u.hostname))throw Error("Unexpected URL host or scheme");
  return u;
}
function select(tag, release){
  const version=tagPattern.exec(tag)?.[1];
  if(!version||release.tag_name!==tag||release.draft!==false||release.prerelease!==false)throw Error("Not requested published formal tag");
  const filename="ArkyAssistant-v"+version+"-win-x64.zip";
  const assets=release.assets;
  if(!Array.isArray(assets)||assets.length!==1)throw Error("Expected exactly one release ZIP");
  const a=assets[0],url="https://github.com/"+GITHUB+"/releases/download/"+encodeURIComponent(tag)+"/"+filename;
  if(a.name!==filename||a.state!=="uploaded"||a.browser_download_url!==url||!Number.isSafeInteger(a.size)||a.size<=0||a.size>MAX||!/^sha256:[0-9a-f]{64}$/.test(a.digest))throw Error("Invalid GitHub release identity");
  return {filename,url,size:a.size,sha:a.digest.slice(7)};
}
function manifestFor(release,a){
  const bytes=Buffer.from(JSON.stringify({schema:1,repository:GITHUB,release:{
    tag_name:release.tag_name,draft:false,prerelease:false,
    body:typeof release.body==="string"?release.body.slice(0,100000):"",
    assets:[{name:a.filename,state:"uploaded",browser_download_url:a.url,size:a.size,digest:"sha256:"+a.sha}]
  }})+"\n","utf8");
  if(bytes.length>1024*1024)throw Error("Release manifest exceeds client limit");
  return {filename:MANIFEST_NAME,size:bytes.length,sha:createHash("sha256").update(bytes).digest("hex"),bytes};
}
async function download(fetcher,url,hosts,a,path){
  let r;
  for(let i=0;i<=5;i++){
    safeURL(url,h=>hosts.has(h));
    r=await fetcher(url,{redirect:"manual",signal:AbortSignal.timeout(15*60*1000),headers:{"Accept-Encoding":"identity"}});
    if(![301,302,303,307,308].includes(r.status))break;
    const location=r.headers.get("location");await r.body?.cancel();
    if(!location||i===5)throw Error("Download redirect failed");
    url=new URL(location,url).href;
  }
  if(r.status!==200||!r.body)throw Error("Download unavailable, HTTP "+r.status);
  const hash=createHash("sha256");let size=0;const file=path?await open(path,"wx"):null;
  try{
    for await(const c of r.body){size+=c.length;if(size>a.size)throw Error("File exceeds official size");hash.update(c);if(file)await file.writeFile(c);}
  } finally {await file?.close();}
  if(size!==a.size||hash.digest("hex")!==a.sha)throw Error("Download identity mismatch");
}
async function sync({tag,slug=CNB,token,fetcher=fetch,checkOnly=false,promoteLatest=false,prepare,verify}){
  if(!tagPattern.test(tag)||slug!==CNB)throw Error("Invalid tag or CNB repo");
  const getGH=async suffix=>{
    const r=await fetcher("https://api.github.com/repos/"+GITHUB+"/releases/"+suffix,{redirect:"error",signal:AbortSignal.timeout(60_000),headers:{Accept:"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28"}});
    if(r.status!==200)throw Error("GitHub metadata unavailable");
    return r.json();
  };
  const official=await getGH("tags/"+encodeURIComponent(tag));
  const a=select(tag,official), manifest=manifestFor(official,a);
  const isLatest=(await getGH("latest")).tag_name===tag;
  let work;
  try{
    work=await prepare(a);
    if(checkOnly)return {status:"source-validated",...a};
    if(!token)throw Error("CNB token missing");
    const base="/"+slug+"/-/releases";
    const api=async (method,path,body,missing=false)=>{
      const u=safeURL(new URL(path,API),h=>h==="api.cnb.cool");
      if(!u.pathname.startsWith(base))throw Error("Unexpected CNB API path");
      const r=await fetcher(u.href,{method,headers:{Authorization:"Bearer "+token,Accept:"application/vnd.cnb.api+json",...(body===undefined?{}:{"Content-Type":"application/json"})},body:body===undefined?undefined:JSON.stringify(body),redirect:"error",signal:AbortSignal.timeout(60_000)});
      if(missing&&r.status===404)return null;
      if(!r.ok)throw Error("CNB request failed: HTTP "+r.status);
      const s=await r.text();return s?JSON.parse(s):null;
    };
    const tagPath=base+"/tags/"+encodeURIComponent(tag);
    let rel=await api("GET",tagPath,undefined,true);
    if(!rel){
      // Do not blindly retry an ambiguous POST; next run rechecks exact tag.
      rel=await api("POST",base,{tag_name:tag,target_commitish:"main",name:tag,body:"Official GitHub package: "+a.url+"\nSHA-256: "+a.sha+"\nSize: "+a.size+" bytes\nThis release-only mirror does not claim the same Git commit.",draft:true,prerelease:false,make_latest:"false"});
    }
    if(rel?.tag_name!==tag||typeof rel.id!=="string"||!rel.id||rel.prerelease!==false||typeof rel.draft!=="boolean")throw Error("Unexpected CNB release identity");
    const releasePath=base+"/"+encodeURIComponent(rel.id);
    const assetURL=filename=>"https://cnb.cool/"+slug+"/-/releases/download/"+encodeURIComponent(tag)+"/"+filename;
    const mirrored=assetURL(a.filename);
    const promote=async()=>{
      // Only promote after anonymous bytes match, and only if GitHub still says this exact tag is latest.
      if(promoteLatest && isLatest && (await getGH("latest")).tag_name===tag){
        await api("PATCH",releasePath,{make_latest:"true"});
      }
    };
    if(!rel.draft){
      await verify(mirrored,a);
      // Prior releases are immutable: a historical ZIP without a manifest remains
      // a valid manual download and updater clients fall back to GitHub.
      if(rel.assets?.some(asset=>asset.name===manifest.filename)){
        await verify(assetURL(manifest.filename),manifest);
        await promote();
      }
      return {status:"already-published-and-verified",url:mirrored};
    }
    // Draft resumes only when no attachment exists. Never overwrite a previous asset.
    if(!Array.isArray(rel.assets))rel=await api("GET",releasePath);
    if(!Array.isArray(rel.assets)||rel.assets.length!==0)throw Error("Existing draft attachment requires manual reconciliation; no overwrite");
    const uploadAsset=async(asset,body)=>{
      const urls=await api("POST",releasePath+"/asset-upload-url",{asset_name:asset.filename,size:asset.size,overwrite:false,ttl:0});
      const upload=safeURL(urls.upload_url,h=>h==="asset.cnb.cool"||h==="api.cnb.cool"||h.endsWith(".cnb.cool")||h.endsWith(".myqcloud.com"));
      const confirm=safeURL(new URL(urls.verify_url,API),h=>h==="api.cnb.cool");
      if(!confirm.pathname.startsWith(releasePath+"/asset-upload-confirmation/"))throw Error("Unexpected verification URL");
      try{
        const put=await fetcher(upload.href,{method:"PUT",body,duplex:"half",redirect:"error",headers:{"Content-Type":"application/octet-stream","Content-Length":String(asset.size)},signal:AbortSignal.timeout(15*60*1000)});
        if(!put.ok)throw Error("CNB upload failed");
        await put.body?.cancel();
      }finally{body.destroy?.();}
      confirm.searchParams.set("ttl","0");
      await api("POST",confirm.href);
    };
    await uploadAsset(a,createReadStream(work.path));
    await uploadAsset(manifest,manifest.bytes);
    rel=await api("GET",releasePath);
    if(rel.tag_name!==tag||rel.draft!==true||rel.assets?.length!==2||
      ![a,manifest].every(expected=>rel.assets.filter(asset=>asset.name===expected.filename&&asset.size===expected.size).length===1))
      throw Error("CNB draft attachment metadata mismatch");
    // First publish without Latest; expose links only after verified public bytes.
    await api("PATCH",releasePath,{draft:false,prerelease:false,make_latest:"false"});
    await verify(mirrored,a);
    await verify(assetURL(manifest.filename),manifest);
    await promote();
    return {status:"published-and-verified",url:mirrored,isLatestAtStart:isLatest};
  }finally{await work?.cleanup?.();}
}
async function run(){
  const fetcher=fetch;
  const result=await sync({tag:process.env.RELEASE_TAG,slug:CNB,token:process.env.CNB_TOKEN,checkOnly:process.env.CHECK_ONLY==="true",promoteLatest:process.env.PROMOTE_LATEST==="true",
    prepare:async a=>{
      const dir=await mkdtemp(join(tmpdir(),"arky-cnb-"));
      const path=join(dir,a.filename);
      try{await download(fetcher,a.url,ghHosts,a,path);return {path,cleanup:()=>rm(dir,{recursive:true,force:true})};}
      catch(e){await rm(dir,{recursive:true,force:true});throw e;}
    },
    verify:(url,a)=>download(fetcher,url,cnbHosts,a)
  });
  console.log(JSON.stringify(result));
}
if(process.env.ARKY_CNB_RUN==="true"&&process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)run().catch(()=>{console.error("Mirror failed; inspect exact tag and draft without overwriting. Sensitive response omitted.");process.exitCode=1;});
export {GITHUB,CNB,ghHosts,safeURL,select,download,sync,manifestFor};