import { createHash } from "node:crypto";
import assert from "node:assert/strict";
import { GITHUB, CNB, ghHosts, safeURL, select, download, sync, manifestFor } from "../cnb_mirror_release.mjs";

const sha=createHash("sha256").update("abc").digest("hex");
const tag="v0.1.8", slug=CNB, filename="ArkyAssistant-v0.1.8-win-x64.zip", url="https://github.com/"+GITHUB+"/releases/download/"+tag+"/"+filename;
const valid={tag_name:tag,draft:false,prerelease:false,assets:[{name:filename,state:"uploaded",browser_download_url:url,size:3,digest:"sha256:"+sha}]};
const a=select(tag,valid), manifest=manifestFor(valid,a);
assert.equal(JSON.parse(manifest.bytes).repository,GITHUB);
assert.deepEqual(JSON.parse(manifest.bytes).release.assets,valid.assets);
assert.equal(manifest.sha,createHash('sha256').update(manifest.bytes).digest('hex'));
const bothAssets=[{name:filename,size:3},{name:manifest.filename,size:manifest.size}];
assert.equal(a.sha,sha);
for(const obj of [{...valid,draft:true},{...valid,prerelease:true},{...valid,tag_name:"v0.1.9"},{...valid,assets:[]},{...valid,assets:[{...valid.assets[0],digest:"bad"}]},{...valid,assets:[{...valid.assets[0],size:3.1}]},{...valid,assets:[{...valid.assets[0],browser_download_url:"https://evil.example/zip"}]}])assert.throws(()=>select(tag,obj));
assert.equal(select("v0.1.8-20261227",{...valid,tag_name:"v0.1.8-20261227",assets:[{...valid.assets[0],browser_download_url:url.replace("/v0.1.8/","/v0.1.8-20261227/")}]}).filename,filename);
await download(()=>Promise.resolve(new Response("abc")),url,ghHosts,a);
await assert.rejects(download(()=>Promise.resolve(new Response("abd")),url,ghHosts,a));
await assert.rejects(download(()=>Promise.resolve(new Response("abcd")),url,ghHosts,a));
await assert.rejects(download(()=>Promise.resolve(new Response("ab")),url,ghHosts,a));
await assert.rejects(download(()=>Promise.resolve(new Response(null,{status:302,headers:{location:"https://evil.example/file"}})),url,ghHosts,a));
const apiResponses=(rel)=>{
 const requests=[];return {requests,fetcher:async (u,o={})=>{requests.push([u,o.method,o.headers]);if(u.startsWith("https://api.github.com/"))return Response.json(valid);if(u.includes("/tags/"))return Response.json(rel);throw Error("Unexpected write");}};
};
let v=0; const good=apiResponses({tag_name:tag,id:"1",prerelease:false,draft:false,assets:[]});
const common={tag,slug,token:"fake",prepare:async()=>({path:process.execPath}),verify:async()=>{v++}};
assert.equal((await sync({...common,fetcher:good.fetcher})).status,"already-published-and-verified");
assert.equal(v,1);assert.equal(good.requests.filter(x=>x[1]&&x[1]!=="GET").length,0);
const conflict=apiResponses({tag_name:tag,id:"1",prerelease:false,draft:true,assets:[{name:filename,size:3}]});
await assert.rejects(sync({...common,fetcher:conflict.fetcher}),/no overwrite/);assert.equal(conflict.requests.filter(x=>x[1]&&x[1]!=="GET").length,0);
const trial=apiResponses({});assert.equal((await sync({...common,fetcher:trial.fetcher,checkOnly:true,token:undefined})).status,"source-validated");assert.equal(trial.requests.length,2);
const draft={tag_name:tag,id:"1",prerelease:false,draft:true,assets:[]};
const calls=[];let checked=false;const fake=async(u,o={})=>{
 calls.push({u,method:o.method,headers:o.headers,body:typeof o.body==="string"?JSON.parse(o.body):undefined});
 if(u.startsWith("https://api.github.com"))return Response.json(valid);
 if(u.includes("/tags/"))return new Response(null,{status:404});
 if(u.endsWith("/-/releases")&&o.method==="POST")return Response.json(draft,{status:201});
 if(u.endsWith("/asset-upload-url"))return Response.json({upload_url:"https://asset.cnb.cool/upload?signature=demo",verify_url:"/"+CNB+"/-/releases/1/asset-upload-confirmation/one"});
 if(u.includes("asset.cnb.cool/upload")){assert.equal(o.headers.Authorization,undefined);for await(const _ of o.body){break;};return new Response(null,{status:204})}
 if(u.includes("/asset-upload-confirmation/"))return new Response(null,{status:204});
 if(o.method==="GET")return Response.json({...draft,assets:bothAssets});
 if(o.method==="PATCH"){assert.equal(checked,false);return Response.json({...draft,draft:false})}
 throw Error("unexpected fake request");
};
const res=await sync({...common,fetcher:fake,verify:async()=>checked=true});assert.equal(res.status,"published-and-verified");assert.equal(checked,true);
assert.deepEqual(calls.filter(c=>c.u.endsWith("/asset-upload-url")).map(c=>c.body.asset_name),[filename,manifest.filename]);
assert.ok(calls.filter(c=>c.u.endsWith("/asset-upload-url")).every(c=>c.body.overwrite===false));
assert.equal(calls.filter(c=>c.method==="PATCH").length,1);
assert.equal(calls.find(c=>c.method==="PATCH").body.make_latest,"false");
console.log("PASS: 19 isolated validations (metadata/size/hash/redirect/idempotence/draft conflict/dry-run/upload token separation/publish verification)");

await assert.rejects(sync({...common,slug:"other/untrusted",fetcher:trial.fetcher}),/Invalid tag or CNB repo/);
const x=apiResponses({tag_name:tag,id:"1",prerelease:true,draft:false,assets:[]});
await assert.rejects(sync({...common,fetcher:x.fetcher}),/Unexpected CNB release identity/);
const order=[];let latestCalls=0;
const promotionFetcher=async(u,o={})=>{if(u.includes("api.github.com")){if(u.endsWith("/latest"))latestCalls++;return Response.json(valid)}if(o.method==="PATCH"){order.push("promote");assert.equal(JSON.parse(o.body).make_latest,"true");return new Response(null,{status:204})}return Response.json({tag_name:tag,id:"1",prerelease:false,draft:false,assets:bothAssets});};
await sync({...common,fetcher:promotionFetcher,promoteLatest:true,verify:async()=>order.push("verified")});
assert.deepEqual(order,["verified","verified","promote"]);assert.equal(latestCalls,2);
const decline=[];let currentQueries=0;
const staleFetcher=async(u,o={})=>{if(u.includes("api.github.com")){if(u.endsWith("/latest")&&++currentQueries===2)return Response.json({...valid,tag_name:"v0.1.9"});return Response.json(valid)}if(o.method==="PATCH")throw Error("Unexpected promotion");return Response.json({tag_name:tag,id:"1",prerelease:false,draft:false,assets:bothAssets});};
assert.equal((await sync({...common,fetcher:staleFetcher,promoteLatest:true,verify:async()=>decline.push("verified")})).status,"already-published-and-verified");
assert.deepEqual(decline,["verified","verified"]);
console.log("PASS: fixed repo, CNB prerelease blocked, promote only after public hash and current latest");