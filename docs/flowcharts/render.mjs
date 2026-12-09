// Rebuild documentation SVG from Mermaid source embedded in Markdown.
// Run from repository root: node docs/flowcharts/render.mjs
function renderOne(source,title,preferLoops=true,inlineTail=false) {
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
 function shortTail(id){const result=[],seen=new Set();while(id&&!seen.has(id)&&result.length<2){const n=nodes.get(id),o=outs(id);if(/^返回\s*[①-⑮]/.test(n.label)||[...markerTargets.values()].includes(id)||o.length>1)return null;seen.add(id);result.push(id);if(!o.length)return result;id=o[0].to}return null}
 function choose(id,trail){return outs(id).filter(e=>!assigned.has(e.to)).sort((a,b)=>(preferLoops?(Number(canLoop(b.to,trail))-Number(canLoop(a.to,trail))):0)||depth(b.to)-depth(a.to)||a.id-b.id)[0]}
 while(pending.length||assigned.size<nodes.size){let id=pending.shift()||[...nodes.keys()].find(x=>!assigned.has(x));if(assigned.has(id))continue;const start=id,rows=[];while(id&&!assigned.has(id)){assigned.set(id,"main");const primary=choose(id,new Set([...rows.map(r=>r.id),id]));rows.push({id,primary,branches:[]});id=primary?.to}sections.push({start,rows});for(const row of rows){for(const e of outs(row.id)){if(e.id===row.primary?.id)continue;let chain=[],id=e.to,prev=e;while(true){const o=outs(id);const tail=inlineTail?shortTail(id):null;if(tail&&tail.length===2&&chain.length<2&&(assigned.has(id)||ins(id).length>1)){for(const tid of tail){chain.push({id:tid,edge:prev});if(!assigned.has(tid))assigned.set(tid,"side");prev=outs(tid)[0]}break}if(!o.length){chain.push({id,edge:prev});if(!assigned.has(id))assigned.set(id,"side");break}if(assigned.has(id)||ins(id).length>1||o.length!==1||chain.length>=2){chain.push({target:id,edge:prev});ref(id);if(!assigned.has(id))pending.push(id);break}chain.push({id,edge:prev});assigned.set(id,"side");prev=o[0];id=prev.to}row.branches.push(chain)}}}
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
 const cleanLabel=n=>n.label.replace(/^([①-⑮])\s*/,"");
 function continuationName(id){const n=nodes.get(id),name=cleanLabel(n),same=[...nodes.values()].filter(x=>!/^返回\s*[①-⑮]/.test(x.label)&&cleanLabel(x)===name);return same.length>1?name+"（"+(same.findIndex(x=>x.id===id)+1)+"）":name}
 function info(n,side=false){const ret=/^返回\s*[①-⑮]/.test(n.label);const t=ret?"ref":n.shape==="{"?"decision":n.shape==="[["?"common":/停止|失败|异常|对账|无法|故障|问题/.test(n.label)?"stop":n.shape==="(["?"start":"action";let ls=ret?[n.label.match(/[①-⑮]/)[0]]:wrap(n.label,t==="decision"?8:10);if(references.has(n.id)&&!ret&&continuationName(n.id)!==cleanLabel(nodes.get(n.id)))ls=wrap((n.label.match(/^[①-⑮]\s*/)?.[0]||"")+continuationName(n.id),t==="decision"?8:10);return{t,ls,h:ret?42:t==="decision"?Math.max(112,ls.length*38+38):Math.max(54,ls.length*lh+24),w:ret?42:side?sw:mw}}
 function refInfo(id){ref(id);const ls=wrap("接续："+continuationName(id),10);return{t:"ref",ls,h:Math.max(54,ls.length*lh+24),w:sw}}
 function textAt(x,cy,ls,size,fill,maxW){const h=size+5;for(let i=0;i<ls.length;i++){const l=ls[i],w=measure(l)*size,yy=cy+(i-(ls.length-1)/2)*h;if(w>maxW+0.01)throw Error("Text too wide "+l);texts.push(`<text x="${x}" y="${yy}" fill="${fill}" font-size="${size}" text-anchor="middle" dominant-baseline="central"${l.length>1?` textLength="${w.toFixed(1)}" lengthAdjust="spacingAndGlyphs"`:""}>${esc(l)}</text>`);labels.push({x:x-w/2,y:yy-size/2,w,h:size,l})}}
 function draw(x,cy,q,id){const begin=snapshot(),[fill,stroke,ink]=colors[q.t],b={x:x-q.w/2,y:cy-q.h/2,w:q.w,h:q.h,id,section:sectionIndex};boxes.push(b);if(q.t==="decision")shapes.push(`<path d="M${x} ${b.y} L${b.x+b.w} ${cy} L${x} ${b.y+b.h} L${b.x} ${cy} Z" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);else if(q.w===42)shapes.push(`<circle cx="${x}" cy="${cy}" r="21" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);else{shapes.push(`<rect x="${b.x}" y="${b.y}" width="${b.w}" height="${b.h}" rx="${q.t==="start"||(q.t==="stop"&&nodes.get(id)?.shape==="([")?q.h/2:6}" fill="${fill}" stroke="${stroke}" stroke-width="1.6"${q.t==="ref"?' stroke-dasharray="5 3"':""}/>`);if(q.t==="common")shapes.push(`<path d="M${b.x+9} ${b.y+1} V${b.y+b.h-1} M${b.x+b.w-9} ${b.y+1} V${b.y+b.h-1}" stroke="${stroke}" stroke-width="1.4"/>`)}textAt(x,cy,q.ls,fs,ink,q.t==="decision"?q.w*.72:q.w-24);if(nodes.has(id))painted.add(id);b.begin=begin;b.end=snapshot();return b}
 function line(points,arrow=true){for(let i=1;i<points.length;i++){const a=points[i-1],b=points[i];if(a[0]!==b[0]&&a[1]!==b[1])throw Error("Nonorthogonal");routes.push([a,b])}paths.push(`<path d="${points.map((p,i)=>(i?"L":"M")+p.join(" ")).join(" ")}" stroke="#8492a6" stroke-width="1.7" fill="none" stroke-linejoin="miter"${arrow?' marker-end="url(#arrow)"':""}/>`)}
 function edgeText(label,x,cy,maxW){if(!label)return;const ls=wrap(label,maxW/14-.3),h=ls.length*19+4;labelRects.push({x:x-maxW/2,y:cy-h/2,w:maxW,h,id:label});shapes.push(`<rect x="${x-maxW/2}" y="${cy-h/2}" width="${maxW}" height="${h}" rx="3" fill="#ffffff"/>`);textAt(x,cy,ls,14,"#4b5563",maxW)}
 for(let si=0;si<sections.length;si++){sectionIndex=si;const s=sections[si];if(si)y+=70;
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
 // Route remaining joins and return connectors using the existing branch's last
 // straight segment. Never cross another line, node or edge label. Keep a
 // named continuation rather than a long or confusing multi-bend detour.
 const eq=(a,b)=>a[0]===b[0]&&a[1]===b[1];
 function simplify(points){const out=[];for(const p of points){if(out.length&&eq(out.at(-1),p))continue;while(out.length>=2){const a=out.at(-2),b=out.at(-1);if(a[0]===b[0]&&b[0]===p[0]||a[1]===b[1]&&b[1]===p[1])out.pop();else break}out.push(p)}return out}
 function extendEdge(v,stub,target){
  const last=routes[v.end.routes-1];if(!last||hiddenRoutes.has(v.end.routes-1)||!target||target===stub)return false;
  const [before,p]=last,dx=Math.sign(p[0]-before[0]),dy=Math.sign(p[1]-before[1]);if(!dx&&!dy)return false;
  const start=[p[0]+dx*9,p[1]+dy*9];
  const obs=[...boxes.filter(q=>q!==stub&&!hiddenBoxes.has(q)),...visible(labelRects,hiddenLabelRects)];
  const old=visible(routes,hiddenRoutes);
  function safe(a,b){if(eq(a,b))return true;if(a[0]!==b[0]&&a[1]!==b[1])return false;
   if(Math.min(a[0],b[0])<6||Math.max(a[0],b[0])>W-6||Math.min(a[1],b[1])<12||Math.max(a[1],b[1])>y+5)return false;
   if(obs.some(q=>collideBox(a,b,q)))return false;
   return !old.some(([c,d])=>collideLine(a,b,c,d));
  }
  if(!safe(p,start))return false;
  const ty=centerY(target),tx=target.x+target.w/2,n=nodes.get(target.id);
  if(Math.abs(ty-start[1])>1150)return false;
  const ports=[];
  for(const side of [-1,1]){
   const x=side<0?target.x:target.x+target.w;
   for(const offset of n?.shape==="{"||target.w===42?[0]:[0,-14,14]){
    const end=[x,ty+offset],near=[x+side*9,ty+offset];if(safe(near,end))ports.push({near,end,axis:0});
   }
  }
  for(const side of [-1,1]){const yy=side<0?target.y:target.y+target.h;const end=[tx,yy],near=[tx,yy+side*9];if(safe(near,end))ports.push({near,end,axis:1})}
  if(!ports.length)return false;
  // Sparse grid: only use clear channels just outside objects and existing lines.
  const minY=Math.max(12,Math.min(start[1],ty)-120),maxY=Math.min(y+5,Math.max(start[1],ty)+120);
  const xs=new Set([7,17,27,36,280,298,310,365,620,630,634,start[0]]),ys=new Set([start[1],minY,maxY]);
  function addX(x){if(x>=6&&x<=W-6)xs.add(x)}
  function addY(yy){if(yy>=minY&&yy<=maxY)ys.add(yy)}
  for(const o of obs){addX(o.x-8);addX(o.x+o.w+8);addY(o.y-8);addY(o.y+o.h+8)}
  for(const [a,b] of old){for(const p of [a,b]){addX(p[0]-8);addX(p[0]+8);addY(p[1]-8);addY(p[1]+8)}}
  for(const g of ports){addX(g.near[0]);addY(g.near[1])}
  const xx=[...xs].filter(x=>x>=6&&x<=W-6).sort((a,b)=>a-b),yy=[...ys].sort((a,b)=>a-b);
  const nx=xx.length,ny=yy.length,sx=xx.indexOf(start[0]),sy=yy.indexOf(start[1]);
  const goals=new Map();for(const g of ports){const i=xx.indexOf(g.near[0]),j=yy.indexOf(g.near[1]);if(i>=0&&j>=0){const k=i*ny+j;if(!goals.has(k))goals.set(k,[]);goals.get(k).push(g)}}
  if(!goals.size||sx<0||sy<0)return false;
  const heap=[],dist=new Map(),prev=new Map(),states=new Map(),cache=new Map();
  function push(a){let i=heap.length;heap.push(a);while(i){const j=(i-1)>>1;if(heap[j].f<=a.f)break;heap[i]=heap[j];i=j;heap[i]=a}}
  function pop(){const t=heap[0],a=heap.pop();if(heap.length){let i=0;heap[0]=a;while(true){let j=2*i+1;if(j>=heap.length)break;if(j+1<heap.length&&heap[j+1].f<heap[j].f)j++;if(heap[i].f<=heap[j].f)break;[heap[i],heap[j]]=[heap[j],heap[i]];i=j}}return t}
  const heuristic=(i,j)=>Math.min(...ports.map(g=>Math.abs(xx[i]-g.near[0])+Math.abs(yy[j]-g.near[1])));
  const key=(i,j,dir,bends)=>(((i*ny+j)*2+dir)*6+bends);
  const first=key(sx,sy,dx?0:1,0);dist.set(first,0);states.set(first,[sx,sy,dx?0:1,0]);push({key:first,g:0,f:heuristic(sx,sy)});
  let result=null,steps=0;
  while(heap.length&&steps++<42000){
   const a=pop();if(dist.get(a.key)!==a.g)continue;
   const [i,j,dir,bends]=states.get(a.key);
   const at=[xx[i],yy[j]],glist=goals.get(i*ny+j)||[];
   for(const g of glist){const total=bends+(g.axis!==dir?1:0);if(total>4)continue;const cost=a.g+9+(g.axis!==dir?70:0);if(!result||cost<result.cost)result={key:a.key,g,cost,bends:total}}
   if(result&&heap[0]?.f>=result.cost)break;
   if(a.g>1950)continue;
   for(const [ii,jj,nd] of [[i-1,j,0],[i+1,j,0],[i,j-1,1],[i,j+1,1]]){
    if(ii<0||ii>=nx||jj<0||jj>=ny)continue;
    const nb=bends+(nd!==dir?1:0);if(nb>4)continue;
    const to=[xx[ii],yy[jj]],len=Math.abs(to[0]-at[0])+Math.abs(to[1]-at[1]);if(!len)continue;
    const u=i*ny+j,w=ii*ny+jj,ck=Math.min(u,w)*nx*ny+Math.max(u,w);
    let pass=cache.get(ck);if(pass===undefined){pass=safe(at,to);cache.set(ck,pass)}if(!pass)continue;
    const ng=a.g+len+(nd!==dir?70:0),k=key(ii,jj,nd,nb);if(ng>=(dist.get(k)??Infinity))continue;
    dist.set(k,ng);states.set(k,[ii,jj,nd,nb]);prev.set(k,a.key);push({key:k,g:ng,f:ng+heuristic(ii,jj)})
   }
  }
  if(!result)return false;
  const pts=[];for(let k=result.key;k!==undefined;k=prev.get(k)){const [i,j]=states.get(k);pts.push([xx[i],yy[j]])}
  const points=simplify([p,...pts.reverse(),result.g.end]);
  const total=points.slice(1).reduce((sum,q,i)=>sum+Math.abs(q[0]-points[i][0])+Math.abs(q[1]-points[i][1]),0);
  if(points.length>6||total>Math.min(1550,Math.abs(ty-start[1])+620)||points.length<2)return false;
  // Verify the simplified result and refuse accidental self intersections.
  const ss=points.slice(1).map((q,i)=>[points[i],q]);
  if(ss.some(([a,b])=>!safe(a,b)))return false;
  for(let i=0;i<ss.length;i++)for(let j=i+2;j<ss.length;j++)if(collideLine(...ss[i],...ss[j]))return false;
  hide(stub.begin,stub.end);hiddenBoxes.add(stub);
  // Keep the existing labelled branch, but its arrow now terminates at the actual destination.
  for(const pi of range(v.begin.paths,v.end.paths))if(!hiddenPaths.has(pi))paths[pi]=paths[pi].replace(' marker-end="url(#arrow)"','');
  line(points);return true;
 }
 const joins=[];
 for(const v of visualEdges.values()){
  const isLoop=/^返回\s*[①-⑮]/.test(nodes.get(v.e.to).label);
  const stubId=isLoop?v.e.to:"ref-"+v.e.to;
  const stub=boxes.includes(v.to)&&v.to.id===stubId&&!hiddenBoxes.has(v.to)?v.to:boxes.find(q=>q.id===stubId&&q.section===v.from.section&&!hiddenBoxes.has(q));
  if(!isLoop&&stub!==v.to)continue;
  if(!stub)continue;
  const targetId=isLoop?numbered.get(nodes.get(v.e.to).label.match(/[①-⑮]/)[0]):v.e.to;
  const targets=boxes.filter(q=>q.id===targetId&&!hiddenBoxes.has(q)).sort((a,b)=>Math.abs(centerY(a)-centerY(stub))-Math.abs(centerY(b)-centerY(stub)));
  if(targets.length)joins.push({v,stub,target:targets[0],isLoop});
 }
 joins.sort((a,b)=>Math.abs(centerY(a.target)-centerY(a.stub))-Math.abs(centerY(b.target)-centerY(b.stub)));
 let directJoins=0;
 for(const j of joins){if(hiddenBoxes.has(j.stub))continue;if(extendEdge(j.v,j.stub,j.target)){if(j.isLoop)direct++;else directJoins++}}
 const remainingJoins=boxes.filter(q=>q.id.startsWith("ref-")&&!hiddenBoxes.has(q)).length;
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
 const H=y+12,svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-labelledby="title"><title id="title">${esc(title)}</title><desc>游戏业务流程图。优先使用直角返回箭头；圆圈编号只用于不适合直接回线的循环，必要的分段接续使用实际业务名称。源文件保留 Mermaid。</desc><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L7 3.5 L0 7 Z" fill="#8492a6"/></marker></defs><rect width="${W}" height="${H}" fill="white"/><g font-family="'Noto Sans CJK SC','Microsoft YaHei','PingFang SC','Heiti SC',sans-serif">${visible(paths,hiddenPaths).join("")}${visible(shapes,hiddenShapes).join("")}${visible(texts,hiddenTexts).join("")}</g></svg>\n`;
 return{svg,stats:{nodes:nodes.size,edges:edges.length,sections:sections.length,width:W,height:H,refs:remainingJoins,directJoins,directLoops:direct,remainingLoops:loops.length-direct,duplicatedNodes:liveBoxes.filter(q=>nodes.has(q.id)&&!/^返回\s*[①-⑮]/.test(nodes.get(q.id).label)).length-new Set(liveBoxes.filter(q=>nodes.has(q.id)&&!/^返回\s*[①-⑮]/.test(nodes.get(q.id).label)).map(q=>q.id)).size}};
}
// Compare two spine choices, prioritising actual readability rather than merely
// eliminating connectors at the price of long, tangled routes.
function renderArena(source,title) {
 const main=title==="竞技场",W=760,H=main?2880:685;
 const layout=main?{A:[220,45,220,54],B:[220,120,220,70],C:[220,205,220,80],D:[220,305,220,74],E:[220,640,230,112],G:[540,640,230,128],H:[540,470,230,112],H3:[540,355,220,74],I:[540,785,220,70],J:[540,930,230,126],K:[540,1070,220,74],H2:[540,1190,220,76],F:[220,785,220,94],T:[220,1100,220,70],U:[220,1245,230,112],P:[540,1300,220,70],X:[540,1420,220,74],Q1:[220,1400,230,112],QA:[220,1560,230,112],QC:[220,1710,230,112],SWQ:[220,1860,220,70],QB:[220,2000,220,70],QR:[220,2140,230,112],QS:[220,2280,220,70],N:[220,2420,220,74],O:[220,2560,230,112],Q:[220,2690,220,74],Z:[220,2800,220,54],QN:[540,1560,230,112],SN:[540,1700,220,70],W:[540,1840,220,60],QX:[540,1980,220,74],M:[540,2280,220,74]}:{A:[220,55,220,58],B:[220,190,230,120],C:[220,340,220,78],E:[220,475,230,124],F:[220,625,220,74],D:[540,190,220,78],X:[540,475,220,90]};
 const routes=main?[
 ["A","B","B","T",[]],["B","C","B","T",[]],["C","D","B","T",[]],["D","E","B","T",[]],["E","F","B","T",[],[253,713]],["E","G","R","L",[],[380,624]],["G","H","T","B",[],[568,550]],["H","H3","T","B",[],[568,403]],["H","D","L","R2",[[375,470],[375,325]],[400,454]],["G","I","B","T",[],[568,725]],["I","J","B","T",[]],["J","D","R","R",[[730,930],[730,305]],[681,912]],["J","K","B","T",[],[584,1013]],["J","H2","L","L",[[410,930],[410,1190]],[374,912]],["F","T","B","T",[]],["T","U","B","T",[]],["U","Q1","B","T",[],[250,1322]],["U","P","R","L",[[370,1245],[370,1300]],[352,1226]],["P","T","T","R",[[540,1240],[400,1240],[400,1100]],[360,1150]],["P","X","B","T",[],[590,1359]],["Q1","QA","B","T",[],[250,1480]],["Q1","QN","R","T",[[380,1400],[380,1480],[540,1480]],[360,1440]],["QA","QB","L","L",[[60,1560],[60,2000]],[82,1600]],["QA","QC","B","T",[],[250,1635]],["QC","SWQ","B","T",[],[250,1795]],["QC","W","R","L",[[400,1710],[400,1840]],[430,1780]],["SWQ","QB","B","T",[]],["QB","QR","B","T",[]],["QR","QS","B","T",[],[250,2220]],["QR","QX","R","L",[[380,2140],[380,1980]],[420,2060]],["QS","N","B","T",[]],["QN","SN","B","T",[],[568,1640]],["QN","W","R","R",[[700,1560],[700,1840]],[672,1620]],["SN","W","B","T",[]],["W","M","B","R",[[540,1900],[730,1900],[730,2280]],[]],["M","N","L","R",[[410,2280],[410,2420]],[]],["N","O","B","T",[]],["O","D","L","L",[[26,2560],[26,305]],[75,2543]],["O","Q","B","T",[],[250,2634]],["Q","Z","B","T",[]]
 ]:[["A","B","B","T",[]],["B","C","B","T",[],[250,278]],["B","D","R","L",[],[380,174]],["C","E","B","T",[]],["E","F","B","T",[],[253,554]],["E","X","R","L",[],[380,458]]];
 const esc=s=>String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;");
 const nodes=new Map(),edges=new Map(),nodeRe=/^([A-Z][A-Z0-9]*)(?:(\(\[|\[\[|\[|\{)"([^"]*)"(\]\)|\]\]|\]|\}))?$/;
 function parse(raw){const m=raw.trim().match(nodeRe);if(!m)throw Error("Unsupported arena node "+raw);if(m[2]){const item={shape:m[2],label:m[3]};if(nodes.has(m[1])&&JSON.stringify(nodes.get(m[1]))!==JSON.stringify(item))throw Error("Conflicting arena node");nodes.set(m[1],item)}return m[1]}
 for(const raw of source.split("\n").map(x=>x.trim()).filter(x=>x.includes("-->"))){const m=raw.match(/^(.*?)\s*-->\s*(?:\|([^|]+)\|)?\s*(.*?)$/);if(!m)throw Error(raw);const key=parse(m[1])+">"+parse(m[3]);if(edges.has(key))throw Error("Duplicate arena edge "+key);edges.set(key,m[2]||"")}
 if(nodes.size!==Object.keys(layout).length||edges.size!==routes.length||[...nodes.keys()].some(id=>!layout[id]))throw Error("Arena layout no longer matches source");
 const bounds=Object.entries(layout).map(([id,[x,y,w,h]])=>({id,x:x-w/2,y:y-h/2,w,h}));
 function port(id,p){const [x,y,w,h]=layout[id];return p==="R2"?[x+w/2,y+20]:p==="R"?[x+w/2,y]:p==="L"?[x-w/2,y]:p==="T"?[x,y-h/2]:[x,y+h/2]}
 const colors={action:["#eaf1fa","#829aba","#294464"],decision:["#fff3d8","#c4a05e","#674c20"],start:["#e5f2e8","#729d7e","#285b3b"],stop:["#fbe9e7","#c78a83","#793c36"]};
 const measure=s=>Array.from(s).reduce((a,c)=>a+(/[ -~]/.test(c)?(c===" "?0.34:0.58):1),0);
 const text=(ls,x,y,size,ink,maxW)=>ls.map((l,i)=>{let w=measure(l)*size;if(w>maxW)throw Error("Arena label too wide "+l);return `<text x="${x}" y="${y+(i-(ls.length-1)/2)*(size+5)}" font-size="${size}" text-anchor="middle" dominant-baseline="central" fill="${ink}"${l.length>1?` textLength="${w.toFixed(1)}" lengthAdjust="spacingAndGlyphs"`:""}>${esc(l)}</text>`}).join("");
 const paths=[],shapes=[],edgeLabels=[],segments=[],used=new Set();
 function hits(a,b,q){const loX=Math.min(a[0],b[0]),hiX=Math.max(a[0],b[0]),loY=Math.min(a[1],b[1]),hiY=Math.max(a[1],b[1]);return loX<q.x+q.w-1&&hiX>q.x+1&&loY<q.y+q.h-1&&hiY>q.y+1}
 for(const [from,to,p1,p2,via,labelPos] of routes){const key=from+">"+to;if(!edges.has(key)||used.has(key))throw Error("Missing/multiple arena edge "+key);used.add(key);const pts=[port(from,p1),...via,port(to,p2)];
 for(let i=1;i<pts.length;i++){let a=pts[i-1],b=pts[i];if(a[0]!==b[0]&&a[1]!==b[1])throw Error("Diagonal "+key);if(bounds.some(q=>hits(a,b,q)))throw Error("Arena line crosses node "+key);segments.push({a,b,key})}
 paths.push(`<path data-edge="${from}-${to}" d="${pts.map((p,i)=>(i?"L":"M")+p.join(" ")).join(" ")}" fill="none" stroke="#8492a6" stroke-width="1.7" stroke-linejoin="miter" marker-end="url(#arrow)"/>`);
 const label=edges.get(key);if(label){if(!labelPos)throw Error("Missing label position "+key);const [x,y]=labelPos,w=measure(label)*14+8,h=21;edgeLabels.push({key,x:x-w/2,y:y-h/2,w,h,svg:text([label],x,y,14,"#4b5563",w)})}}
 function cross(a,b,c,d){const ax=Math.min(a[0],b[0]),bx=Math.max(a[0],b[0]),ay=Math.min(a[1],b[1]),by=Math.max(a[1],b[1]),cx=Math.min(c[0],d[0]),dx=Math.max(c[0],d[0]),cy=Math.min(c[1],d[1]),dy=Math.max(c[1],d[1]);if(a[0]===b[0]&&c[0]===d[0])return a[0]===c[0]&&Math.min(by,dy)>Math.max(ay,cy);if(a[1]===b[1]&&c[1]===d[1])return a[1]===c[1]&&Math.min(bx,dx)>Math.max(ax,cx);return a[0]===b[0]?cx<a[0]&&a[0]<dx&&ay<c[1]&&c[1]<by:ax<c[0]&&c[0]<bx&&cy<a[1]&&a[1]<dy}
 for(let i=0;i<segments.length;i++)for(let j=i+1;j<segments.length;j++){const a=segments[i],b=segments[j];if(a.key!==b.key&&cross(a.a,a.b,b.a,b.b))throw Error("Arena edge crossing "+a.key+" "+b.key)}
 for(const l of edgeLabels){if(l.x<0||l.x+l.w>W||l.y<0||l.y+l.h>H||bounds.some(q=>l.x<q.x+q.w&&l.x+l.w>q.x&&l.y<q.y+q.h&&l.y+l.h>q.y)||segments.some(s=>hits(s.a,s.b,l)))throw Error("Arena label conflict "+l.key);shapes.push(l.svg)}
 for(const [id,n] of nodes){const [x,y,w,h]=layout[id],lines=n.label.split(/<br\s*\/?>/),kind=n.shape==="{"?"decision":n.shape==="(["?(/故障|对账|异常|回执不明|停止/.test(n.label)?"stop":"start"):"action";const [fill,stroke,ink]=colors[kind],b=bounds.find(b=>b.id===id);
 if(kind==="decision")shapes.push(`<path data-node="${id}" d="M${x} ${b.y} L${b.x+w} ${y} L${x} ${b.y+h} L${b.x} ${y} Z" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);
 else{shapes.push(`<rect data-node="${id}" x="${b.x}" y="${b.y}" width="${w}" height="${h}" rx="${n.shape==="(["?h/2:6}" fill="${fill}" stroke="${stroke}" stroke-width="1.6"/>`);if(n.shape==="[[")shapes.push(`<path d="M${b.x+9} ${b.y+1} V${b.y+h-1} M${b.x+w-9} ${b.y+1} V${b.y+h-1}" stroke="${stroke}" stroke-width="1.4"/>`)}
 if(lines.length*23>h-10)throw Error("Arena label height "+id);shapes.push(text(lines,x,y,18,ink,kind==="decision"?w*.7:w-28))}
 for(const a of bounds){if(a.x<0||a.x+a.w>W||a.y<0||a.y+a.h>H)throw Error("Arena node out of bounds");for(const b of bounds)if(a.id<b.id&&a.x<b.x+b.w&&a.x+a.w>b.x&&a.y<b.y+b.h&&a.y+a.h>b.y)throw Error("Arena node overlap")}
 return{svg:`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-labelledby="title"><title id="title">${esc(title)}</title><desc>手工业务布局。每条连线对应 Mermaid 中的明确来源及目标。</desc><defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="3.5" orient="auto" markerUnits="userSpaceOnUse"><path d="M0 0 L7 3.5 L0 7 Z" fill="#8492a6"/></marker></defs><rect width="${W}" height="${H}" fill="white"/><g font-family="'Noto Sans CJK SC','Microsoft YaHei','PingFang SC','Heiti SC',sans-serif">${paths.join("")}${shapes.join("")}</g></svg>\n`,stats:{nodes:nodes.size,edges:used.size,manualLayout:true}};
}
function render(source,title){
 if(title==='竞技场'||title==='竞技场补旗')return renderArena(source,title);
 const candidates=[];for(const preferLoops of [true,false])for(const inlineTail of [false,true])candidates.push(renderOne(source,title,preferLoops,inlineTail));
 const score=r=>r.stats.refs*125+r.stats.remainingLoops*125+r.stats.sections*20+r.stats.height/95+r.stats.duplicatedNodes*9;
 return candidates.sort((a,b)=>score(a)-score(b))[0];
}
export { render };

import {readFileSync,writeFileSync,mkdirSync,readdirSync} from 'node:fs';
import {join} from 'node:path';
const dir='docs/flowcharts',check=process.argv.includes('--check');
if(!check)mkdirSync(join(dir,'assets'),{recursive:true});
let count=0,failed=false;
const maintenance='docs/maintenance';
const sources=[{file:join(dir,'common.md'),name:'common'},...readdirSync(maintenance).filter(f=>f.endsWith('.md')).map(f=>({file:join(maintenance,f),name:f==='community_checkin.md'?'community':f.slice(0,-3)}))];
// Git checkout can use CRLF on Windows; compare logical text, not checkout EOL.
const readText=file=>readFileSync(file,'utf8').replace(/\r\n/g,'\n');
const generated=new Set();
for(const {file,name} of sources){
 const md=readText(file);let i=0;
 for(const match of md.matchAll(/```mermaid\n([\s\S]*?)```/g)){
  i++;count++;const filename=name+(name==='common'||name==='arena'&&i>1?'-'+i:'')+'.svg';
  const title=name==='common'?["自动战斗流程","资源补充流程","返回大厅","多任务连续执行"][i-1]:name==='arena'&&i===2?'竞技场补旗':md.split('\n')[0].replace(/^# /,'');
  if(generated.has(filename))throw Error('重复流程图：'+filename);
  generated.add(filename);
  const r=render(match[1],title),p=join(dir,'assets',filename);
  if(check){try{if(readText(p)!==r.svg)throw Error('内容不同')}catch(e){console.error(p,e.message);failed=true;}}else writeFileSync(p,r.svg);
  console.log(filename,r.stats);
 }
}
if(!count)throw Error('未找到 Mermaid 流程图');
if(check){for(const file of readdirSync(join(dir,'assets')).filter(f=>f.endsWith('.svg'))){if(!generated.has(file)){console.error('无对应源码的 SVG：'+file);failed=true}}}
console.log('检查/生成流程图：'+count+' 张');
if(failed)process.exitCode=1;
