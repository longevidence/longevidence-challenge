/* The canvas is a projection of /api/kb/graph. Only recorded links are drawn.
   Cluster shapes and positions are layout aids, never inferred relationships. */
(() => {
  const $ = selector => document.querySelector(selector);
  if (!$('.atlas')) return;
  const canvas = $('canvas'), ctx = canvas.getContext('2d'), tip = $('#preview');
  const input = $('.finder input'), results = $('#matches'), message = $('#message');
  const num = n => n.toLocaleString('en-US');
  const cut = (s,n) => s.length>n ? s.slice(0,n-1).trimEnd()+'…' : s;
  const entry = n => '/knowledge?id='+encodeURIComponent(n.id);
  const el = (tag,text) => {const e=document.createElement(tag); e.textContent=text; return e};
  const PI = Math.PI, clamp = (x,lo,hi) => Math.min(hi,Math.max(lo,x));
  const groups = [
    // Category, color, desktop and portrait center, radius, label direction.
    ['GEO datasets','#008c71',[210,194,163,125,-1],[159,158,129,114,-1]],
    ['Publications','#4373dc',[556,154,158,116,-1],[395,248,125,115,-1]],
    ['Clinical studies','#ea6247',[885,198,142,117,-1],[167,427,125,107,-1]],
    ['Sources','#788496',[532,410,142,107,-1],[395,516,114,106,-1]],
    ['Assays & screens','#924bd3',[200,484,121,111,1],[148,688,112,102,1]],
    ['Single-cell data','#df8c0c',[433,638,106,82,1],[379,787,106,92,1]],
    ['Aging collections','#d8478a',[658,626,86,75,1],[144,941,86,75,1]],
    ['Research questions','#129cba',[807,421,77,64,-1],[396,1052,81,73,1]],
    ['Claims & submissions','#63a130',[951,558,93,98,1],[145,1195,94,85,1]],
    ['Research activity','#96604d',[688,500,58,50,1],[144,1050,63,52,1]]
  ].map(([label,color,wide,tall],id)=>({id,label,color,wide,tall,active:true,items:[]}));
  function category(n) {
    if (n.catalog==='GEO') return 0;
    if (n.kind==='paper') return 1;
    if (n.kind==='study') return 2;
    if (n.kind==='source') return 3;
    if (n.catalog==='annotate.bio') return 4;
    if (n.catalog==='CELLxGENE') return 5;
    if (n.kind==='collection'||n.kind==='dataset') return 6;
    if (['claim','submission','card'].includes(n.kind)) return 8;
    return n.kind==='question'?7:9;
  }
  function relation(r) {
    if (['described_by','reports_results_in'].includes(r)) return 'paper';
    if (['catalogues','listed_as','same_accession','part_of','benchmarks','uses_assay','raw_location','processed_location'].includes(r)) return 'catalog';
    return 'evidence';
  }
  let nodes, links, visible, edges, points, segments, targets=[], width,height,portrait;
  let scale=1, fitScale=1, ox=0,oy=0, level, hover=null, pinned=false, frame;
  const projections=new Map();
  let motionTimer;
  const initial=new URLSearchParams(location.search);
  let mode='all',species='all',anim=0,kind=initial.get('kind')||'';
  function filters(){
    const args=new URLSearchParams();
    if(input.value.trim())args.set('q',input.value.trim());
    if(kind)args.set('kind',kind);
    if(initial.get('semantic')==='1')args.set('semantic','1');
    if($('#linked').checked)args.set('linked','1');
    if(mode!=='all')args.set('rel',mode);
    if(species!=='all')args.set('species',species);
    if(groups.some(g=>!g.active))args.set('layers',groups.filter(g=>g.active).map(g=>g.id).join(',')||'none');
    return args;
  }
  function listURL(){
    const args=filters();args.set('view','list');return '?'+args;
  }
  function remember(){
    $('#to-list').href=listURL();
    const args=filters();args.set('view','map');
    history.replaceState(null,'','?'+args);
  }
  $('.finder').onsubmit=e=>{e.preventDefault();location.href=listURL()};
  const pointers=new Map();
  function matchesSpecies(n) {
    if (species==='all') return true;
    const s=n.organism||'';
    const human=/human|homo sapiens/i.test(s),mouse=/mouse|mus musculus/i.test(s);
    return n.kind==='dataset' && !!s && (species==='human'?human:species==='mouse'?mouse:!human&&!mouse);
  }
  function apply(resetView=true) {
    hide();
    for (const n of nodes) {
      n.detailPoint=n.overviewPoint=null;
      n.eligible=n.group.active && (!kind||kind===n.kind) && matchesSpecies(n);
      n.degree=0;
    }
    if(species!=='all' && !kind) {
      // Preserve direct evidence for matching datasets without including unrelated datasets.
      for(const [a,,b] of links) {
        if(a.kind==='dataset' && a.eligible && b.kind!=='dataset' && b.group.active) b.eligible=true;
        if(b.kind==='dataset' && b.eligible && a.kind!=='dataset' && a.group.active) a.eligible=true;
      }
    }
    edges=links.filter(([a,r,b])=>a.eligible && b.eligible && (mode==='all'||mode===relation(r)));
    for (const [a,,b] of edges) {a.degree++;b.degree++}
    visible=nodes.filter(n=>n.eligible && (n.degree || (mode==='all'&&!$('#linked').checked)));
    for(const g of groups) g.items=[];
    for(const n of visible) n.group.items.push(n);
    for(const g of groups) {
      g.count.textContent=num(g.active ? g.items.length : g.total);
      g.input.checked=g.active;
      g.items.sort((a,b)=>b.degree-a.degree || a.index-b.index);
    }
    $('#total').textContent=num(visible.length);
    $('#edges').textContent=num(edges.length);
    message.hidden=!!visible.length;
    message.textContent='No matches. Reset filters to see all records.';
    $('#to-list').href=listURL();
    $('#kind-note').textContent=kind?'Showing '+kind+' records. Reset to include all types.':'';
    layout();
    if(resetView) fit();
    else draw();
  }

  // Pack small groups along a golden-angle spiral. A stable position for each
  // parent keeps the object under the cursor as a group separates on zoom.
  function shape(a,i) {
    return 1+.067*Math.sin(3*a+i)+.046*Math.cos(5*a-i)+.026*Math.sin(8*a+2*i);
  }
  function facet(n) {
    const parts=n.summary.split(' · ');
    if(n.catalog==='GEO')return [n.organism,parts[2]?.split(';')[0]].filter(Boolean).join(' · ');
    if(n.catalog==='PubMed')return parts[1]||'PubMed';
    if(n.catalog==='ClinicalTrials.gov')return parts[3]||parts[2]||n.status;
    if(n.kind==='source')return n.title.split('/')[0].split(':')[0];
    return n.catalog||n.kind;
  }
  function layout() {
    for (const g of groups) {
      let [x,y,rx,ry,side]=portrait?g.tall:g.wide;
      const count=g.items.length;
      const size=Math.max(.24,Math.min(1,Math.sqrt(count/Math.min(160,g.total))));
      rx*=size; ry*=size;
      const batch=Math.max(1,Math.ceil(count/(portrait?240:440)));
      const solo=batch===1?count:Math.min(count,18);
      const packs=g.items.slice(0,solo).map(n=>[n]);
      const byFacet=new Map();
      for(const item of g.items.slice(solo)){
        const key=facet(item);
        if(!byFacet.has(key))byFacet.set(key,[]);
        byFacet.get(key).push(item);
      }
      for(const items of byFacet.values())
        for(let i=0;i<items.length;i+=batch) packs.push(items.slice(i,i+batch));
      const n=packs.length;
      const gap=Math.min(19,Math.sqrt(rx*ry/Math.max(1,n))*1.65);
      Object.assign(g,{x,y,rx,ry,side,gap,buckets:[]});
      // Nearby records are grouped for rendering only. Keep the highest degree
      // entries individually addressable even in the overview.
      for(let k=0;k<n;k++) {
        const a=k*2.39996323+g.id+.22*Math.sin(k*17)/Math.sqrt(k+1);
        const rad=(Math.sqrt(k+.25)+.14*Math.sin(k*4))/Math.sqrt(n)*shape(a,g.id);
        const members=packs[k];
        const bucket={x:x+Math.cos(a)*rx*rad,y:y+Math.sin(a)*ry*rad,members,group:g,gap};
        members.forEach((v,i)=>{
          const phi=i*2.39996323, d=members.length===1 ? 0 : .46*gap*Math.sqrt((i+.3)/members.length);
          v.x=bucket.x+Math.cos(phi)*d;v.y=bucket.y+Math.sin(phi)*d;
          v.gap=gap/Math.sqrt(members.length);v.bucket=bucket;
        });
        g.buckets.push(bucket);

      }
    }
    projections.clear();
    level=null;
  }
  function projection(detail) {
    if(projections.has(detail)) return projections.get(detail);
    const points=[];
    for (const g of groups) for(const b of g.buckets) {
      const sets=detail ? b.members.map(n=>[n]) : [b.members];
      for(const members of sets) {
        const pos=detail?members[0]:b;
        const p={x:pos.x,y:pos.y,gap:pos.gap,members,group:g,neighbors:new Set(),degree:0};
        points.push(p);
        for(const n of members) n[detail ? "detailPoint" : "overviewPoint"]=p;
      }
    }
    const bundled=new Map();
    for(const [a,r,b] of edges) {
      const src=detail?a.detailPoint:a.overviewPoint,dst=detail?b.detailPoint:b.overviewPoint;
      src.degree++;dst.degree++;
      if(src===dst) continue;
      src.neighbors.add(dst);dst.neighbors.add(src);
      const k=src.members[0].index*nodes.length+dst.members[0].index;
      if(!bundled.has(k)) bundled.set(k,{src,dst,count:0,rel:r});
      bundled.get(k).count++;
    }
    const view={detail,points,segments:[...bundled.values()]};
    projections.set(detail,view);
    return view;
  }
  function resize() {
    const rect=canvas.getBoundingClientRect();
    width=rect.width;height=rect.height;
    portrait=width<height*.8;
    if(nodes) {layout();fit()}
  }
  function fit() {
    hide(); anim++;
    const active=groups.filter(g=>g.items.length);
    if(!active.length) return draw();
    const l=Math.min(...active.map(g=>g.x-1.13*g.rx)),r=Math.max(...active.map(g=>g.x+1.13*g.rx));
    const t=Math.min(...active.map(g=>g.y-1.15*g.ry)),b=Math.max(...active.map(g=>g.y+1.15*g.ry));
    fitScale=Math.max(.15,Math.min((width-42)/(r-l),(height-108)/(b-t),4));
    scale=fitScale;
    ox=width/2-(l+r)*scale/2;
    oy=height/2-12-(b+t)*scale/2;
    draw();
  }
  const screenX=n=>n.x*scale+ox,screenY=n=>n.y*scale+oy;
  // Move at CSS pixel resolution on high-density screens. Repaint at full
  // resolution after the final input, including momentum and pinch gestures.
  function moving() {
    clearTimeout(motionTimer);
    motionTimer=setTimeout(()=>{motionTimer=null;draw()},130);
    draw();
  }
  function zoom(x,y,ratio) {
    if(!visible?.length)return;
    anim++;hide();
    const next=clamp(scale*ratio,fitScale*.6,Math.max(16,fitScale*12));
    ox=x-(x-ox)*next/scale;oy=y-(y-oy)*next/scale;scale=next;moving();
  }
  function focus(p,z,done) {
    hide();
    const seq=++anim,from=[ox,oy,scale],start=performance.now();
    const duration=matchMedia('(prefers-reduced-motion: reduce)').matches?0:320;
    const dest=[width/2-p.x*z,height*.45-p.y*z,z];
    function move(now) {
      if(seq!==anim)return;
      const f=duration?1-(1-Math.min(1,(now-start)/duration))**3:1;
      [ox,oy,scale]=from.map((v,i)=>v+(dest[i]-v)*f);
      moving();
      if(f<1) requestAnimationFrame(move);
      else if(done) requestAnimationFrame(done);
    }
    requestAnimationFrame(move);
  }
  function draw() {
    if (!frame) frame=requestAnimationFrame(paint);
  }
  function territory(g) {
    ctx.beginPath();
    for(let i=0;i<120;i++) {
      const a=i/60*PI, r=shape(a,g.id);
      ctx.lineTo(screenX(g)+Math.cos(a)*(g.rx*r+g.gap*.7)*scale,
                 screenY(g)+Math.sin(a)*(g.ry*r+g.gap*.7)*scale);
    }
    ctx.closePath();ctx.fillStyle=g.color+'0e';ctx.fill();
    ctx.strokeStyle=g.color+'48';ctx.lineWidth=1;ctx.stroke();
  }
  function curve(c,a,b) {
    const bend=((a.members[0].index%7)-3)*.035;
    c.beginPath();c.moveTo(a.x,a.y);
    c.quadraticCurveTo((a.x+b.x)/2+(b.y-a.y)*bend,(a.y+b.y)/2+(a.x-b.x)*bend,b.x,b.y);
    c.stroke();
  }
  // The graph has two stable projections. Each has a bounded, world-sized
  // link layer, invalidated on resize or filter changes, never on a pan.
  function rasterize(view, budget=Infinity) {
    if(!view.lines) {
      const layer=document.createElement('canvas');
      const resolution=portrait?1.5:2;
      const w=portrait?580:1100,h=portrait?1320:780;
      layer.width=w*resolution;layer.height=h*resolution;
      const c=layer.getContext('2d',{willReadFrequently:true});
      c.scale(resolution,resolution);
      c.lineWidth=.72/(view.detail?2.15:1);
      view.lines={layer,w,h,c,next:0};
    }
    const lines=view.lines,{c}=lines;
    const until=performance.now()+budget;
    while(lines.next<view.segments.length) {
      const {src,dst,count}=view.segments[lines.next++];
      c.globalAlpha=Math.min(.26,.066+.024*Math.log2(count)+(view.detail ? .09 : 0));
      c.strokeStyle=src.group.color;
      curve(c,src,dst);
      if(lines.next%128===0 && performance.now()>=until)break;
    }
    return lines;
  }
  // Prepare the other zoom level in short idle slices. If the user zooms
  // immediately, finish the partially built layer on its first paint.
  function warmOtherLevel(view) {
    const schedule=window.requestIdleCallback || (fn=>setTimeout(fn,16));
    function next() {
      if(projections.get(view.detail)!==view || !$('#lines').checked)return;
      const other=projection(!view.detail);
      if(rasterize(other,4).next<other.segments.length)schedule(next);
    }
    schedule(next);
  }
  function drawLinks(groupHover) {
    const view=projections.get(level);
    ctx.save();
    ctx.translate(ox,oy);ctx.scale(scale,scale);
    if(!hover) {
      if(!view.lines && !projections.has(!level))warmOtherLevel(view);
      const {layer,w,h}=rasterize(view);
      ctx.globalAlpha=Math.min(1,(level?2.15:1)/scale);
      ctx.drawImage(layer,0,0,w,h);
    } else {
      ctx.lineWidth=(groupHover ? .72 : 1.65)/scale;
      ctx.globalAlpha=groupHover ? .13 : .78;
      for(const {src,dst} of segments) {
        if(hover!==src && hover!==dst && groupHover!==src.group && groupHover!==dst.group)continue;
        ctx.strokeStyle=src.group.color;
        curve(ctx,src,dst);
      }
    }
    ctx.restore();
  }
  function dotRadius(p,scale) {
    return clamp(p.gap*scale*(.19+.055*Math.sin(p.members[0].index*93)+.245*Math.min(1,Math.log2(1+p.degree)/4)),1.25,8.5);
  }
  function paint() {
    frame=null;targets=[];
    const px=motionTimer ? 1 : Math.min(2,window.devicePixelRatio||1);
    const w=Math.round(width*px),h=Math.round(height*px);
    if(canvas.width!==w || canvas.height!==h) {
      canvas.width=w;canvas.height=h;
      ctx.setTransform(px,0,0,px,0,0);
    } else ctx.clearRect(0,0,width,height);
    if(!visible?.length) return;
    if(level!==(scale>=2.15)) {
      level=scale>=2.15;
      ({points,segments}=projection(level));
    }
    const groupHover=hover?.buckets?hover:null;
    const hot=p=>!hover||p===hover||hover.neighbors?.has(p)||p.group===groupHover;
    const nodesOnScreen=[];
    for(const g of groups) if(g.items.length) territory(g);
    for(const p of points) {
      p.sx=screenX(p);p.sy=screenY(p);
      if(p.sx< -12||p.sy< -12||p.sx>width+12||p.sy>height+12)continue;
      p.radius=dotRadius(p,scale);
      nodesOnScreen.push(p);
    }
    if(motionTimer && !hover && scale<5) {
      // Reuse a world-space bitmap during a gesture. A settled view always
      // redraws precise dot sizes, labels and counts at device resolution.
      const view=projections.get(level);
      if(!view.dots) {
        const dots=view.dots=document.createElement('canvas');
        const factor=level?2:1;
        dots.width=(portrait?580:1100)*factor;
        dots.height=(portrait?1320:780)*factor;
        const c=dots.getContext('2d');
        c.scale(factor,factor);
        for(const p of points) {
          const radius=dotRadius(p,factor)/factor;
          c.fillStyle=p.group.color;
          c.beginPath();c.arc(p.x,p.y,radius,0,2*PI);c.fill();
          c.strokeStyle='white';c.lineWidth=radius*.23;c.stroke();
        }
      }
      if($('#lines').checked) drawLinks(groupHover);
      ctx.drawImage(view.dots,ox,oy,(portrait?580:1100)*scale,(portrait?1320:780)*scale);
      for(const p of nodesOnScreen)targets.push({x:p.sx,y:p.sy,r:p.radius,p});
      if($('#labels').checked) labels([],hot);
      return;
    }
    if($('#lines').checked) drawLinks(groupHover);
    for(const p of nodesOnScreen) {
      ctx.globalAlpha=hot(p)?1:.15;
      ctx.beginPath();ctx.arc(p.sx,p.sy,p.radius+(hover===p?2:0),0,2*PI);
      ctx.fillStyle=p.group.color;ctx.fill();
      ctx.strokeStyle=hover===p?'#161c1a':'white';ctx.lineWidth=hover===p?2:Math.min(1.35,p.radius*.23);ctx.stroke();
      if(p.members.length>1&&p.radius>6) {
        ctx.fillStyle='white';ctx.textAlign='center';ctx.font='600 10px Inter,sans-serif';
        ctx.fillText(p.members.length,p.sx,p.sy+3.4);
      }
    }
    ctx.globalAlpha=1;
    if($('#labels').checked) labels(nodesOnScreen,hot);
    for (const p of nodesOnScreen) targets.push({x:p.sx,y:p.sy,r:p.radius,p});
  }

  function labels(onScreen,hot) {
    const boxes=[];
    function tag(text,x,y,item,heading) {
      const size=heading?(width<600?11:13):(width<600?10:12);
      ctx.font=(heading?'600 ':'500 ')+size+'px Inter, sans-serif';
      const w=ctx.measureText(text).width+(heading?16:0);
      if(heading && scale<=fitScale*1.1) {
        const margin=y>height-160?66:6; // Keep layer counts clear of the zoom controls.
        x=clamp(x,w/2+6,width-w/2-margin);
      }
      if(x<w/2||x+w/2>width||y<9||y>height-9)return;
      if(boxes.some(b=>Math.abs(x-b.x)<(b.w+w)/2+7 && Math.abs(y-b.y)<19))return;
      boxes.push({x,y,w});
      ctx.textAlign='center';ctx.textBaseline='middle';
      ctx.lineWidth=4;ctx.lineJoin='round';ctx.strokeStyle='#fbfcfa';
      const dx=heading?7:0;
      ctx.strokeText(text,x+dx,y);
      ctx.fillStyle=heading?'#29312d':'#111815';ctx.fillText(text,x+dx,y);
      if(heading){
        ctx.beginPath();ctx.arc(x-w/2+5,y,4.6,0,2*PI);
        ctx.fillStyle=item.color;ctx.fill();
      }
      targets.push({x,y,w,p:item});
    }
    for(const g of groups) if(g.items.length)
      tag(g.label+'  '+num(g.items.length),screenX(g),screenY(g)+g.side*((g.ry*1.07+g.gap)*scale+12),g,true);
    const perGroup=new Map(),used=new Set();
    const topics=/\b(DNA methylation|telomere\w*|frailty|gait speed|sarcopenia|insulin|senescence|senolytic\w*|fibrosis|senescent cells|healthspan|progeria|epigenetic clocks?|cryopreservation|rapamycin|metformin|melatonin|skeletal muscle|immunosenescence|osteoporosis|ovarian aging|microglia|T cells|chromatin|caloric restriction|longevity|lifespan|Alzheimer\w*|mitochondria\w*|proteostasis|rejuvenation|p21|CD4|p53|inflammation|proteomic\w*|transcriptomic\w*|single-cell|NAD|exercise|collagen|brain aging|kidney|endothelial cells|senomorphic\w*|cognitive decline|TGF-β|liver|aged mice|CRISPR\w*|mTOR|aging clocks?|epigenetic editing|plasma|muscle|cancer|aging retina|senolysis|sirtuins?)\b/ig;
    const sorted=onScreen.filter(p=>hot(p)&&p.members.length===1)
      .sort((a,b)=>b.degree-a.degree);
    for(const p of sorted) {
      const n=p.members[0],g=p.group;
      if(!hover && (perGroup.get(g)||0) >= (level?34:portrait?1:4))continue;
      if(!level&&!p.degree)continue;
      let text=n.title.replace(/^Frontier: /,'').replace(/^Propose a hypothesis for .*?: /,'');
      if(!level&&n.kind==='source') {
        // Keep technical filenames and paths for the individual record view.
        if(/[./?]|^[a-f0-9-]{8,}$/i.test(text))continue;
      }
      if(!level&&g.id===0) text=n.id.slice(2);
      if(!level) {
        if(text.length>19) {
          const term=text.match(topics)?.find(t=>!used.has(t.toLowerCase()));
          if(!term)continue;
          text=term[0].toUpperCase()+term.slice(1);
        }
        if(used.has(text.toLowerCase()))continue;
        if(boxes.some(b=>Math.hypot(p.sx-b.x,p.sy-b.y-12)<(portrait?30:45)))continue;
      }
      const before=boxes.length;
      tag(cut(text,level?36:19),p.sx,p.sy-p.radius-8,p,false);
      if(before<boxes.length){used.add(text.toLowerCase());perGroup.set(g,1+(perGroup.get(g)||0))}
    }
    ctx.textBaseline='alphabetic';
  }
  function hit(x,y,touch) {
    let best=null, dist=Infinity;
    for(const t of targets) {
      const dx=x-t.x,dy=y-t.y;
      if(t.w) {
        if(Math.abs(dx)<t.w/2+3 && Math.abs(dy)<8)return t.p;
        continue;
      }
      const d=dx*dx+dy*dy;
      if(d<dist && d<(t.r+(touch?9:3))**2){dist=d;best=t.p}
    }
    return best;
  }
  function hide() {
    if(tip.contains(document.activeElement))input.focus({preventScroll:true});
    pinned=false;tip.hidden=true;hover=null;canvas.style.cursor='grab';
    if(nodes) draw();
  }
  function preview(p,x,y,pin) {
    if(!p) return hide();
    pinned=pin;hover=p;draw();
    tip.classList.toggle('pinned',pin);tip.replaceChildren();
    if(pin) {
      const close=el('button','×');close.ariaLabel='Close preview';close.onclick=()=>{hide();results.hidden=true};tip.append(close);
    }
    const group=p.buckets, members=group?p.items:p.members;
    if(members.length>1) {
      tip.append(el('small',group?'Research layer':facet(members[0])),
        el('strong',(group?p.label+' · ':'')+num(members.length)+' records'),
        el('p',members.slice(0,2).map(n=>cut(n.title,64)).join(' · ')),
        el('p','Select to zoom in'));
    } else {
      const n=members[0];
      tip.append(el('small',n.kind+' · '+(n.outcome||n.stage||n.catalog||n.status.replaceAll('_',' '))),el('strong',cut(n.title,170)));
      if(n.summary && !n.summary.startsWith(n.title))tip.append(el('p',cut(n.summary,150)));
      tip.append(el('p',n.status==='index_only'?'Index only · no documented connections':n.degree+' visible connection'+(n.degree===1?'':'s')+' · '+n.id));
      if(pin) {
        const a=el('a','Open full entry →');a.href=entry(n);tip.append(a);
      } else tip.append(el('p','Click to open entry ↗'));
    }
    tip.hidden=false;
    if(pin)tip.querySelector('a')?.focus({preventScroll:true});
    const w=tip.offsetWidth,h=tip.offsetHeight;
    tip.style.left=clamp(x+w+22>width?x-w-18:x+18,8,width-w-8)+'px';
    tip.style.top=clamp(y-h*.42,8,height-h-8)+'px';
  }
  function select(p,x,y,touch) {
    if(!p)return hide();
    if(p.buckets) return focus(p,Math.max(fitScale,Math.min((width-60)/(2.3*p.rx),(height-90)/(2.3*p.ry),10)));
    if(p.members.length>1)return focus(p,Math.max(3,scale*3));
    if(touch)return preview(p,x,y,true);
    location.href=entry(p.members[0]);
  }
  function position(e) {
    const rect=canvas.getBoundingClientRect();
    return {x:e.clientX-rect.left,y:e.clientY-rect.top};
  }
  let start,drag;
  canvas.addEventListener('pointerdown',e=>{
    if(e.button!==0)return;
    const p=position(e);start=p;drag=pointers.size>0;
    pointers.set(e.pointerId,p);canvas.setPointerCapture(e.pointerId);
    anim++;hide();canvas.style.cursor='grabbing';toggle(false);
  });
  const distance=([a,b])=>Math.hypot(a.x-b.x,a.y-b.y);
  canvas.addEventListener('pointermove',e=>{
    const {x,y}=position(e),prev=pointers.get(e.pointerId);
    if(prev) {
      const last=[...pointers.values()];
      pointers.set(e.pointerId,{x,y});
      if(Math.hypot(x-start.x,y-start.y)>4)drag=true;
      if(!drag)return;
      if(pointers.size===2) {
        const [a,b]=[...pointers.values()];
        ox+=(x-prev.x)/2;oy+=(y-prev.y)/2;
        zoom((a.x+b.x)/2,(a.y+b.y)/2,distance([a,b])/Math.max(1,distance(last)));
      } else {ox+=x-prev.x;oy+=y-prev.y;moving()}
    } else if(!pinned && e.pointerType!=='touch') {
      const p=hit(x,y,false);
      if(hover!==p)preview(p,x,y,false);
      canvas.style.cursor=p?'pointer':'grab';
    }
  });
  canvas.addEventListener('pointerup',e=>{
    if(!pointers.delete(e.pointerId))return;
    const {x,y}=position(e),touch=e.pointerType!=='mouse';
    if(!drag)select(hit(x,y,touch),x,y,touch);
    canvas.style.cursor='grab';
  });
  canvas.addEventListener('pointercancel',e=>pointers.delete(e.pointerId));
  canvas.addEventListener('pointerleave',()=>{if(!pinned && !pointers.size)hide()});
  canvas.addEventListener('wheel',e=>{
    e.preventDefault();
    const p=position(e);
    const units=e.deltaMode===1?16:e.deltaMode===2?height:1;
    zoom(p.x,p.y,Math.exp(clamp(-e.deltaY*units*(e.ctrlKey ? .012 : .002),-.45,.45)));
  },{passive:false});
  canvas.addEventListener('keydown',e=>{
    if(e.key==='+'||e.key==='=')return $('#plus').click();
    if(e.key==='-')return $('#minus').click();
    const delta={ArrowLeft:[50,0],ArrowRight:[-50,0],ArrowUp:[0,50],ArrowDown:[0,-50]}[e.key];
    if(delta){e.preventDefault();hide();ox+=delta[0];oy+=delta[1];moving()}
  });
  function toggle(open) {
    $('#facets').classList.toggle('open',open);
    $('#toggle').setAttribute('aria-expanded',open);
  }
  $('#toggle').onclick=()=>toggle(!$('#facets').classList.contains('open'));
  function choose(id,value) {
    for(const b of document.querySelectorAll('#'+id+' button'))b.setAttribute('aria-pressed',b.dataset.filter===value);
    if(id==='species')species=value;else mode=value;
  }
  function reset() {
    for(const g of groups) g.active=true;
    choose('relations','all');choose('species','all');
    $('#linked').checked=false;$('#labels').checked=true;$('#lines').checked=true;
    input.value='';kind='';initial.delete('semantic');results.hidden=true;apply();remember();
  }
  function locate(n) {
    if(!visible.includes(n))reset();
    const args=filters();args.set('focus',n.id);history.replaceState(null,'','?'+args);
    focus(n,Math.max(4,fitScale*3),()=>preview(level?n.detailPoint:n.overviewPoint,screenX(n),screenY(n),true));
  }
  let pending,timer;
  function search(){
    clearTimeout(timer);
    pending?.abort();
    remember();
    const q=input.value.trim();
    results.replaceChildren();results.hidden=!q;
    if(!q||!nodes)return;
    const url=listURL();
    const more=el('a','Search the full record index →');more.href=url;
    results.append(el('p','Searching…'));
    timer=setTimeout(async()=>{
      const request=pending=new AbortController();
      try{
        const response=await fetch('/api/kb/search'+url,{signal:request.signal});
        if(!response.ok)throw Error(response.status);
        const data=await response.json();
        if(request.signal.aborted)return;
        results.replaceChildren(el('p',data.items.length?'Top results':'No matches. Try fewer words or reset filters.'));
        for(const row of data.items.slice(0,7)){
          const a=el('a','');
          const args=filters();args.set('focus',row.id);a.href='?'+args;
          a.append(el('small',row.kind+' · '+(row.outcome||row.stage||row.id)),el('span',cut(row.title,126)));
          a.onclick=e=>{
            const n=nodes.find(n=>n.id===row.id);
            if(!n||e.metaKey||e.ctrlKey)return;
            e.preventDefault();results.hidden=true;locate(n);
          };
          results.append(a);
        }
      }catch(err){
        if(request.signal.aborted)return;
        results.replaceChildren(el('p','Open the library to search.'));
      }
      results.append(more);
    },150);
  }
  input.addEventListener('input',search);
  input.addEventListener('focus',search);
  input.addEventListener('keydown',e=>{
    if(e.key==='ArrowDown'&&!results.hidden){e.preventDefault();results.querySelector('a')?.focus()}
  });
  results.addEventListener('keydown',e=>{
    if(!['ArrowDown','ArrowUp'].includes(e.key))return;
    e.preventDefault();
    const links=[...results.querySelectorAll('a')],index=links.indexOf(document.activeElement);
    const next=index+(e.key==='ArrowDown'?1:-1);
    if(next<0)input.focus();else links[next]?.focus();
  });
  document.addEventListener('pointerdown',e=>{if(!e.target.closest('.finder'))results.hidden=true});
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape'){
      if(results.contains(document.activeElement))input.focus();
      hide();toggle(false);results.hidden=true;
    }
    if(e.key==='/'&&document.activeElement!==input){e.preventDefault();input.focus()}
  });
  new ResizeObserver(resize).observe(canvas);
  fetch('/api/kb/graph').then(r=>{if(!r.ok)throw Error(r.status);return r.json()}).then(data=>{
    nodes=data.nodes;
    nodes.forEach((n,i)=>{
      n.index=i;n.group=groups[category(n)];

    });
    links=data.links.map(([i,r,j])=>[nodes[i],r,nodes[j]]);
    for (const g of groups) {
      if(initial.has('layers'))g.active=initial.get('layers').split(',').includes(String(g.id));
      const row=el('label',''),dot=el('i','');
      g.input=document.createElement('input');g.input.type='checkbox';g.input.checked=true;
      g.input.onchange=()=>{g.active=g.input.checked;apply();remember()};
      dot.style.setProperty('--dot',g.color);
      g.count=el('b','');g.total=nodes.filter(n=>n.group===g).length;
      row.append(g.input,dot,el('span',g.label),g.count);$('#layers').append(row);
    }
    for(const id of ['relations','species'])for(const btn of document.querySelectorAll('#'+id+' button'))
      btn.onclick=()=>{choose(id,btn.dataset.filter);apply();remember()};
    $('#plus').onclick=()=>zoom(width/2,height/2,1.55);
    $('#minus').onclick=()=>zoom(width/2,height/2,1/1.55);
    $('#fit').onclick=fit;$('#reset').onclick=reset;
    $('#labels').onchange=draw;$('#lines').onchange=draw;$('#linked').onchange=()=>{apply();remember()};
    $('#linked').checked=initial.get('linked')==='1';
    choose('relations',initial.get('rel')||'all');
    choose('species',initial.get('species')||'all');
    apply();
    const key=new URLSearchParams(location.search).get('focus');
    const n=nodes.find(n=>n.id===key);
    if(n)locate(n);
    else if(input.value)search();
    document.fonts.ready.then(draw);
  }).catch(err=>{
    message.hidden=false;message.textContent='Map unavailable. Open List to browse the index.';
    console.error(err);
  });
})();
