/* The research tree, the default view at /science. knowledge.js mounts it whenever the tree is on screen and
   disposes it when another view replaces it. The tree owns its URL parameters (focus, goal, lens) and shares
   history with the app: pop() applies a history entry that is still a tree view and returns false otherwise. */
window.mountTree = root => {
  // ---------- Landscape: the whole tree at once ----------
  // Areas, programs, missions and questions each get a lane; nested areas and sub-questions indent inside their lane.
  // Goals are a filter: picking one highlights its questions and the branches that lead to them.
  const lz = root.querySelector('#landscape');
  const blob = lz && lz.querySelector('#lz-data');
  if (!blob) return null;
  const data = JSON.parse(blob.textContent);
  const svg = lz.querySelector('.lz-chart svg');
  const NS = svg.namespaceURI;
  const chart = lz.querySelector('.lz-chart');
  const panel = lz.querySelector('.lz-detail');
  const crumbs = lz.querySelector('.lz-crumbs');
  const finder = lz.querySelector('.lz-search input');
  const results = lz.querySelector('.lz-results');
  const TYPES = {area: 'Area', program: 'Program', mission: 'Mission', question: 'Question', record: 'Record'};
  const LANE = {area: 0, program: 1, mission: 2, question: 3};
  const LANES = ['Areas', 'Programs', 'Missions', 'Questions'];
  const EV = [['hypothesis', 'hypotheses'], ['contradiction', 'contradictions'], ['reproduced', 'reproduced'], ['observation', 'observations']];
  const ROW = 28, LINE = 17, GAP = 14, TOP = 40;
  const nodes = new Map(data.nodes.map(n => [n.id, Object.assign(n, {kids: [], back: [], goals: n.goals || []})]));
  const roots = [];
  for (const n of nodes.values()) (nodes.get(n.parent) || {kids: roots}).kids.push(n);
  for (const n of nodes.values()) for (const d of n.deps) nodes.get(d) && nodes.get(d).back.push(n.id);
  if (!roots.length) return null;
  // Biggest branches first: count the questions under each top-level area.
  const questionsUnder = n => (n.type === 'question' ? 1 : 0) + n.kids.reduce((a, k) => a + questionsUnder(k), 0);
  const size = new Map(roots.map(n => [n.id, questionsUnder(n)]));
  roots.sort((a, b) => size.get(b.id) - size.get(a.id));
  const goals = new Map((data.goals || []).map(g => [g.id, g]));
  const branchKids = n => n.kids.filter(k => k.type !== 'record');
  // Collapsed branches hide everything below them; the tree starts fully open.
  const collapsed = new Set();
  const shownKids = n => collapsed.has(n.id) ? [] : branchKids(n);
  const below = n => branchKids(n).reduce((a, k) => a + 1 + below(k), 0);
  function reveal(n) { for (let p = n && nodes.get(n.parent); p; p = nodes.get(p.parent)) collapsed.delete(p.id); }
  function toggle(n) { if (collapsed.has(n.id)) collapsed.delete(n.id); else collapsed.add(n.id); render(); }
  // Goals reached through each branch, for highlighting the path to a goal's questions.
  const reach = new Map();
  (function collect(list) {
    for (const n of list) {
      const s = new Set(n.goals);
      collect(n.kids);
      for (const k of n.kids) for (const g of reach.get(k.id)) s.add(g);
      reach.set(n.id, s);
    }
  })(roots);
  const state = {active: nodes.get(data.focus) || null, view: data.view, goal: goals.has(data.goal) ? data.goal : ''};
  const els = new Map();
  let order = [];

  const ancestors = n => { const out = []; for (let p = n; p; p = nodes.get(p.parent)) out.unshift(p); return out; };
  const siblings = n => n.parent ? branchKids(nodes.get(n.parent)) : roots;
  const missionOf = n => { for (let p = n; p; p = nodes.get(p.parent)) if (p.mission) return p.mission; return null; };
  const hasResults = n => n.ev.some(Boolean) || !!n.result;

  function el(tag, attrs = {}, parent, text) {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    if (text != null) e.textContent = text;
    if (parent) parent.append(e);
    return e;
  }
  function h(tag, text, cls, parent) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    if (parent) parent.append(e);
    return e;
  }

  function value(n, view = state.view) {
    if (view === 'priorities') return n.pri || '';
    if (view === 'activity') {
      const [auto, chosen] = n.h;
      if (!auto && !chosen) return n.u ? 'unknown' : '0 h';
      return (auto + chosen).toFixed(1) + ' h' + (chosen ? ' (' + chosen.toFixed(1) + ' chosen)' : '');
    }
    if (view === 'evidence') return n.ev.map((v, i) => v ? v + ' ' + (v === 1 ? EV[i][0] : EV[i][1]) : '').filter(Boolean).join(' · ');
    if (view === 'opportunities') return (n.op[0] ? n.op[0].text : '') + (n.opn > 1 || (n.opn && !n.op.length) ? ' (' + n.opn + ')' : '');
    if (view === 'experiments') return [n.ex[0] ? n.ex[0] + (n.ex[0] === 1 ? ' design' : ' designs') : '', n.ex[1] ? n.ex[1] + ' awaiting validation' : ''].filter(Boolean).join(' · ');
    return n.type === 'record' ? (n.kind || '') : n.open + (n.open === 1 ? ' open task' : ' open tasks');
  }

  function scale(list) {
    const s = {h: 0, ev: 0, ex: 0};
    for (const n of list) {
      s.h = Math.max(s.h, n.h[0] + n.h[1]);
      s.ev = Math.max(s.ev, n.ev.reduce((a, b) => a + b, 0));
      s.ex = Math.max(s.ex, n.ex[0] + n.ex[1]);
    }
    return s;
  }

  // Right-hand column: the view's measure, or in Landscape the question's goals and latest result.
  function glyph(n, g, x, y, w, s) {
    const v = state.view, bar = (x0, width, cls) => width > 0 && el('rect', {x: x0, y: y - 3.5, width: Math.max(2, width), height: 7, rx: 1.5, class: cls}, g);
    if (v === 'landscape') {
      const label = n.result ? n.result.label : n.type === 'question' ? n.goals.map(id => (goals.get(id) || {}).title).filter(Boolean).join(' · ') : '';
      if (label) { const t = el('text', {x, y: y + 4, class: n.result ? 'g-result' : 'g-goal'}, g, label); fit(label, t, w); }
    } else if (v === 'activity') {
      const total = n.h[0] + n.h[1];
      if (!total && n.u) {
        el('rect', {x, y: y - 5, width: 20, height: 10, rx: 2, class: 'g-unknown'}, g);
        el('text', {x: x + 10, y: y + 3.5, 'text-anchor': 'middle', class: 'g-q'}, g, '?');
      } else if (!total) el('text', {x, y: y + 4, class: 'g-zero'}, g, '0');
      else { const a = w * n.h[0] / s.h; bar(x, a, 'g-auto'); bar(x + a + (n.h[0] ? 2 : 0), w * n.h[1] / s.h, 'g-chosen'); }
    } else if (v === 'evidence') {
      let at = x;
      n.ev.forEach((c, i) => { if (c) { const width = w * c / s.ev; bar(at, width, 'g-' + EV[i][0]); at += Math.max(2, width) + 2; } });
    } else if (v === 'experiments') {
      const a = s.ex ? w * n.ex[0] / s.ex : 0;
      bar(x, a, 'g-design'); bar(x + a + (a ? 2 : 0), s.ex ? w * n.ex[1] / s.ex : 0, 'g-pending');
    } else if (v === 'priorities') {
      if (n.pr) bar(x, (w - 34) * n.pr, 'g-pri');
      if (n.pri) el('text', {x: x + w - 30, y: y + 4, class: 'g-label'}, g, n.pri.replace('weight ', '×').split(' ')[0].slice(0, 6));
    } else if (v === 'opportunities' && n.opn) {
      el('text', {x, y: y + 4, class: 'g-label'}, g, n.opn + (n.opn === 1 ? ' opening' : ' openings'));
    }
  }

  function fit(text, node, max) {
    if (max <= 0) { node.textContent = ''; return; }
    if (node.getComputedTextLength() <= max) return;
    let s = text.slice(0, Math.max(4, Math.floor(max / 6.2)));
    node.textContent = s + '…';
    while (s.length > 4 && node.getComputedTextLength() > max) { s = s.slice(0, -2); node.textContent = s + '…'; }
  }

  // Layout: each node gets a row. In lanes, a node's first child in a later lane shares its row, so a branch reads left to right.
  // Natural label widths, measured once with the real fonts.
  const natural = new Map();
  function measure() {
    const probe = el('g', {class: 'lz-node', 'aria-hidden': 'true'}, svg);
    const t = el('text', {class: 'lz-label'}, probe);
    for (const n of nodes.values()) {
      if (n.type === 'record') continue;
      probe.setAttribute('data-type', n.type);
      t.textContent = n.title;
      natural.set(n.id, t.getComputedTextLength());
    }
    probe.remove();
  }

  // Areas, programs and missions show their full names, wrapped to the room they have. Questions stay on one line.
  const wrapped = new Map();
  function lines(n, room) {
    if (n.type === 'question') return [n.title];
    const key = n.id + '|' + Math.round(room);
    if (wrapped.has(key)) return wrapped.get(key);
    const probe = el('g', {class: 'lz-node', 'data-type': n.type, 'aria-hidden': 'true'}, svg);
    const t = el('text', {class: 'lz-label'}, probe);
    const out = [];
    let line = '';
    for (const word of n.title.split(/\s+/)) {
      t.textContent = line ? line + ' ' + word : word;
      if (line && t.getComputedTextLength() > room) { out.push(line); line = word; }
      else line = t.textContent;
    }
    if (line) out.push(line);
    probe.remove();
    wrapped.set(key, out);
    return out;
  }

  // Lane widths follow their longest labels (capped); questions get the rest.
  function laneWidths(usable) {
    const need = [0, 0, 0], caps = [200, 230, 210];
    const walk = (n, nest) => {
      const lane = LANE[n.type];
      if (lane < 3) need[lane] = Math.max(need[lane], natural.get(n.id) + nest * 16 + 44);
      for (const k of branchKids(n)) walk(k, LANE[k.type] === lane ? nest + 1 : 0);
    };
    roots.forEach(n => walk(n, 0));
    let w = need.map((v, i) => Math.min(caps[i], v || 0));
    const total = w.reduce((a, b) => a + b, 0), most = usable * .58;
    if (total > most) w = w.map(v => v * most / total);
    return w;
  }

  function layout(width) {
    const lanes = width >= 820;
    if (!natural.size) { measure(); wrapped.clear(); }
    const glyphW = width < 560 ? 0 : state.view === 'landscape' ? Math.min(170, width * .17) : Math.min(120, width * .14);
    const usable = width - glyphW - 24;
    const laneX = [8];
    for (const w of laneWidths(usable)) laneX.push(laneX[laneX.length - 1] + w);
    const pos = new Map();
    let row = 0;
    function place(n, r, depth, nest) {
      const x = lanes ? laneX[LANE[n.type]] + nest * 16 : 8 + depth * 16;
      pos.set(n.id, {x, row: r, depth});
      let last = r;
      shownKids(n).forEach((k, i) => {
        const sameRow = lanes && i === 0 && LANE[k.type] > LANE[n.type];
        const kNest = LANE[k.type] === LANE[n.type] ? nest + 1 : 0;
        last = place(k, sameRow ? r : last + 1, depth + 1, kNest);
      });
      return last;
    }
    const starts = [];
    roots.forEach((n, i) => { const r = i ? row + 1 : 0; starts.push(r); row = place(n, r, 0, 0); });
    // Label room: up to the next lane when a child sits on the same row, otherwise to the right-hand column.
    const byRow = new Map();
    for (const [id, p] of pos) {
      const n = nodes.get(id), first = shownKids(n)[0];
      const stop = first && pos.get(first.id).row === p.row ? pos.get(first.id).x - 26 : width - glyphW - 18;
      p.room = Math.max(40, stop - p.x - 14 - (collapsed.has(id) ? 34 : 0));
      p.lines = lines(n, p.room);
      if (!byRow.has(p.row)) byRow.set(p.row, []);
      byRow.get(p.row).push(p);
    }
    // A wrapped name only pushes later rows down where they have something under it (same or an earlier lane).
    const spans = [];
    let y = TOP - ROW, bottom = 0;
    for (let r = 0; r <= row; r++) {
      const here = byRow.get(r) || [];
      let next = y + ROW + (starts.includes(r) && r ? GAP : 0);
      for (const sp of spans) if (here.some(p => p.x < sp.right)) next = Math.max(next, sp.bottom + ROW);
      y = next;
      for (const p of here) {
        p.y = y + ROW / 2;
        if (p.lines.length > 1) spans.push({right: p.x + p.room + 14, bottom: y + (p.lines.length - 1) * LINE});
        bottom = Math.max(bottom, y + (p.lines.length - 1) * LINE);
      }
    }
    y = Math.max(y, bottom) + ROW;
    order = [...pos.keys()].map(id => nodes.get(id)).sort((a, b) => pos.get(a.id).row - pos.get(b.id).row || pos.get(a.id).x - pos.get(b.id).x);
    return {pos, lanes, laneX, glyphX: width - glyphW - 8, glyphW, height: y + 16};
  }

  function inGoal(n) { return !state.goal || reach.get(n.id).has(state.goal); }
  function onPath(n) {
    if (!state.active) return false;
    for (let p = state.active; p; p = nodes.get(p.parent)) if (p === n) return true;
    return false;
  }

  function paintNode(n, p, L, s) {
    let g = els.get(n.id);
    if (!g) {
      g = el('g', {class: 'lz-node', 'data-id': n.id, role: 'treeitem'});
      g.addEventListener('click', () => select(n, {push: true}));
      g.addEventListener('keydown', key);
      els.set(n.id, g);
    }
    g.replaceChildren();
    g.setAttribute('data-type', n.type);
    g.classList.toggle('on', n === state.active);
    g.classList.toggle('path', onPath(n) && n !== state.active);
    g.classList.toggle('out', !inGoal(n));
    g.classList.toggle('mine', !!state.goal && n.goals.includes(state.goal));
    g.setAttribute('tabindex', n === (state.active || roots[0]) ? '0' : '-1');
    g.setAttribute('aria-selected', String(n === state.active));
    g.setAttribute('aria-level', String(ancestors(n).length));
    if (branchKids(n).length) g.setAttribute('aria-expanded', String(!collapsed.has(n.id))); else g.removeAttribute('aria-expanded');
    const val = value(n);
    g.setAttribute('aria-label', TYPES[n.type] + ': ' + n.title + (val ? '. ' + val : ''));
    el('title', {}, g, n.title + (val ? ' — ' + val : ''));
    el('rect', {x: -8, y: -ROW / 2 + 1, width: p.room + 26, height: ROW - 2 + (p.lines.length - 1) * LINE, class: 'hit', rx: 4}, g);
    const r = {area: 5, program: 4.5, mission: 4.5, question: 3.5}[n.type];
    const cls = 'dot' + (hasResults(n) ? ' done' : '');
    if (n.type === 'area') el('rect', {x: -r, y: -r, width: r * 2, height: r * 2, rx: 1.5, class: cls}, g);
    else if (n.type === 'mission') el('path', {d: `M0,${-r - 1} L${r + 1},0 L0,${r + 1} L${-r - 1},0 Z`, class: cls}, g);
    else el('circle', {r, class: cls}, g);
    if (branchKids(n).length) {
      // The marker opens and closes the branch.
      const hitbox = el('circle', {r: 11, class: 'tog'}, g);
      hitbox.addEventListener('click', e => { e.stopPropagation(); toggle(n); });
    }
    const label = el('text', {x: 12, y: 4.5, class: 'lz-label'}, g);
    g.style.transform = `translate(${p.x}px, ${p.y}px)`;
    if (!g.isConnected) svg.append(g);
    p.lines.forEach((line, i) => el('tspan', {x: 12, dy: i ? LINE : 0}, label, line));
    if (p.lines.length === 1) fit(n.title, label, p.room);
    const first = label.firstChild;
    p.end = p.x + 12 + Math.min(p.room, (first.getComputedTextLength ? first : label).getComputedTextLength()) + 6;
    if (collapsed.has(n.id)) {
      const lastLine = label.lastChild.getComputedTextLength ? label.lastChild.getComputedTextLength() : label.getComputedTextLength();
      const more = el('text', {x: 12 + Math.min(p.room, lastLine) + 8, y: 4.5 + (p.lines.length - 1) * LINE, class: 'lz-more'}, g, '+' + below(n));
      more.addEventListener('click', e => { e.stopPropagation(); toggle(n); });
      if (p.lines.length === 1) p.end += 8 + more.getComputedTextLength();
    }
    if (!L.glyphW) return;
    const extra = el('g', {class: 'lz-glyph'}, g);
    extra.setAttribute('transform', `translate(${L.glyphX - p.x}, 0)`);
    glyph(n, extra, 0, 0, L.glyphW - 8, s);
  }

  // Branches slide open and shut: rows glide to their new places, opened rows grow out of their parent,
  // closed rows fold back into it, and the connectors fade in once everything has landed.
  const MOTION = 420;
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  let shownPos = null, settle = 0;
  function render(animate = true) {
    const width = chart.clientWidth;
    if (!width) return;
    const L = layout(width);
    const shown = [...L.pos.keys()].map(id => nodes.get(id));
    const s = scale(shown);
    const before = shownPos, move = animate && !!before && !still.matches;
    const near = (n, map) => { for (let p = n; p; p = nodes.get(p.parent)) if (map.has(p.id)) return map.get(p.id); return null; };
    svg.classList.toggle('lz-move', move);
    svg.querySelectorAll('.lz-head').forEach(e => e.remove());
    svg.querySelectorAll('.lz-branch, .lz-deps').forEach(e => {
      if (!move) return e.remove();
      e.classList.add('lz-gone');
      setTimeout(() => e.remove(), MOTION);
    });
    const under = el('g', {class: 'lz-branch' + (move ? ' lz-late' : '')});
    svg.prepend(under);
    if (L.lanes) LANES.forEach((t, i) => el('text', {x: L.laneX[i], y: 20, class: 'lz-head'}, svg, t));
    const colHead = !L.glyphW ? '' : {landscape: 'Goal / result', priorities: 'Priority', activity: 'Agent time', evidence: 'Evidence', opportunities: 'Openings', experiments: 'Experiments'}[state.view];
    if (colHead) el('text', {x: L.glyphX, y: 20, class: 'lz-head'}, svg, colHead);
    for (const [id, g] of els) {
      if (L.pos.has(id)) continue;
      els.delete(id);
      const to = move && near(nodes.get(id), L.pos);
      if (!to) { g.remove(); continue; }
      g.classList.add('lz-leaving');
      g.style.transform = `translate(${to.x}px, ${to.y}px)`;
      g.style.opacity = '0';
      setTimeout(() => g.remove(), MOTION);
    }
    const entering = move ? shown.filter(n => !els.has(n.id)) : [];
    for (const n of shown) paintNode(n, L.pos.get(n.id), L, s);
    if (entering.length) {
      for (const n of entering) {
        const g = els.get(n.id), from = near(nodes.get(n.parent), before) || L.pos.get(n.id);
        g.style.transition = 'none';
        g.style.transform = `translate(${from.x}px, ${from.y}px)`;
        g.style.opacity = '0';
      }
      svg.getBoundingClientRect();
      for (const n of entering) {
        const g = els.get(n.id), p = L.pos.get(n.id);
        g.style.transition = '';
        g.style.transform = `translate(${p.x}px, ${p.y}px)`;
        g.style.opacity = '';
      }
    }
    shownPos = new Map([...L.pos].map(([id, p]) => [id, {x: p.x, y: p.y}]));
    // Connectors: right angles, drawn from the parent to each child.
    for (const n of shown) {
      const a = L.pos.get(n.id), kids = shownKids(n);
      if (!kids.length) continue;
      for (const k of kids) {
        const b = L.pos.get(k.id);
        const hot = (onPath(k) && state.active) ? ' on' : '';
        const dim = inGoal(k) ? '' : ' out';
        let d;
        if (b.row === a.row) d = `M${a.end},${a.y} H${b.x - 8}`;
        else if (b.x > a.x + 20 && L.lanes && LANE[k.type] > LANE[n.type]) {
          const trunk = b.x - 16;
          d = `M${trunk},${a.y} V${b.y - 4} Q${trunk},${b.y} ${trunk + 4},${b.y} H${b.x - 8}`;
        } else {
          const trunk = a.x;
          d = `M${trunk},${a.y + 6} V${b.y - 4} Q${trunk},${b.y} ${trunk + 4},${b.y} H${b.x - 8}`;
        }
        el('path', {d, class: (hot + dim).trim()}, under);
      }
    }
    // Prerequisites of the selected branch: dashed links to what it needs and what needs it.
    if (state.active) {
      const me = L.pos.get(state.active.id);
      const layer = el('g', {class: 'lz-deps' + (move ? ' lz-late' : '')});
      under.after(layer);
      for (const id of [...new Set([...state.active.deps, ...state.active.back, ...state.active.cross])]) {
        const o = L.pos.get(id);
        if (!me || !o) continue;
        const bend = Math.min(me.x, o.x) - 18 - Math.min(60, Math.abs(o.y - me.y) / 8);
        el('path', {d: `M${me.x - 6},${me.y} C${bend},${me.y} ${bend},${o.y} ${o.x - 6},${o.y}`}, layer);
      }
    }
    // A shrinking tree keeps its height until the folding rows have landed.
    const size = h => { svg.setAttribute('height', h); svg.setAttribute('viewBox', `0 0 ${width} ${h}`); };
    clearTimeout(settle);
    const old = +svg.getAttribute('height') || 0;
    if (move && old > L.height) { size(old); settle = setTimeout(() => size(L.height), MOTION); }
    else size(L.height);
    legendScale(s);
  }

  // ---------- Goals, legend, breadcrumb, panel ----------
  function legendScale(s) {
    lz.querySelectorAll('.lz-legend').forEach(p => { p.hidden = p.dataset.view !== state.view; });
    let note = lz.querySelector('.lz-scale');
    if (!note) { note = h('p', '', 'lz-scale'); lz.querySelector('.lz-bar').before(note); }
    note.replaceChildren();
    const key = (cls, text) => { h('span', '', 'sw ' + cls, note); note.append(text + '  '); };
    if (state.view === 'activity') {
      key('g-auto', 'Routed by Longevidence'); key('g-chosen', 'Chosen by donors'); key('g-unknown', 'Unknown');
      note.append(s.h ? 'Full bar: ' + s.h.toFixed(1) + ' h over ' + data.period.activity_days + ' days.' : 'No measured agent time in the last ' + data.period.activity_days + ' days.');
    } else if (state.view === 'evidence') {
      EV.forEach(([one, many]) => key('g-' + one, many[0].toUpperCase() + many.slice(1)));
      note.append(s.ev ? 'Full bar: ' + s.ev + ' records.' : 'No evidence yet.');
    } else if (state.view === 'experiments') {
      key('g-design', 'Designs'); key('g-pending', 'Awaiting validation'); note.append(s.ex ? 'Full bar: ' + s.ex + '.' : 'Nothing designed or waiting yet.');
    } else if (state.view === 'priorities') {
      key('g-pri', 'Priority set by people (P0 full bar, P1 60%, P2 30%, watch 10%; program bar = weight out of 4)');
    }
    note.hidden = !note.childNodes.length;
  }

  function paintGoals() {
    lz.querySelectorAll('.lz-goals a').forEach(a => a.setAttribute('aria-pressed', String(a.dataset.goal === state.goal)));
  }

  function crumbsFor(n) {
    crumbs.replaceChildren();
    if (!n) {
      h('span', state.goal ? (goals.get(state.goal) || {}).title : 'All branches', 'here', crumbs);
      if (state.goal) {
        crumbs.append(' · ');
        const b = h('button', 'Show all', '', crumbs);
        b.type = 'button';
        b.onclick = () => setGoal(state.goal, true);
      }
      return;
    }
    const all = h('button', 'All branches', '', crumbs);
    all.type = 'button';
    all.onclick = () => select(null, {push: true});
    for (const p of ancestors(n)) {
      crumbs.append(' › ');
      if (p === n) { h('span', p.title, 'here', crumbs).setAttribute('aria-current', 'location'); continue; }
      const b = h('button', p.title, '', crumbs);
      b.type = 'button';
      b.onclick = () => select(p, {push: true, focus: true});
    }
  }

  function row(dl, label, text) {
    if (text === '' || text == null) return;
    h('dt', label, '', dl);
    h('dd', text, '', dl);
  }

  function resultBlock(r, parent) {
    const box = h('div', '', 'lz-result', parent);
    h('span', r.label, 'lz-result-label', box);
    if (r.topic) h('b', r.topic, '', box);
    h('p', r.text, '', box);
    if (r.next) { h('h4', 'Next step', '', box); h('p', r.next, '', box); }
    if (r.href) { const a = h('a', 'Open ' + r.ref, 'lz-inline', box); a.href = r.href; }
  }

  function goalDetail(g) {
    panel.replaceChildren();
    const head = h('div', '', 'lz-detail-head', panel);
    h('span', 'Goal', 'lz-kind', head);
    closer(head);
    const title = h('h2', g.title, '', panel);
    title.tabIndex = -1;
    if (g.aim) h('p', g.aim, 'lz-summary', panel);
    if (g.why) h('p', g.why, 'lz-text-body', panel);
    if (g.decision) { h('h3', 'What we need to know', '', panel); h('p', g.decision, 'lz-text-body', panel); }
    const example = g.example && nodes.get(g.example);
    if (example && example.result) {
      h('h3', 'Latest result', '', panel);
      resultBlock(example.result, panel);
      const b = h('button', example.title, 'lz-kid', panel);
      b.type = 'button';
      b.onclick = () => select(example, {push: true, focus: true});
    }
    const mine = [...nodes.values()].filter(n => n.goals.includes(g.id));
    h('h3', mine.length + (mine.length === 1 ? ' question' : ' questions'), '', panel);
    const ul = h('ul', '', 'lz-kids', panel);
    for (const k of mine) {
      const b = h('button', k.title, 'lz-kid', h('li', '', '', ul));
      b.type = 'button';
      b.dataset.type = k.type;
      b.onclick = () => select(k, {push: true, focus: true});
    }
    panel.scrollTop = 0;
    return title;
  }

  // The details drawer opens for a selected branch or goal and closes otherwise.
  function closer(head) {
    const b = h('button', '×', 'lz-close', head);
    b.type = 'button';
    b.setAttribute('aria-label', 'Close details');
    b.onclick = close;
  }
  function close() {
    if (state.active) select(null, {push: true});
    else if (state.goal) setGoal(state.goal, true);
  }
  // On desktop the drawer never covers the controls above the tree: it starts at the tree's top edge.
  const body = lz.querySelector('.lz-body');
  function dock() {
    if (panel.hidden || innerWidth <= 1100) { panel.style.top = ''; return; }
    panel.style.top = Math.max(136, body.getBoundingClientRect().top + 8) + 'px';
  }
  function detail(n) {
    panel.hidden = !n && !state.goal;
    requestAnimationFrame(dock);
    if (!n) return state.goal ? goalDetail(goals.get(state.goal)) : null;
    panel.replaceChildren();
    const head = h('div', '', 'lz-detail-head', panel);
    h('span', TYPES[n.type] + (n.kind && n.type === 'record' ? ' · ' + n.kind : ''), 'lz-kind', head);
    if (n.ref) h('span', n.ref, 'mono', head);
    closer(head);
    const sheet = h('button', 'Details', 'lz-sheet', head);
    sheet.type = 'button';
    sheet.setAttribute('aria-expanded', String(panel.classList.contains('open')));
    sheet.onclick = () => { panel.classList.toggle('open'); sheet.setAttribute('aria-expanded', String(panel.classList.contains('open'))); };
    const title = h('h2', n.title, '', panel);
    title.tabIndex = -1;
    if (n.summary) h('p', n.summary, 'lz-summary', panel);
    if (n.result) resultBlock(n.result, panel);
    const dl = h('dl', '', 'lz-facts', panel);
    if (n.goals.length) {
      h('dt', n.goals.length > 1 ? 'Goals' : 'Goal', '', dl);
      const dd = h('dd', '', '', dl);
      n.goals.forEach((id, i) => {
        if (i) dd.append(' · ');
        const b = h('button', (goals.get(id) || {title: id}).title, 'lz-inline', dd);
        b.type = 'button';
        b.onclick = () => setGoal(id, true);
      });
    }
    row(dl, 'Decides', n.decides);
    row(dl, 'Status', n.status && n.status !== 'open' ? n.status.replace(/_/g, ' ') : '');
    row(dl, 'Open tasks', n.type !== 'record' ? String(n.open) : '');
    row(dl, 'Agent time, ' + data.period.activity_days + ' days', n.type !== 'record' ? value(n, 'activity') : '');
    row(dl, 'Priority', n.pri);
    row(dl, 'Why', n.reason);
    row(dl, 'Evidence', value(n, 'evidence'));
    row(dl, 'Experiments', value(n, 'experiments'));
    if (n.op.length) {
      h('h3', 'Openings', '', panel);
      const ul = h('ul', '', 'lz-ops', panel);
      for (const o of n.op) {
        const li = h('li', '', '', ul);
        if (o.href) { const a = h('a', o.ref || 'Record', '', li); a.href = o.href; li.append(' '); }
        li.append(o.text);
      }
    } else if (n.opn) h('p', n.opn + (n.opn === 1 ? ' opening' : ' openings') + ' further down this branch.', 'lz-note', panel);
    const actions = h('p', '', 'lz-actions', panel);
    if (n.href) { const a = h('a', n.type === 'mission' ? 'Mission page' : n.type === 'area' || n.type === 'program' ? 'Problem page' : 'Open record', 'lz-open', actions); a.href = n.href; }
    const mission = missionOf(n);
    const join = h('a', mission ? 'Work on this mission' : 'Join and let Longevidence choose', 'lz-join', actions);
    join.href = '/challenge/account' + (mission ? '?mission=' + encodeURIComponent(mission) : '');
    const records = n.kids.filter(k => k.type === 'record');
    if (records.length) {
      h('h3', 'Records (' + records.length + ')', '', panel);
      const ul = h('ul', '', 'lz-recs', panel);
      for (const k of records) {
        const li = h('li', '', '', ul);
        const a = h('a', k.title, '', li);
        a.href = k.href;
        if (k.kind) h('span', ' · ' + k.kind, 'lz-val', li);
      }
    }
    const links = [...new Set([...n.deps, ...n.back, ...n.cross])].map(id => nodes.get(id)).filter(Boolean);
    if (links.length) {
      h('h3', 'Connected elsewhere', '', panel);
      const ul = h('ul', '', 'lz-kids', panel);
      for (const k of links) {
        const b = h('button', (n.deps.includes(k.id) ? 'Needs: ' : n.back.includes(k.id) ? 'Needed by: ' : '') + k.title, 'lz-kid', h('li', '', '', ul));
        b.type = 'button';
        b.dataset.type = k.type;
        b.onclick = () => select(k, {push: true, focus: true});
      }
    }
    panel.scrollTop = 0;
    return title;
  }

  function url() {
    const q = new URLSearchParams({view: 'tree'});
    if (state.goal) q.set('goal', state.goal);
    if (state.active) q.set('focus', state.active.id);
    if (state.view !== 'landscape') q.set('lens', state.view);
    const s = q.toString();
    return '/science?' + s;
  }
  // Keep the app's own history fields (commonsId) on every entry the tree writes.
  function snapshot() { return Object.assign({}, history.state, {tree: true}); }

  function select(n, {push = false, replace = false, focus = false} = {}) {
    state.active = n;
    reveal(n);
    render();
    crumbsFor(n);
    paintGoals();
    const title = detail(n);
    if (push) history.pushState(snapshot(), '', url());
    else if (replace) history.replaceState(snapshot(), '', url());
    if (focus === 'title' && title) title.focus({preventScroll: true});
    else if (focus && n) {
      const g = els.get(n.id);
      if (g) {
        g.focus({preventScroll: true});
        const box = g.getBoundingClientRect();
        if (box.top < 80 || box.bottom > innerHeight - 40) scrollBy({top: box.top - innerHeight / 3, behavior: 'smooth'});
      }
    }
  }

  function setGoal(id, push) {
    state.goal = state.goal === id ? '' : id;
    for (const n of nodes.values()) if (state.goal && n.goals.includes(state.goal)) reveal(n);
    if (state.active && state.goal && !inGoal(state.active)) state.active = null;
    select(state.goal ? null : state.active, {push, replace: !push});
  }
  lz.querySelectorAll('.lz-goals a[data-goal]').forEach(a => a.addEventListener('click', e => { e.preventDefault(); setGoal(a.dataset.goal, true); }));
  const clear = lz.querySelector('.lz-goals .lz-goal-clear');
  if (clear) clear.remove();

  function key(event) {
    const n = state.active || roots[0], i = order.indexOf(n);
    const go = {
      ArrowDown: () => order[Math.min(order.length - 1, i + 1)], ArrowUp: () => order[Math.max(0, i - 1)],
      ArrowRight: () => { if (collapsed.has(n.id)) { toggle(n); return n; } return shownKids(n)[0]; },
      ArrowLeft: () => { if (shownKids(n).length) { toggle(n); return n; } return nodes.get(n.parent); },
      Home: () => order[0], End: () => order[order.length - 1],
    }[event.key];
    if (event.key === 'Escape' && !panel.hidden) { event.preventDefault(); close(); return; }
    if (go) {
      event.preventDefault();
      const next = go();
      if (next) select(next, {replace: true, focus: true});
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      const id = event.currentTarget.dataset.id;
      if (!state.active || id !== state.active.id) select(nodes.get(id), {push: true, focus: true});
      else select(n, {focus: 'title'});
    }
  }

  function setView(view, push) {
    state.view = view;
    lz.querySelectorAll('.lz-views a').forEach(a => a.setAttribute('aria-selected', String(a.dataset.view === view)));
    select(state.active, {push, replace: !push});
  }
  lz.querySelectorAll('.lz-views a').forEach(a => {
    a.addEventListener('click', e => { e.preventDefault(); setView(a.dataset.view, true); });
    a.addEventListener('keydown', e => {
      const list = [...lz.querySelectorAll('.lz-views a')], i = list.indexOf(a);
      const step = {ArrowRight: 1, ArrowLeft: -1}[e.key];
      if (!step) return;
      e.preventDefault();
      const next = list[(i + step + list.length) % list.length];
      next.focus();
      setView(next.dataset.view, false);
    });
  });
  function pop() {
    const q = new URLSearchParams(location.search);
    if (location.pathname !== '/science' || q.get('view') !== 'tree') return false;
    state.view = q.get('lens') || 'landscape';
    state.goal = goals.has(q.get('goal')) ? q.get('goal') : '';
    lz.querySelectorAll('.lz-views a').forEach(a => a.setAttribute('aria-selected', String(a.dataset.view === state.view)));
    select(nodes.get(q.get('focus')) || null);
    return true;
  }

  // ---------- Search ----------
  const index = [...nodes.values()].map(n => ({n, text: (n.title + ' ' + (n.ref || '') + ' ' + TYPES[n.type]).toLowerCase()}));
  function find() {
    const terms = finder.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
    results.replaceChildren();
    results.hidden = !terms.length;
    if (!terms.length) return;
    const hits = index.filter(x => terms.every(t => x.text.includes(t))).slice(0, 12);
    if (!hits.length) h('li', 'No branch matches.', 'lz-none', results);
    for (const {n} of hits) {
      const b = h('button', '', '', h('li', '', '', results));
      b.type = 'button';
      h('b', n.title, '', b);
      h('small', ancestors(n).slice(0, -1).map(p => p.title).join(' › ') || TYPES[n.type], '', b);
      b.onclick = () => {
        finder.value = ''; find();
        const target = n.type === 'record' ? nodes.get(n.parent) : n;
        if (state.goal && !inGoal(target)) state.goal = '';
        select(target, {push: true, focus: true});
      };
    }
  }
  finder.addEventListener('input', find);
  finder.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); const b = results.querySelector('button'); if (b) b.click(); }
    if (e.key === 'Escape') { finder.value = ''; find(); }
  });

  lz.querySelector('.lz-bar').hidden = false;
  lz.querySelector('.lz-body').hidden = false;
  // Collapse all, show down to programs, or expand everything.
  lz.querySelectorAll('.lz-fold button').forEach(b => b.addEventListener('click', () => {
    collapsed.clear();
    for (const n of nodes.values()) {
      if (!branchKids(n).length) continue;
      if (b.dataset.fold === 'areas' && !n.parent) collapsed.add(n.id);
      if (b.dataset.fold === 'programs' && n.type === 'program') collapsed.add(n.id);
    }
    if (state.active && ancestors(state.active).slice(0, -1).some(p => collapsed.has(p.id))) select(null, {replace: true});
    else render();
  }));
  history.replaceState(snapshot(), '', location.href);
  select(state.active);
  if (state.active) requestAnimationFrame(() => select(state.active, {focus: true}));
  let live = true;
  document.fonts.ready.then(() => { if (live) { natural.clear(); render(false); } });
  let width = chart.clientWidth;
  const resize = new ResizeObserver(() => { if (chart.clientWidth !== width) { width = chart.clientWidth; render(false); } });
  resize.observe(chart);
  addEventListener('scroll', dock, {passive: true});
  return {pop, dispose() { live = false; resize.disconnect(); removeEventListener('scroll', dock); }};
};
