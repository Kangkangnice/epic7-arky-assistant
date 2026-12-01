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
 const markerTargets=new Map();for(const n of nodes.values()){const m=n.label.match(/^([①-⑮])\s*/);if(m)markerTargets.set(m[1],n.id)}
 function canLoop(id,trail,seen=new Set()){if(seen.has(id))return false;seen.add(id);const m=nodes.get(id).label.match(/^返回\s*([①-⑮])/);if(m)return trail.has(markerTargets.get(m[1]));return outs(id).some(e=>canLoop(e.to,trail,seen))}
 function choose(id,trail){return outs(id).filter(e=>!assigned.has(e.to)).sort((a,b)=>Number(canLoop(b.to,trail))-Number(canLoop(a.to,trail))||depth(b.to)-depth(a.to)||a.id-b.id)[0]}
 while(pending.length||assigned.size<nodes.size){let id=pending.shift()||[...nodes.keys()].find(x=>!assigned.has(x));if(assigned.has(id))continue;const start=id,rows=[];while(id&&!assigned.has(id)){assigned.set(id,"main");const primary=choose(id,new Set([...rows.map(r=>r.id),id]));rows.push({id,primary,branches:[]});id=primary?.to}sections.push({start,rows});for(const row of rows){for(const e of outs(row.id)){if(e.id===row.primary?.id)continue;let chain=[],id=e.to,prev=e;while(true){const o=outs(id);if(!o.length){chain.push({id,edge:prev});if(!assigned.has(id))assigned.set(id,"side");break}if(assigned.has(id)||ins(id).length>1||o.length!==1||chain.length>=2){chain.push({target:id,edge:prev});ref(id);if(!assigned.has(id))pending.push(id);break}chain.push({id,edge:prev});assigned.set(id,"side");prev=o[0];id=prev.to}row.branches.push(chain)}}}
 const W=640,mx=158,sx=493,mw=226,sw=228,trunk=290,fs=18,lh=25;
 const colors={action:["#eaf1fa","#829aba","#294464"],decision:["#fff3d8","#c4a05e","#674c20"],start:["#e5f2e8","#729d7e","#285b3b"],stop:["#fbe9e7","#c78a83","#793c36"],ref:["#eaf1fa","#829aba","#294464"],common:["#eaf1fa","#829aba","#294464"]};
 const seg=new Intl.Segmenter("zh",{granularity:"word"});const measure=s=>Array.from(s).reduce((n,c)=>n+(/[ -~]/.test(c)?(c===" "?0.34:0.58):1),0);
 function wrap(s,limit){if(!s)return[""];if(measure(s)<=limit)return[s];const p=Array.from(seg.segment(s),x=>x.segment).flatMap(x=>measure(x)>limit?Array.from(x):[x]);const target=measure(s)/Math.ceil(measure(s)/limit),memo=new Map();function solve(i){if(i===p.length)return{cost:0,lines:[]};if(memo.has(i))return memo.get(i);let best=null,line="";for(let j=i;j<p.length;j++){line+=p[j];const t=line.trim(),w=measure(t);if(w>limit+1e-6)break;if(!t)continue;const next=solve(j+1);if(!next)continue;const cost=100+(w-target)**2+(/^[、，。？?；]/.test(p[j+1]||"")?25:0)+next.cost;if(!best||cost<best.cost)best={cost,lines:[t,...next.lines]}}memo.set(i,best);return best}return solve(0)?.lines||[s]}
 let y=40,sectionIndex=0;const shapes=[],paths=[],texts=[],boxes=[],labels=[],labelRects=[],painted=new Set(),paintedEdges=new Set(),routes=[],visualEdges=new Map(),trunks=[],loops=[];
 const numbered=new Map();for(const n of nodes.values()){const m=n.label.match(/^([①-⑮])\s*/);if(m)numbered.set(m[1],n.id)}
 const hiddenShapes=new Set(),hiddenTexts=new Set(),hiddenPaths=new Set(),hiddenRoutes=new Set(),hiddenLabels=new Set(),hiddenLabelRects=new Set(),hiddenBoxes=new Set();
 function snapshot(){return {shapes:shapes.length,paths:paths.length,texts:texts.length,routes:routes.length,labels:labels.length,labelRects:labelRects.length}}
 function range(a,b){return Array.from({length:b-a},(_,i)=>a+i)}
 function record(e,from,to,begin,end,trunk=null){visualEdges.set(e.id,{e,from,to,begin,end,trunk});const n=nodes.get(e.to);if(n&&/^返回\s*[①-⑮]/.test(n.label))loops.push({e,from,to,begin,end,trunk,target:numbered.get(n.label.match(/[①-⑮]/)[0])})}
 function hide(begin,end){for(const [key,set] of Object.entries({shapes:hiddenShapes,paths:hiddenPaths,texts:hiddenTexts,routes:hiddenRoutes,labels:hiddenLabels,labelRects:hiddenLabelRects}))for(const i of range(begin[key],end[key]))set.add(i)}
 function visible(array,set){return array.filter((_,i)=>!set.has(i))}
 function info(n,side=false){const ret=/^返回\s*[①-⑮]/.test(n.label);const t=ret?"ref":n.shape==="{"?"decision":n.shape==="[["?"common":/停止|失败|异常|对账|无法|故障|问题/.test(n.label)?"stop":n.shape==="(["?"start":"action";let ls=ret?[n.label.match(/[①-⑮]/)[0]]:wrap(n.label,t==="decision"?8:10);if(references.has(n.id)&&!ret)ls=[references.get(n.id),...ls];return{t,ls,h:ret?42:t==="decision"?Math.max(112,ls.length*38+38):Math.max(54,ls.length*lh+24),w:ret?42:side?sw:mw}}
 function refInfo(id){return{t:"ref",ls:["转至 "+ref(id)],h:48,w:sw}}
 function textAt(x,cy,ls,size,fill,maxW){const h=size+5;for(let i=0;i<ls.length;i++){const l=ls[i],w=measure(l)*size,yy=cy+(i-(ls.length-1)/2)*h;if(w>maxW+0.01)throw Error("Text too wide "+l);texts.push(`<text x="${x}" y="${yy}" fill="${fill}" font-size="${size}" text-anchor="middle" dominant-baseline="central"${l.length>1?` textLength="${w.toFixed(1)}" lengthAdjust="spacingAndGlyphs"`:""}>${esc(l)}</text>`);labels.push({x:x-w/2,y:yy-size/2,w,h:size,l})}}
 function draw(x,cy,q,id){const begin=snapshot(),[fill,stroke,ink]=colors[q.t],b={x:x-q.w/2,y:cy-q.h/2,w:q.w,h:q.h,id,section:sectionIndex};boxes.push(b);if(q.t==="decision")shapes.push(`<path d="M${x} ${b.y} L${b.x+b.w} ${cy} L${x} ${b.y+b.h} L${b.x} ${cy} Z" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);else if(q.w===42)shapes.push(`<circle cx="${x}" cy="${cy}" r="21" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);else{shapes.push(`<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${q.t==="start"||(q.t==="stop"&&nodes.get(id)?.shape==="([")?q.h/2:6}" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);if(q.t==="common")shapes.push(`<path d="M${b.x+9} ${b.y+1} V${b.y+b.h-1} M${b.x+b.w-9} ${b.y+1} V${b.y+b.h-1}" stroke="${stroke}" stroke-width="1.4"/>`)}textAt(x,cy,q.ls,fs,ink,q.t==="decision"?q.w*.72:q.w-24);if(nodes.has(id))painted.add(id);b.begin=begin;b.end=snapshot();return b}
 function line(points,arrow=true){for(let i=1;i<points.length;i++){const a=points[i-1],b=points[i];if(a[0]!==b[0]&&a[1]!==b[1])throw Error("Nonorthogonal");routes.push([a,b])}paths.push(`<path d="${points.map((p,i)=>(i?"L":"M")+p.join(" ")).join(" ")}" stroke="#8492a6" stroke-width="1.7" fill="none" stroke-linejoin="miter"${arrow?' marker-end="url(#arrow)"':""}/>`)}
 function edgeText(label,x,cy,maxW){if(!label)return;const ls=wrap(label,maxW/14-.3),h=ls.length*19+4;labelRects.push({x:x-maxW/2,y:cy-h/2,w:maxW,h,id:label});shapes.push(`<rect x="${x-maxW/2}" y="${cy-h/2}" width="${maxW}" height="${h}" rx="3" fill="#ffffff"/>`);textAt(x,cy,ls,14,"#4b5563",maxW)}
 for(let si=0;si<sections.length;si++){sectionIndex=si;const s=sections[si];if(si){y+=25;shapes.push(`<path d="M26 ${y} H614" stroke="#cbd5e1" stroke-dasharray="4 5"/>`);y+=28;textAt(320,y,[`接续流程 ${references.get(s.start)||""}`],14,"#50637b",440);y+=32}
 for(let ri=0;ri<s.rows.length;ri++){const row=s.rows[ri],q=info(nodes.get(row.id)),cy=y+q.h/2,b=draw(mx,cy,q,row.id);let branchY=cy,branchBottom=cy,firsts=[];
 for(const chain of row.branches){let pb=null;for(let k=0;k<chain.length;k++){const item=chain[k],qq=item.target?refInfo(item.target):info(nodes.get(item.id),true);const gap=k?Math.max(56,wrap(item.edge.label,112/14-.3).length*19+20):0;const sy=k===0?Math.max(branchY,cy):pb.y+pb.h+gap+qq.h/2,sb=draw(sx,sy,qq,item.id||"ref-"+item.target);
 if(k===0)firsts.push({item,sb,sy});else{const st=snapshot();line([[sx,pb.y+pb.h],[sx,sb.y]]);edgeText(item.edge.label,sx+65,(pb.y+pb.h+sb.y)/2,112);record(item.edge,pb,sb,st,snapshot());paintedEdges.add(item.edge.id)}pb=sb;branchBottom=Math.max(branchBottom,sb.y+sb.h)}branchY=branchBottom+82}
 if(firsts.length){const st=snapshot();line([[b.x+b.w,cy],[trunk,cy],[trunk,firsts.at(-1).sy]],false);const tr={begin:st,end:snapshot(),count:firsts.length,source:b,cy,branches:[]};trunks.push(tr);for(const f of firsts){const begin=snapshot();line([[trunk,f.sy],[f.sb.x,f.sy]]);const label=f.item.edge.label;const rows=wrap(label,80/14-.3).length;edgeText(label,338.5,f.sy-(rows*19/2+7),80);record(f.item.edge,b,f.sb,begin,snapshot(),tr);tr.branches.push({edge:f.item.edge.id,sy:f.sy});paintedEdges.add(f.item.edge.id)}}
 const next=s.rows[ri+1],bottom=Math.max(b.y+b.h,branchBottom);if(next){const el=row.primary?.label||"",gap=Math.max(58,wrap(el,116/14-.3).length*19+30),ny=bottom+gap;const begin=snapshot();line([[mx,b.y+b.h],[mx,ny]]);edgeText(el,224,b.y+b.h+gap/2,116);record(row.primary,b,{id:next.id,section:sectionIndex},begin,snapshot());paintedEdges.add(row.primary.id);y=ny}else y=bottom+38
 }}
 // Return symbols are a safe fallback. Prefer direct, non-intersecting orthogonal returns.
 let direct=0;
 const centerY=b=>b.y+b.h/2;
 function collideBox(a,b,q,pad=1){const x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]);return x0<q.x+q.w-pad&&x1>q.x+pad&&y0<q.y+q.h-pad&&y1>q.y+pad}
 function collideLine(a,b,c,d){const ax=Math.min(a[0],b[0]),bx=Math.max(a[0],b[0]),ay=Math.min(a[1],b[1]),by=Math.max(a[1],b[1]),cx=Math.min(c[0],d[0]),dx=Math.max(c[0],d[0]),cy=Math.min(c[1],d[1]),dy=Math.max(c[1],d[1]);if(a[0]===b[0]&&c[0]===d[0])return a[0]===c[0]&&Math.min(by,dy)-Math.max(ay,cy)>1;if(a[1]===b[1]&&c[1]===d[1])return a[1]===c[1]&&Math.min(bx,dx)-Math.max(ax,cx)>1;return ax<=dx&&bx>=cx&&ay<=dy&&by>=cy}
 const directLoops=[];
 // Shorter loops first; leave longer or crossing branches as explicit connectors.
 loops.sort((a,b)=>{const ta=boxes.find(x=>x.id===a.target),tb=boxes.find(x=>x.id===b.target);return Math.abs(centerY(a.from)-centerY(ta||a.from))-Math.abs(centerY(b.from)-centerY(tb||b.from))});
 for(const l of loops){
  const source=l.from,stub=boxes.find(x=>x.id===l.e.to&&x.section===source.section),target=boxes.find(x=>x.id===l.target&&x.section===source.section);
  if(!stub||!target||target===source||centerY(source)<=centerY(target))continue;
  const ignore=new Set([...range(l.begin.routes,l.end.routes),...(l.trunk&&l.trunk.count===1?range(l.trunk.begin.routes,l.trunk.end.routes):[])]);
  const ignoredLabel=new Set(range(l.begin.labelRects,l.end.labelRects));
  const obs=[...boxes.filter(q=>q!==stub&&!hiddenBoxes.has(q)),...labelRects.filter((_,i)=>!ignoredLabel.has(i)&&!hiddenLabelRects.has(i))];
  const existing=routes.filter((_,i)=>!ignore.has(i)&&!hiddenRoutes.has(i));
  const sy=centerY(source),ty=centerY(target),isMain=source.x<300,targetMain=target.x<300;
  const candidates=[];
  for(const side of ["left","right"]){if(side==="left"&&(!isMain||!targetMain))continue;for(const lane of side==="left"?[27,17,7]:[620,630,637]){
    const x0=side==="left"?source.x:source.x+source.w,x1=side==="left"?target.x:target.x+target.w;
    const points=[[x0,sy],[lane,sy],[lane,ty],[x1,ty]].filter((p,i,a)=>!i||p[0]!==a[i-1][0]||p[1]!==a[i-1][1]);
    if(points.some(p=>p[0]<5||p[0]>W-3))continue;
    const segs=points.slice(1).map((p,i)=>[points[i],p]);
    if(segs.some(([a,b])=>obs.some(q=>collideBox(a,b,q))||existing.some(([c,d])=>collideLine(a,b,c,d))))continue;
    // Label is kept beside the vertical return lane; use the free gap above the source when possible.
    let labelPos=null;const label=l.e.label;
    if(label){const maxW=side==="left"?Math.min(94,source.w/2-16):Math.min(100,source.w/2-16);
      const ls=wrap(label,maxW/14-.3),h=ls.length*19+4;
      for(const yy of [source.y-h/2-9,source.y+source.h+h/2+9,sy-h/2-10]){
       const xx=side==="left"?source.x+maxW/2:source.x+source.w-maxW/2;
       const q={x:xx-maxW/2,y:yy-h/2,w:maxW,h};
       if(q.x<0||q.x+q.w>W||q.y<0||q.y+q.h>y||obs.some(o=>q.x<o.x+o.w&&o.x<q.x+q.w&&q.y<o.y+o.h&&o.y<q.y+q.h)||[...segs,...existing].some(([a,b])=>collideBox(a,b,q)))continue;
       labelPos={x:xx,y:yy,w:maxW};break;
      }if(!labelPos)continue;
    }candidates.push({points,labelPos,side});
   }}
  if(!candidates.length)continue;
  const c=candidates[0];hide(stub.begin,stub.end);hiddenBoxes.add(stub);hide(l.begin,l.end);if(l.trunk){const tr=l.trunk;hide(tr.begin,tr.end);tr.branches=tr.branches.filter(b=>b.edge!==l.e.id);tr.count=tr.branches.length;if(tr.count){const st=snapshot();line([[tr.source.x+tr.source.w,tr.cy],[trunk,tr.cy],[trunk,tr.branches.at(-1).sy]],false);tr.begin=st;tr.end=snapshot()}}
  line(c.points);if(c.labelPos)edgeText(l.e.label,c.labelPos.x,c.labelPos.y,c.labelPos.w);direct++;directLoops.push({from:l.e.from,to:l.target});
 }
 // Strip a loop target's circled prefix when every return to it is now a direct arrow.
 const usedLoopTargets=new Set(loops.filter(l=>!hiddenBoxes.has(boxes.find(x=>x.id===l.e.to&&x.section===l.from.section))).map(l=>l.target));
 for(const [num,id] of numbered){if(usedLoopTargets.has(id))continue;for(const b of boxes.filter(q=>q.id===id&&!hiddenBoxes.has(q))){
   for(const i of range(b.begin.texts,b.end.texts))hiddenTexts.add(i);for(const i of range(b.begin.labels,b.end.labels))hiddenLabels.add(i);
   const q=info({...nodes.get(id),label:nodes.get(id).label.replace(/^([①-⑮])\s*/,"")},b.x>300);
   textAt(b.x+b.w/2,b.y+b.h/2,q.ls,fs,colors[q.t][2],q.t==="decision"?b.w*.72:b.w-24);
 }}
 if(painted.size!==nodes.size)throw Error("Lost nodes "+[...nodes.keys()].filter(x=>!painted.has(x)).join(","));
 if(paintedEdges.size!==edges.length)throw Error("Lost edges "+edges.filter(e=>!paintedEdges.has(e.id)).map(e=>e.id).join(","));
 for(const b of boxes.filter(q=>!hiddenBoxes.has(q)))if(b.x<0||b.y<0||b.x+b.w>W||b.y+b.h>y)throw Error("Box outside "+b.id);
 const liveBoxes=boxes.filter(q=>!hiddenBoxes.has(q));for(let i=0;i<liveBoxes.length;i++)for(let j=i+1;j<liveBoxes.length;j++){const a=liveBoxes[i],b=liveBoxes[j];if(a.x<b.x+b.w&&b.x<a.x+a.w&&a.y<b.y+b.h&&b.y<a.y+a.h)throw Error("Node overlap "+a.id+" "+b.id)}
 for(const l of visible(labels,hiddenLabels))if(l.x<0||l.y<0||l.x+l.w>W||l.y+l.h>y)throw Error("Label outside "+l.l);
 for(const [a,b] of visible(routes,hiddenRoutes))for(const q of [...liveBoxes,...visible(labelRects,hiddenLabelRects)]){const x0=Math.min(a[0],b[0]),x1=Math.max(a[0],b[0]),y0=Math.min(a[1],b[1]),y1=Math.max(a[1],b[1]);if(x0<q.x+q.w-1&&x1>q.x+1&&y0<q.y+q.h-1&&y1>q.y+1)throw Error("Line crosses node "+q.id)}
 const H=y+12,svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-labelledby="title"><title id="title">${esc(title)}</title><desc>游戏业务流程图。优先使用直角返回箭头；圆圈编号仅表示无法无交叉布线的循环，B 编号表示接续流程。源文件保留 Mermaid。</desc><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L7 3.5 L0 7 Z" fill="#8492a6"/></marker></defs><rect width="${W}" height="${H}" fill="white"/><g font-family="'Noto Sans CJK SC','Microsoft YaHei','PingFang SC','Heiti SC',sans-serif">${visible(paths,hiddenPaths).join("")}${visible(shapes,hiddenShapes).join("")}${visible(texts,hiddenTexts).join("")}</g></svg>\n`;
 return{svg,stats:{nodes:nodes.size,edges:edges.length,sections:sections.length,width:W,height:H,refs:references.size,directLoops:direct,remainingLoops:loops.length-direct}};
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
