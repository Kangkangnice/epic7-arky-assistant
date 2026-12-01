// Rebuild documentation SVG from Mermaid source embedded in Markdown.
// Run from repository root: node docs/flowcharts/render.mjs
function render(source,title) {
 const esc=s=>String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
 const nodes=new Map(),edges=[],re=/^([A-Z][A-Z0-9]*)(?:(\(\[|\[\[|\[|\{)"([^"]*)"(\]\)|\]\]|\]|\}))?$/;
 function parse(s){const m=s.trim().match(re);if(!m)throw Error("Unsupported node: "+s);if(m[2]){const label=m[3].replace(/<br\s*\/?>/g,"");if(nodes.has(m[1])&&nodes.get(m[1]).label!==label)throw Error("Conflicting node "+m[1]);nodes.set(m[1],{id:m[1],label,shape:m[2]})}return m[1]}
 for(const l of source.split("\n").map(x=>x.trim()).filter(x=>x.includes("-->"))){const m=l.match(/^(.*?)\s*-->\s*(?:\|([^|]+)\|)?\s*(.*?)$/);if(!m)throw Error(l);edges.push({from:parse(m[1]),to:parse(m[3]),label:m[2]||"",id:edges.length})}
 if(!edges.length)throw Error("Empty flow");for(const e of edges)if(!nodes.has(e.from)||!nodes.has(e.to))throw Error("Undefined node "+JSON.stringify(e));
 const outs=id=>edges.filter(e=>e.from===id),ins=id=>edges.filter(e=>e.to===id),depths=new Map(),visiting=new Set();
 function depth(id){if(depths.has(id))return depths.get(id);if(visiting.has(id))throw Error("Unexpected cycle "+id);visiting.add(id);const d=1+Math.max(0,...outs(id).map(e=>depth(e.to)));visiting.delete(id);depths.set(id,d);return d}for(const id of nodes.keys())depth(id);
 const assigned=new Map(),sections=[],references=new Map(),pending=[...nodes.keys()].filter(id=>!ins(id).length);
 function ref(id){if(!references.has(id))references.set(id,"B"+(references.size+1));return references.get(id)}
 function choose(id){return outs(id).filter(e=>!assigned.has(e.to)).sort((a,b)=>depth(b.to)-depth(a.to)||a.id-b.id)[0]}
 while(pending.length||assigned.size<nodes.size){let id=pending.shift()||[...nodes.keys()].find(x=>!assigned.has(x));if(assigned.has(id))continue;const start=id,rows=[];while(id&&!assigned.has(id)){assigned.set(id,"main");const primary=choose(id);rows.push({id,primary,branches:[]});id=primary?.to}sections.push({start,rows});for(const row of rows){for(const e of outs(row.id)){if(e.id===row.primary?.id)continue;let chain=[],id=e.to,prev=e;while(true){const o=outs(id);if(!o.length){chain.push({id,edge:prev});if(!assigned.has(id))assigned.set(id,"side");break}if(assigned.has(id)||ins(id).length>1||o.length!==1||chain.length>=2){chain.push({target:id,edge:prev});ref(id);if(!assigned.has(id))pending.push(id);break}chain.push({id,edge:prev});assigned.set(id,"side");prev=o[0];id=prev.to}row.branches.push(chain)}}}
 const W=640,mx=158,sx=493,mw=226,sw=228,trunk=290,fs=18,lh=25;
 const colors={action:["#eaf1fa","#829aba","#294464"],decision:["#fff3d8","#c4a05e","#674c20"],start:["#e5f2e8","#729d7e","#285b3b"],stop:["#fbe9e7","#c78a83","#793c36"],ref:["#eaf1fa","#829aba","#294464"],common:["#eaf1fa","#829aba","#294464"]};
 const seg=new Intl.Segmenter("zh",{granularity:"word"});const measure=s=>Array.from(s).reduce((n,c)=>n+(/[ -~]/.test(c)?(c===" "?0.34:0.58):1),0);
 function wrap(s,limit){if(!s)return[""];if(measure(s)<=limit)return[s];const p=Array.from(seg.segment(s),x=>x.segment).flatMap(x=>measure(x)>limit?Array.from(x):[x]);const target=measure(s)/Math.ceil(measure(s)/limit),memo=new Map();function solve(i){if(i===p.length)return{cost:0,lines:[]};if(memo.has(i))return memo.get(i);let best=null,line="";for(let j=i;j<p.length;j++){line+=p[j];const t=line.trim(),w=measure(t);if(w>limit+1e-6)break;if(!t)continue;const next=solve(j+1);if(!next)continue;const cost=100+(w-target)**2+(/^[、，。？?；]/.test(p[j+1]||"")?25:0)+next.cost;if(!best||cost<best.cost)best={cost,lines:[t,...next.lines]}}memo.set(i,best);return best}return solve(0)?.lines||[s]}
 let y=40;const shapes=[],paths=[],texts=[],boxes=[],labels=[],labelRects=[],painted=new Set(),paintedEdges=new Set(),routes=[];
 function info(n,side=false){const ret=/^返回\s*[①-⑮]/.test(n.label);const t=ret?"ref":n.shape==="{"?"decision":n.shape==="[["?"common":/停止|失败|异常|对账|无法|故障|问题/.test(n.label)?"stop":n.shape==="(["?"start":"action";let ls=ret?[n.label.match(/[①-⑮]/)[0]]:wrap(n.label,t==="decision"?8:10);if(references.has(n.id)&&!ret)ls=[references.get(n.id),...ls];return{t,ls,h:ret?42:t==="decision"?Math.max(112,ls.length*38+38):Math.max(54,ls.length*lh+24),w:ret?42:side?sw:mw}}
 function refInfo(id){return{t:"ref",ls:["转至 "+ref(id)],h:48,w:sw}}
 function textAt(x,cy,ls,size,fill,maxW){const h=size+5;for(let i=0;i<ls.length;i++){const l=ls[i],w=measure(l)*size,yy=cy+(i-(ls.length-1)/2)*h;if(w>maxW+0.01)throw Error("Text too wide "+l);texts.push(`<text x="${x}" y="${yy}" fill="${fill}" font-size="${size}" text-anchor="middle" dominant-baseline="central"${l.length>1?` textLength="${w.toFixed(1)}" lengthAdjust="spacingAndGlyphs"`:""}>${esc(l)}</text>`);labels.push({x:x-w/2,y:yy-size/2,w,h:size,l})}}
 function draw(x,cy,q,id){const [fill,stroke,ink]=colors[q.t],b={x:x-q.w/2,y:cy-q.h/2,w:q.w,h:q.h,id};boxes.push(b);if(q.t==="decision")shapes.push(`<path d="M${x} ${b.y} L${b.x+b.w} ${cy} L${x} ${b.y+b.h} L${b.x} ${cy} Z" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);else if(q.w===42)shapes.push(`<circle cx="${x}" cy="${cy}" r="21" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);else{shapes.push(`<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${q.t==="start"||(q.t==="stop"&&nodes.get(id)?.shape==="([")?q.h/2:6}" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);if(q.t==="common")shapes.push(`<path d="M${b.x+9} ${b.y+1} V${b.y+b.h-1} M${b.x+b.w-9} ${b.y+1} V${b.y+b.h-1}" stroke="${stroke}" stroke-width="1.4"/>`)}textAt(x,cy,q.ls,fs,ink,q.t==="decision"?q.w*.72:q.w-24);if(nodes.has(id))painted.add(id);return b}
 function line(points,arrow=true){for(let i=1;i<points.length;i++){const a=points[i-1],b=points[i];if(a[0]!==b[0]&&a[1]!==b[1])throw Error("Nonorthogonal");routes.push([a,b])}paths.push(`<path d="${points.map((p,i)=>(i?"L":"M")+p.join(" ")).join(" ")}" stroke="#8492a6" stroke-width="1.7" fill="none" stroke-linejoin="miter"${arrow?' marker-end="url(#arrow)"':""}/>`)}
 function edgeText(label,x,cy,maxW){if(!label)return;const ls=wrap(label,maxW/14-.3),h=ls.length*19+4;labelRects.push({x:x-maxW/2,y:cy-h/2,w:maxW,h,id:label});shapes.push(`<rect x="${x-maxW/2}" y="${cy-h/2}" width="${maxW}" height="${h}" rx="3" fill="#ffffff"/>`);textAt(x,cy,ls,14,"#4b5563",maxW)}
 for(let si=0;si<sections.length;si++){const s=sections[si];if(si){y+=25;shapes.push(`<path d="M26 ${y} H614" stroke="#cbd5e1" stroke-dasharray="4 5"/>`);y+=28;textAt(320,y,[`接续流程 ${references.get(s.start)||""}`],14,"#50637b",440);y+=32}
 for(let ri=0;ri<s.rows.length;ri++){const row=s.rows[ri],q=info(nodes.get(row.id)),cy=y+q.h/2,b=draw(mx,cy,q,row.id);let branchY=cy,branchBottom=cy,firsts=[];
 for(const chain of row.branches){let pb=null;for(let k=0;k<chain.length;k++){const item=chain[k],qq=item.target?refInfo(item.target):info(nodes.get(item.id),true);const gap=k?Math.max(56,wrap(item.edge.label,112/14-.3).length*19+20):0;const sy=k===0?Math.max(branchY,cy):pb.y+pb.h+gap+qq.h/2,sb=draw(sx,sy,qq,item.id||"ref-"+item.target);
 if(k===0)firsts.push({item,sb,sy});else{line([[sx,pb.y+pb.h],[sx,sb.y]]);edgeText(item.edge.label,sx+65,(pb.y+pb.h+sb.y)/2,112);paintedEdges.add(item.edge.id)}pb=sb;branchBottom=Math.max(branchBottom,sb.y+sb.h)}branchY=branchBottom+82}
 if(firsts.length){line([[b.x+b.w,cy],[trunk,cy],[trunk,firsts.at(-1).sy]],false);for(const f of firsts){line([[trunk,f.sy],[f.sb.x,f.sy]]);const label=f.item.edge.label;const rows=wrap(label,80/14-.3).length;edgeText(label,338.5,f.sy-(rows*19/2+7),80);paintedEdges.add(f.item.edge.id)}}
 const next=s.rows[ri+1],bottom=Math.max(b.y+b.h,branchBottom);if(next){const el=row.primary?.label||"",gap=Math.max(58,wrap(el,116/14-.3).length*19+30),ny=bottom+gap;line([[mx,b.y+b.h],[mx,ny]]);edgeText(el,224,b.y+b.h+gap/2,116);paintedEdges.add(row.primary.id);y=ny}else y=bottom+38
 }}
 if(painted.size!==nodes.size)throw Error("Lost nodes "+[...nodes.keys()].filter(x=>!painted.has(x)).join(","));
 if(paintedEdges.size!==edges.length)throw Error("Lost edges "+edges.filter(e=>!paintedEdges.has(e.id)).map(e=>e.id).join(","));
 for(const b of boxes)if(b.x<0||b.y<0||b.x+b.w>W||b.y+b.h>y)throw Error("Box outside "+b.id);
 for(let i=0;i<boxes.length;i++)for(let j=i+1;j<boxes.length;j++){const a=boxes[i],b=boxes[j];if(a.x<b.x+b.w&&b.x<a.x+a.w&&a.y<b.y+b.h&&b.y<a.y+a.h)throw Error("Node overlap "+a.id+" "+b.id)}
 for(const l of labels)if(l.x<0||l.y<0||l.x+l.w>W||l.y+l.h>y)throw Error("Label outside "+l.l);
 for(const [a,b] of routes)for(const q of [...boxes,...labelRects]){const x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]);if(x0<q.x+q.w-1&&x1>q.x+1&&y0<q.y+q.h-1&&y1>q.y+1)throw Error("Line crosses node "+q.id)}
 const H=y+12,svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-labelledby="title"><title id="title">${esc(title)}</title><desc>游戏业务流程图。圆圈编号表示循环返回，B 编号表示接续流程。源文件保留 Mermaid。</desc><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L7 3.5 L0 7 Z" fill="#8492a6"/></marker></defs><rect width="${W}" height="${H}" fill="white"/><g font-family="'Noto Sans CJK SC','Microsoft YaHei','PingFang SC','Heiti SC',sans-serif">${paths.join("")}${shapes.join("")}${texts.join("")}</g></svg>\n`;
 return{svg,stats:{nodes:nodes.size,edges:edges.length,sections:sections.length,width:W,height:H,refs:references.size}};
}
export { render };

import {readFileSync,writeFileSync,mkdirSync,readdirSync} from 'node:fs';
import {join} from 'node:path';
const dir='docs/flowcharts',check=process.argv.includes('--check');
if(!check)mkdirSync(join(dir,'assets'),{recursive:true});
let count=0,failed=false;
for(const file of readdirSync(dir).filter(f=>f.endsWith('.md'))){
 const md=readFileSync(join(dir,file),'utf8'),name=file.slice(0,-3);let i=0;
 for(const match of md.matchAll(/```mermaid\n([\s\S]*?)```/g)){
  i++;count++;const filename=name+(name==='common'?'-'+i:'')+'.svg';
  const title=name==='common'?['战斗监督','生命之叶补充','返回大厅','多任务编排'][i-1]:md.split('\n')[0].replace(/^# /,'');
  const r=render(match[1],title),p=join(dir,'assets',filename);
  if(check){try{if(readFileSync(p,'utf8')!==r.svg)throw Error('内容不同')}catch(e){console.error(p,e.message);failed=true;}}else writeFileSync(p,r.svg);
  console.log(filename,r.stats);
 }
}
if(!count)throw Error('未找到 Mermaid 流程图');
console.log('检查/生成流程图：'+count+' 张');
if(failed)process.exitCode=1;
