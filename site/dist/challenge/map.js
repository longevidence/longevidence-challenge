(() => {
  const root = document.querySelector('.research-map');
  if (!root) return;

  // ---------- Questions and hypotheses lists (unchanged behaviour) ----------
  const tabs = root.querySelectorAll('.map-nav a');
  function showSection(hash) {
    const results = hash === '#hypotheses' || hash === '#graveyard';
    tabs.forEach(link => {
      const current = (link.hash === '#hypotheses') === results;
      link.setAttribute('aria-current', String(current));
      root.querySelector(link.hash).hidden = !current;
    });
  }
  showSection(location.hash);
  window.addEventListener('hashchange', () => showSection(location.hash));
  tabs.forEach(link => link.addEventListener('click', event => {
    event.preventDefault();
    history.replaceState(history.state, '', location.pathname + location.search + link.hash);
    showSection(link.hash);
  }));

  const filters = root.querySelector('.map-filters');
  const rows = [...root.querySelectorAll('[data-node]')];
  if (rows.length) {
    const search = filters.querySelector('input');
    const area = filters.querySelector('select');
    const items = rows.map(row => ({row, area: row.dataset.area,
      search: [row.querySelector('.question-link').textContent, row.dataset.topic, row.dataset.node].join(' ').toLowerCase()}));
    const filter = () => {
      const terms = search.value.toLowerCase().trim().split(/\s+/);
      let count = 0;
      for (const item of items) {
        item.row.hidden = (area.value && item.area !== area.value) || !terms.every(term => item.search.includes(term));
        if (!item.row.hidden) count++;
      }
      filters.querySelector('[role=status]').textContent = count + (count === 1 ? ' question' : ' questions');
      root.querySelector('#no-matches').hidden = count > 0;
    };
    search.addEventListener('input', filter);
    area.addEventListener('change', filter);
    root.querySelector('#no-matches button').onclick = () => { search.value = area.value = ''; filter(); search.focus(); };
    filters.hidden = false;
    filter();
  }

  // ---------- Landscape ----------
  const lz = root.querySelector('#landscape');
  const blob = lz && lz.querySelector('#lz-data');
  if (!blob) return;
  const data = JSON.parse(blob.textContent);
  const svg = lz.querySelector('.lz-chart svg');
  const NS = svg.namespaceURI;
  const chart = lz.querySelector('.lz-chart');
  const panel = lz.querySelector('.lz-detail');
  const crumbs = lz.querySelector('.lz-crumbs');
  const finder = lz.querySelector('.lz-search input');
  const results = lz.querySelector('.lz-results');
  const TYPES = {area: 'Area', program: 'Program', mission: 'Mission', question: 'Question', record: 'Record'};
  const PLURAL = {area: 'Areas', program: 'Programs', mission: 'Missions', question: 'Questions', record: 'Records'};
  const EV = [['hypothesis', 'hypotheses'], ['contradiction', 'contradictions'], ['reproduced', 'reproduced'], ['observation', 'observations']];
  const LIMIT = 40;
  const motion = !matchMedia('(prefers-reduced-motion: reduce)').matches;
  const nodes = new Map(data.nodes.map(n => [n.id, Object.assign(n, {kids: [], back: []})]));
  const roots = [];
  for (const n of nodes.values()) (nodes.get(n.parent) || {kids: roots}).kids.push(n);
  for (const n of nodes.values()) for (const d of n.deps) nodes.get(d) && nodes.get(d).back.push(n.id);
  if (!roots.length) return;
  const state = {active: nodes.get(data.focus) || roots[0], view: data.view, more: new Set()};
  const els = new Map();
  let firstPaint = true;

  const ancestors = n => { const out = []; for (let p = n; p; p = nodes.get(p.parent)) out.unshift(p); return out; };
  const siblings = n => n.parent ? nodes.get(n.parent).kids : roots;
  const missionOf = n => { for (let p = n; p; p = nodes.get(p.parent)) if (p.mission) return p.mission; return null; };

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

  // Seeded wobble so every branch keeps the same hand-drawn shape between visits.
  function rng(seed) {
    let a = 0;
    for (const ch of seed) a = Math.imul(a ^ ch.charCodeAt(0), 2654435761);
    return () => { a = Math.imul(a ^ (a >>> 15), a | 1); a ^= a + Math.imul(a ^ (a >>> 7), a | 61); return ((a ^ (a >>> 14)) >>> 0) / 4294967296; };
  }
  function branch(x1, y1, x2, y2, seed) {
    const r = rng(seed), j = () => (r() - .5) * 3;
    const mx = (x1 + x2) / 2;
    return `M${x1},${y1} C${mx + j()},${y1 + j()} ${mx + j()},${y2 + j()} ${x2},${y2}`;
  }

  function columns(width) {
    const path = ancestors(state.active), k = path.length - 1;
    const kids = {items: state.active.kids, from: state.active};
    if (width < 640) return [{items: siblings(state.active), hi: state.active, from: nodes.get(state.active.parent)}, kids];
    if (k === 0) return [{items: roots, hi: state.active}, kids];
    return [{items: siblings(path[k - 1]), hi: path[k - 1], from: nodes.get(path[k - 1].parent)}, {items: path[k - 1].kids, hi: state.active, from: path[k - 1]}, kids];
  }

  function heading(col) {
    if (!col.items.length) return col.from && col.from.type === 'record' ? '' : 'Nothing below this yet';
    const types = [...new Set(col.items.map(n => n.type))];
    return types.map(t => PLURAL[t]).join(' · ');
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

  function glyph(n, g, x, y, w, s) {
    const v = state.view, bar = (x0, width, cls) => width > 0 && el('rect', {x: x0, y: y - 4, width: Math.max(2, width), height: 8, rx: 3, class: cls}, g);
    if (v === 'activity') {
      const total = n.h[0] + n.h[1];
      if (!total && n.u) {
        el('rect', {x, y: y - 5, width: 20, height: 10, rx: 3, class: 'g-unknown'}, g);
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
      if (n.pr) bar(x, (w - 26) * n.pr, 'g-pri');
      if (n.pri) el('text', {x: x + w - 20, y: y + 4, class: 'g-label'}, g, n.pri.replace('weight ', '×').split(' ')[0].slice(0, 6));
    } else if (v === 'opportunities' && n.opn) {
      const r = rng(n.id), pts = [];
      for (let i = 0; i <= 12; i++) { const a = i / 12 * Math.PI * 2, rr = 7 + (r() - .5) * 1.6; pts.push((x + 8 + Math.cos(a) * rr).toFixed(1) + ',' + (y + Math.sin(a) * rr).toFixed(1)); }
      el('path', {d: 'M' + pts.join(' L'), class: 'g-opp'}, g);
      el('text', {x: x + 8, y: y + 3.5, 'text-anchor': 'middle', class: 'g-q'}, g, n.opn);
    }
  }

  function fit(text, node, max) {
    if (node.getComputedTextLength() <= max) return;
    let s = text.slice(0, Math.max(4, Math.floor(max / 6.4)));
    node.textContent = s + '…';
    while (s.length > 4 && node.getComputedTextLength() > max) { s = s.slice(0, -2); node.textContent = s + '…'; }
  }

  function paintNode(n, x, y, colW, glyphW, opts, s) {
    let g = els.get(n.id);
    const fresh = !g;
    if (fresh) {
      g = el('g', {class: 'lz-node', 'data-id': n.id, role: 'treeitem'});
      g.addEventListener('click', () => select(n, {push: true}));
      g.addEventListener('keydown', key);
      els.set(n.id, g);
    }
    g.replaceChildren();
    g.setAttribute('data-type', n.type);
    g.classList.toggle('dim', !!opts.dim);
    g.classList.toggle('on', n === state.active);
    g.classList.toggle('path', !!opts.path);
    g.setAttribute('tabindex', n === state.active ? '0' : '-1');
    g.setAttribute('aria-selected', String(n === state.active));
    g.setAttribute('aria-level', String(ancestors(n).length));
    if (n.kids.length) g.setAttribute('aria-expanded', String(n === state.active || !!opts.path));
    else g.removeAttribute('aria-expanded');
    const val = value(n);
    g.setAttribute('aria-label', TYPES[n.type] + ': ' + n.title + (val ? '. ' + val : ''));
    el('title', {}, g, n.title + (val ? ' — ' + val : ''));
    el('rect', {x: -4, y: -opts.row / 2, width: colW - 8, height: opts.row, class: 'hit', rx: 6}, g);
    const r = {area: 6.5, program: 5.5, mission: 6, question: 4.5, record: 3.5}[n.type];
    if (n.type === 'mission') el('path', {d: `M0,${-r - 1} L${r + 1},0 L0,${r + 1} L${-r - 1},0 Z`, class: 'dot'}, g);
    else el('circle', {r, class: 'dot' + (n.type === 'record' && n.cat ? ' c-' + n.cat : '')}, g);
    const label = el('text', {x: 14, y: 4.5, class: 'lz-label'}, g, n.title);
    const labelW = colW - 30 - (glyphW ? glyphW + 30 : 0);
    if (glyphW) glyph(n, g, colW - glyphW - 34, 0, glyphW, s);
    g.dataset.fit = labelW;
    g.dataset.text = n.title;
    const to = `translate(${x}px, ${y}px)`;
    if (fresh) {
      g.style.transform = to;
      g.style.opacity = '0';
      svg.append(g);
      requestAnimationFrame(() => { g.style.opacity = ''; });
    } else g.style.transform = to;
    fit(n.title, label, labelW);
    g.dataset.end = Math.min(labelW, label.getComputedTextLength()) + 22;
    return g;
  }

  function render() {
    const width = chart.clientWidth;
    if (!width) return;
    const cols = columns(width);
    const share = cols.length === 3 ? [.25, .375, .375] : cols.length === 2 ? [.42, .58] : [1];
    let left = 6;
    cols.forEach((col, i) => { col.x = left; col.w = (width - 12) * share[i]; left += col.w; });
    const glyphFor = w => state.view === 'landscape' ? 0 : state.view === 'opportunities' ? 18 : Math.min(56, w * .17);
    const keep = new Set();
    const pos = new Map();
    const top = 46;
    let bottom = top;
    const visible = [];
    cols.forEach(col => {
      const full = state.more.has((col.from || {id: ''}).id) || col.items.length <= LIMIT;
      const list = full ? col.items : col.items.slice(0, LIMIT - 1);
      visible.push(...list);
      col.shown = list;
      col.rest = col.items.length - list.length;
    });
    const s = scale(visible.filter(n => n.type !== 'record'));
    svg.querySelectorAll('.lz-branch, .lz-head, .lz-more, .lz-cross, .lz-crosshead').forEach(e => e.remove());
    const under = el('g', {class: 'lz-branch'});
    svg.prepend(under);
    cols.forEach((col, i) => {
      el('text', {x: col.x + 4, y: 22, class: 'lz-head'}, svg, heading(col));
      let y = top;
      for (const n of col.shown) {
        const isPath = col.hi === n;
        const dim = col.hi && !isPath;
        const row = dim ? 24 : 30;
        y += row / 2;
        const gw = cols.length > 2 && i === 0 ? 0 : glyphFor(col.w);
        const g = paintNode(n, col.x + 10, y, col.w, gw, {dim, path: isPath && n !== state.active, row}, s);
        pos.set(n.id, {x: col.x + 10, y, end: gw ? col.x + col.w - 10 : col.x + 10 + Number(g.dataset.end)});
        keep.add(n.id);
        y += row / 2;
      }
      if (col.rest > 0) {
        const more = el('g', {class: 'lz-more', role: 'treeitem', tabindex: '-1'}, svg);
        more.style.transform = `translate(${col.x + 10}px, ${y + 14}px)`;
        el('text', {x: 14, y: 4.5}, more, '+ ' + col.rest + ' more');
        const open = () => { state.more.add((col.from || {id: ''}).id); render(); };
        more.addEventListener('click', open);
        more.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } });
        y += 30;
      }
      bottom = Math.max(bottom, y);
    });
    // Branches: from the highlighted node of each column to everything in the next one.
    cols.forEach((col, i) => {
      const next = cols[i + 1];
      if (!next || !next.from || !pos.has(next.from.id)) return;
      const a = pos.get(next.from.id);
      for (const n of next.shown) {
        const b = pos.get(n.id);
        const on = n === state.active || next.from === state.active || n.kids.includes(state.active);
        const start = Math.min(a.end, next.x - 24);
        el('path', {d: branch(start, a.y, b.x - 8, b.y, next.from.id + n.id), class: on ? 'on' : '', pathLength: 1}, under);
      }
    });
    // Cross-field links of the active branch, revealed on focus.
    const links = [...new Set([...state.active.deps, ...state.active.back, ...state.active.cross])].map(id => nodes.get(id)).filter(Boolean);
    const me = pos.get(state.active.id);
    if (links.length && me) {
      let y = bottom + 34;
      el('text', {x: me.x + 24, y, class: 'lz-crosshead'}, svg, 'Connected elsewhere');
      y += 8;
      const layer = el('g', {class: 'lz-cross'}, svg);
      for (const n of links.slice(0, 12)) {
        y += 26;
        const g = el('g', {class: 'lz-chip', role: 'treeitem', tabindex: '-1', 'aria-label': 'Connected: ' + n.title}, layer);
        g.style.transform = `translate(${me.x + 24}px, ${y}px)`;
        const why = state.active.deps.includes(n.id) ? 'needs' : state.active.back.includes(n.id) ? 'needed by' : 'linked';
        el('path', {d: branch(me.x, me.y + 6, me.x + 20, y, 'x' + n.id), class: 'dash', pathLength: 1}, layer);
        el('circle', {r: 3.5}, g);
        const t = el('text', {x: 10, y: 4.5}, g, why + ' · ' + n.title);
        fit(t.textContent, t, Math.max(200, cols[cols.length - 1].w - 40));
        g.addEventListener('click', () => select(n, {push: true}));
        g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(n, {push: true, focus: true}); } });
      }
      bottom = y + 10;
    }
    for (const [id, g] of els) if (!keep.has(id)) { g.remove(); els.delete(id); }
    svg.setAttribute('height', bottom + 24);
    svg.setAttribute('viewBox', `0 0 ${width} ${bottom + 24}`);
    svg.classList.toggle('animate', motion && !firstPaint);
    firstPaint = false;
    legendScale(s);
  }

  // ---------- Panel, breadcrumb, legend ----------
  function legendScale(s) {
    lz.querySelectorAll('.lz-legend').forEach(p => { p.hidden = p.dataset.view !== state.view; });
    let note = lz.querySelector('.lz-scale');
    if (!note) { note = h('p', '', 'lz-scale'); lz.querySelector('.lz-bar').before(note); }
    note.replaceChildren();
    const key = (cls, text) => { h('span', '', 'sw ' + cls, note); note.append(text + '  '); };
    if (state.view === 'activity') {
      key('g-auto', 'Routed by Longevidence'); key('g-chosen', 'Chosen by donors'); key('g-unknown', 'Unknown');
      note.append(s.h ? 'Full bar: ' + s.h.toFixed(1) + ' h over ' + data.period.activity_days + ' days.' : 'No measured agent time on these branches in the last ' + data.period.activity_days + ' days.');
    } else if (state.view === 'evidence') {
      EV.forEach(([one, many]) => key('g-' + one, many[0].toUpperCase() + many.slice(1)));
      note.append(s.ev ? 'Full bar: ' + s.ev + ' records.' : 'No evidence on these branches yet.');
    } else if (state.view === 'experiments') {
      key('g-design', 'Designs'); key('g-pending', 'Awaiting validation'); note.append(s.ex ? 'Full bar: ' + s.ex + '.' : 'Nothing designed or waiting here yet.');
    } else if (state.view === 'priorities') {
      key('g-pri', 'Priority set by people (P0 full bar, P1 60%, P2 30%, watch 10%; program bar = weight out of 4)');
    }
    note.hidden = !note.childNodes.length;
  }

  function crumbsFor(n) {
    crumbs.replaceChildren();
    const all = h('button', 'All areas', '', crumbs);
    all.type = 'button';
    all.onclick = () => select(roots[0], {push: true, focus: true});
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

  function detail(n) {
    panel.replaceChildren();
    const head = h('div', '', 'lz-detail-head', panel);
    h('span', TYPES[n.type] + (n.kind && n.type === 'record' ? ' · ' + n.kind : ''), 'lz-kind', head);
    if (n.ref) h('span', n.ref, 'mono', head);
    const sib = siblings(n);
    if (sib.length > 1) {
      for (const step of [-1, 1]) {
        const b = h('button', step < 0 ? '←' : '→', '', head);
        b.type = 'button';
        b.setAttribute('aria-label', (step < 0 ? 'Previous' : 'Next') + ' branch');
        b.onclick = () => select(sib[(sib.indexOf(n) + step + sib.length) % sib.length], {push: true});
      }
    }
    const sheet = h('button', 'Details', 'lz-sheet', head);
    sheet.type = 'button';
    sheet.setAttribute('aria-expanded', String(panel.classList.contains('open')));
    sheet.onclick = () => { panel.classList.toggle('open'); sheet.setAttribute('aria-expanded', String(panel.classList.contains('open'))); };
    const title = h('h2', n.title, '', panel);
    title.tabIndex = -1;
    if (n.summary) h('p', n.summary, 'lz-summary', panel);
    const dl = h('dl', '', 'lz-facts', panel);
    row(dl, 'Status', n.status && n.status !== 'open' ? n.status.replace(/_/g, ' ') : '');
    row(dl, 'Open tasks', n.type !== 'record' ? String(n.open) : '');
    row(dl, 'Agent time, ' + data.period.activity_days + ' days', n.type !== 'record' ? value(n, 'activity') : '');
    row(dl, 'Priority', n.pri);
    row(dl, 'Why', n.reason);
    row(dl, 'Evidence', value(n, 'evidence'));
    row(dl, 'Experiments', value(n, 'experiments'));
    if (n.op.length) {
      h('h3', 'Opportunities', '', panel);
      const ul = h('ul', '', 'lz-ops', panel);
      for (const o of n.op) {
        const li = h('li', '', '', ul);
        if (o.href) { const a = h('a', o.ref || 'Record', '', li); a.href = o.href; li.append(' '); }
        li.append(o.text);
      }
    } else if (n.opn) h('p', n.opn + ' opportunit' + (n.opn === 1 ? 'y' : 'ies') + ' further down this branch.', 'lz-note', panel);
    const actions = h('p', '', 'lz-actions', panel);
    if (n.href) { const a = h('a', n.type === 'mission' ? 'Mission page' : n.type === 'area' || n.type === 'program' ? 'Problem page' : 'Open record', 'lz-open', actions); a.href = n.href; }
    const mission = missionOf(n);
    const join = h('a', mission ? 'Work on this mission' : 'Join and let Longevidence choose', 'lz-join', actions);
    join.href = '/challenge/account' + (mission ? '?mission=' + encodeURIComponent(mission) : '');
    if (n.kids.length) {
      h('h3', 'Inside (' + n.kids.length + ')', '', panel);
      const ul = h('ul', '', 'lz-kids', panel);
      for (const k of n.kids.slice(0, 60)) {
        const b = h('button', k.title, 'lz-kid', h('li', '', '', ul));
        b.type = 'button';
        b.dataset.type = k.type;
        b.onclick = () => select(k, {push: true, focus: true});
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
    const q = new URLSearchParams(location.search);
    q.set('view', state.view);
    q.set('focus', state.active.id);
    return location.pathname + '?' + q + '#landscape';
  }

  function select(n, {push = false, replace = false, focus = false} = {}) {
    state.active = n;
    render();
    crumbsFor(n);
    const title = detail(n);
    if (push) history.pushState({focus: n.id, view: state.view}, '', url());
    else if (replace) history.replaceState({focus: n.id, view: state.view}, '', url());
    if (focus === 'title') title.focus({preventScroll: true});
    else if (focus) { const g = els.get(n.id); if (g) g.focus({preventScroll: true}); }
  }

  function key(event) {
    const n = state.active, sib = siblings(n), i = sib.indexOf(n);
    const go = {
      ArrowDown: () => sib[(i + 1) % sib.length], ArrowUp: () => sib[(i - 1 + sib.length) % sib.length],
      ArrowRight: () => n.kids[0], ArrowLeft: () => nodes.get(n.parent), Home: () => sib[0], End: () => sib[sib.length - 1],
    }[event.key];
    if (go) {
      event.preventDefault();
      const next = go();
      if (next) select(next, {replace: true, focus: true});
    } else if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      const id = event.currentTarget.dataset.id;
      if (id !== n.id) select(nodes.get(id), {push: true, focus: true});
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
  window.addEventListener('popstate', () => {
    const q = new URLSearchParams(location.search);
    const n = nodes.get(q.get('focus')) || roots[0];
    state.view = q.get('view') || 'landscape';
    lz.querySelectorAll('.lz-views a').forEach(a => a.setAttribute('aria-selected', String(a.dataset.view === state.view)));
    select(n);
  });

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
      b.onclick = () => { finder.value = ''; find(); select(n, {push: true, focus: true}); };
    }
  }
  finder.addEventListener('input', find);
  finder.addEventListener('keydown', e => {
    if (e.key === 'Enter') { e.preventDefault(); const b = results.querySelector('button'); if (b) b.click(); }
    if (e.key === 'Escape') { finder.value = ''; find(); }
  });

  // Questions list: "Show on map" focuses the same question in the landscape.
  for (const row of rows) {
    const locate = row.querySelector('.locate');
    const id = 'q:' + (row.querySelector('.question-link').getAttribute('href').match(/(\d+)$/) || [])[1];
    if (!locate || !nodes.has(id)) continue;
    locate.hidden = false;
    locate.onclick = () => { select(nodes.get(id), {push: true, focus: true}); lz.scrollIntoView({block: 'start'}); };
  }

  lz.querySelector('.lz-bar').hidden = false;
  lz.querySelector('.lz-body').hidden = false;
  lz.querySelector('.lz-text').open = false;
  history.replaceState({focus: state.active.id, view: state.view}, '', location.href);
  select(state.active);
  let width = chart.clientWidth;
  new ResizeObserver(() => { if (chart.clientWidth !== width) { width = chart.clientWidth; render(); } }).observe(chart);
})();
