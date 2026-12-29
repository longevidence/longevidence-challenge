// Shared labels describe a link, never a visitor. Only the landing page loads app.js.
const campaignKeys = ['utm_source', 'utm_medium', 'utm_campaign', 'utm_content', 'utm_term', 'utm_id'];

function landingCampaign(query) {
  const tags = {};
  for (const key of campaignKeys) {
    const value = (query.get(key) || '').trim().toLowerCase().replace(/ +/g, '-');
    if (/^[a-z0-9][a-z0-9_-]{0,63}$/.test(value) && !/^(lck|phx|ghp|phc)_/.test(value)) tags[key] = value;
  }
  const code = (query.get('s') || '').toLowerCase();
  if (!tags.utm_source && /^[xit][0-9]{0,4}$/.test(code)) {
    tags.utm_source = {x: 'x', i: 'instagram', t: 'telegram'}[code[0]];
    if (code.length > 1) tags.utm_content ||= code;
  }
  if (!tags.utm_source && document.referrer) {
    const host = new URL(document.referrer).hostname;
    const matches = domain => host === domain || host.endsWith('.' + domain);
    if (['t.co', 'twitter.com', 'x.com'].some(matches)) tags.utm_source = 'x';
    else if (matches('instagram.com')) tags.utm_source = 'instagram';
    else if (matches('t.me') || matches('telegram.org')) tags.utm_source = 'telegram';
    else if (!matches('longevidence.org')) tags.utm_source = 'other';
  }
  tags.utm_source ||= 'direct';
  return tags;
}

function observeLanding() {
  // Keep the labels in memory for this page only. Clean the URL even on opt-out.
  const url = new URL(location.href);
  const query = new URLSearchParams(url.search);
  for (const key of ['s', ...campaignKeys, 'fbclid', 'igsh', 'twclid']) {
    if (query.has(key)) url.searchParams.delete(key);
  }
  if (url.href !== location.href) history.replaceState(history.state, '', url);

  if (!['https://longevidence.org', 'https://www.longevidence.org'].includes(location.origin)
      || navigator.doNotTrack === '1' || navigator.globalPrivacyControl) return;

  const tags = landingCampaign(query);
  const send = (event, details = {}) => {
    fetch('/challenge/api/visit', {
      method: 'POST', credentials: 'omit', keepalive: true, referrerPolicy: 'origin',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({event, ...tags, ...details}),
    }).catch(() => {});
  };
  // Only pass the public labels into a signup started from this page.
  document.querySelectorAll('a[href="/challenge/auth/github"], a[href="/challenge/account"]').forEach(link => {
    link.setAttribute('href', link.pathname + '?' + new URLSearchParams(tags));
  });
  document.querySelectorAll('a[href="#join"]').forEach(link => {
    link.addEventListener('click', () => send('join_clicked', {
      choice: link.closest('header') ? 'header' : link.closest('.hero') ? 'hero' : 'steps',
    }));
  });
  document.querySelector('.gh-btn').addEventListener('click', () => send('github_signup_clicked'));
  document.addEventListener('prompt-copied', e => send('prompt_copied', {choice: e.detail}));
}
observeLanding();

document.documentElement.classList.add('js');
const reveal = document.querySelectorAll('[data-draw]');
if ('IntersectionObserver' in window) {
  const io = new IntersectionObserver(entries => entries.forEach(e => {
    if (e.isIntersecting) { e.target.classList.add('in'); io.unobserve(e.target); }
  }), {threshold: 0.3});
  reveal.forEach(el => io.observe(el));
} else {
  reveal.forEach(el => el.classList.add('in'));
}

// Science-is-a-maze: a maze grows outward from one question, like a colony on a Petri dish. An agent (green dot) pushes
// at every open tip. A tip that runs into a dead end is ruled out (red ✕) and its corridor fades; corridors that keep
// feeding live tips get thicker. When the dish is full, one path from the centre is traced to an experiment worth
// running in a lab. Then a new maze grows.
const dish = document.querySelector('.dish');
if (dish) {
  const ctx = dish.getContext('2d');
  const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const N = 45, C = 22, RAD = 21.4, RATE = 5.2, TRACE = 1.4, HOLD = 3.2, FADE = .7;
  const INK = '#141414', DEAD = '#d4d2cb', BAD = '#d9442e', GOOD = '#1f8a45', SIGNAL = '#62e58a';
  const mulberry = a => () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };
  const clamp = v => Math.max(0, Math.min(1, v));
  const DIRS = [[1, 0], [-1, 0], [0, 1], [0, -1]];

  // Grow one maze. born[c] = step the cell was reached, end[c] = step its whole subtree was ruled out (Infinity if
  // any of its tips reached the rim), died = interior dead ends, path = centre → one rim tip.
  const grow = seed => {
    const r = mulberry(seed), M = N * N;
    const born = new Float32Array(M).fill(-1), par = new Int32Array(M).fill(-1), kids = new Uint8Array(M);
    const jx = new Float32Array(M), jy = new Float32Array(M);
    for (let i = 0; i < M; i++) { jx[i] = (r() - .5) * .22; jy[i] = (r() - .5) * .22; }
    const dist = c => Math.hypot(c % N - C, (c / N | 0) - C);
    const order = [], died = [], rim = [];
    const start = C * N + C;
    born[start] = 0; order.push(start);
    // the question splits four ways at once
    let tips = DIRS.map(([dx, dy]) => (C + dy) * N + C + dx), step = 1;
    for (const n of tips) { born[n] = .3 + r() * .6; par[n] = start; kids[start]++; order.push(n); }
    while (tips.length) {
      step++;
      const next = [];
      for (const c of tips) {
        if (r() < .22) { next.push(c); continue; }           // this agent is still reading
        const x = c % N, y = c / N | 0;
        const free = DIRS.map(([dx, dy]) => (y + dy) * N + x + dx).filter((n, i) => {
          const nx = x + DIRS[i][0], ny = y + DIRS[i][1];
          return nx >= 0 && ny >= 0 && nx < N && ny < N && born[n] < 0 && dist(n) <= RAD;
        });
        if (!free.length) { if (!kids[c]) (dist(c) > RAD - 1.6 ? rim : died).push([c, step]); continue; }
        // prefer heading outward, sometimes split in two
        free.sort((a, b) => dist(b) - dist(a) + (r() - .5) * 2.4);
        const take = r() < .38 && free.length > 1 ? 2 : 1;
        for (let k = 0; k < take; k++) { const n = free[k]; born[n] = step + r() * .6; par[n] = c; kids[c]++; order.push(n); next.push(n); }
      }
      tips = next;
    }
    const end = new Float32Array(M).fill(-1);
    for (const [c, s] of died) end[c] = s;
    for (const [c] of rim) end[c] = Infinity;
    for (let i = order.length - 1; i > 0; i--) { const c = order[i]; end[par[c]] = Math.max(end[par[c]], end[c]); }
    // the traced path: the rim tip farthest along the maze, roughly to the right
    let best = rim[0][0], bestScore = -1;
    for (const [c] of rim) { let d = 0; for (let k = c; k >= 0; k = par[k]) d++; const sc = d * (1 + .4 * Math.cos(Math.atan2((c / N | 0) - C, c % N - C))); if (sc > bestScore) { bestScore = sc; best = c; } }
    const path = []; for (let k = best; k >= 0; k = par[k]) path.unshift(k);
    const maxR = new Float32Array(step + 2);
    for (const c of order) { const s = Math.ceil(born[c]); maxR[s] = Math.max(maxR[s], dist(c)); }
    for (let s = 1; s < maxR.length; s++) maxR[s] = Math.max(maxR[s], maxR[s - 1]);
    // start tracing while the maze is still filling in: the trace chases growth along its path (never ahead of it)
    // and reaches the rim right as its last cell appears, not after the last stragglers stop
    const when = Array.from(order, c => born[c]).sort((a, b) => a - b);
    const ready = Math.max(when[Math.floor(when.length * .7)], born[best] - TRACE * RATE * .8);
    // one instance of each legend item gets a hand-lettered callout: an agent pushing out on the left, a dead end
    // ruled out mid-growth, and a thick corridor that feeds many live tips
    const ang = c => Math.atan2((c / N | 0) - C, c % N - C), depth = c => { let d = 0; for (let k = c; k >= 0; k = par[k]) d++; return d; };
    let lead = rim[0][0], leadScore = -1;
    for (const [c] of rim) { const sc = depth(c) * (1 - .6 * Math.cos(ang(c))); if (sc > leadScore) { leadScore = sc; lead = c; } }
    const agent = []; for (let k = lead; k >= 0; k = par[k]) agent.unshift(k);
    const dead = died.filter(([, d]) => d >= ready * .3 && d <= ready * .55).sort((a, b) => dist(b[0]) - Math.sin(ang(b[0])) * 3 - dist(a[0]) + Math.sin(ang(a[0])) * 3)[0]
      || died.slice().sort((a, b) => dist(b[0]) - dist(a[0]))[0];
    const feeds = new Uint16Array(M); for (const [c] of rim) feeds[c] = 1;
    for (let i = order.length - 1; i > 0; i--) { const c = order[i]; feeds[par[c]] += feeds[c]; }
    const taken = new Set([...path, ...agent]);
    let holds = path[Math.min(3, path.length - 1)], holdScore = -1;
    for (const c of order) { const d = dist(c); if (d < 4 || d > 9 || taken.has(c) || end[c] !== Infinity) continue; const sc = feeds[c] * (1 + .5 * Math.sin(ang(c))); if (sc > holdScore) { holdScore = sc; holds = c; } }
    return {born, par, end, jx, jy, order, died, rim, path, steps: step, maxR, ready, agent, dead, holds};
  };

  let W = 0, H = 0, dpr = 1, mz = grow(7), seed = 7, clock = 0, zoom = 0;
  const resize = () => {
    const b = dish.getBoundingClientRect(); dpr = Math.min(2, devicePixelRatio || 1);
    W = b.width; H = b.height; dish.width = Math.round(W * dpr); dish.height = Math.round(H * dpr);
  };
  const total = () => Math.max(mz.steps / RATE, mz.ready / RATE + TRACE, mz.born[mz.path[mz.path.length - 1]] / RATE) + .35 + HOLD + FADE;

  const render = t => {
    const s = t * RATE, {born, par, end, jx, jy, order} = mz;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    // the camera pulls back as the colony spreads
    const fit = Math.min(W, H) / 2 - 18;
    const want = fit / Math.max(mz.maxR[Math.min(mz.maxR.length - 1, Math.max(0, Math.ceil(s)))] + 1.5, 6);
    zoom = zoom ? zoom + (want - zoom) * .08 : want;
    const k = zoom, ox = W / 2, oy = H / 2;
    const X = c => ox + (c % N - C + jx[c]) * k, Y = c => oy + ((c / N | 0) - C + jy[c]) * k;
    const fadeOut = 1 - clamp((t - (total() - FADE)) / FADE);
    ctx.globalAlpha = fadeOut;
    ctx.lineCap = 'round'; ctx.lineJoin = 'round';

    // live weight: how many living cells each corridor feeds
    const w = new Float32Array(N * N);
    for (let i = order.length - 1; i > 0; i--) { const c = order[i]; if (born[c] <= s && end[c] > s) { w[c] += 1; w[par[c]] += w[c]; } }
    const thin = Math.max(.9, k * .13);
    // ruled-out corridors first, underneath
    ctx.strokeStyle = DEAD; ctx.lineWidth = thin;
    ctx.beginPath();
    for (let i = 1; i < order.length; i++) { const c = order[i]; if (born[c] <= s && end[c] <= s) { ctx.moveTo(X(par[c]), Y(par[c])); ctx.lineTo(X(c), Y(c)); } }
    ctx.stroke();
    // living corridors: thickness grows with what they feed
    ctx.strokeStyle = INK;
    for (let i = 1; i < order.length; i++) {
      const c = order[i]; if (born[c] > s || end[c] <= s) continue;
      const p = par[c], g = clamp(s - born[c] + 1), x1 = X(p), y1 = Y(p);
      ctx.lineWidth = Math.min(k * .5, thin + Math.log2(1 + w[c]) * k * .045);
      ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x1 + (X(c) - x1) * g, y1 + (Y(c) - y1) * g); ctx.stroke();
    }
    // agents at the open tips
    const dotR = Math.max(1.6, Math.min(5, k * .28));
    ctx.fillStyle = SIGNAL; ctx.strokeStyle = GOOD; ctx.lineWidth = Math.max(.8, dotR * .35);
    for (const c of order) {
      if (born[c] > s || end[c] <= s || hasKid(c, s)) continue;
      ctx.beginPath(); ctx.arc(X(c), Y(c), dotR, 0, 6.283); ctx.fill(); ctx.stroke();
    }
    // fresh dead ends get a red ✕
    ctx.strokeStyle = BAD; ctx.lineWidth = Math.max(1.2, k * .14);
    const xs = Math.max(2.2, Math.min(6, k * .32));
    for (const [c, d] of mz.died) {
      const a = s - d; if (a < 0 || a > 3.5) continue;
      ctx.globalAlpha = fadeOut * (1 - a / 3.5);
      const x = X(c), y = Y(c);
      ctx.beginPath(); ctx.moveTo(x - xs, y - xs); ctx.lineTo(x + xs, y + xs); ctx.moveTo(x + xs, y - xs); ctx.lineTo(x - xs, y + xs); ctx.stroke();
    }
    ctx.globalAlpha = fadeOut;
    // the question at the centre
    ctx.font = `${W < 560 ? 18 : 22}px Hand, 'Comic Sans MS', cursive`;
    ctx.textAlign = 'center'; ctx.fillStyle = INK;
    const qa = 1 - clamp((s - 4) / 4);
    if (qa > 0) { ctx.globalAlpha = fadeOut * qa; label('one big question', ox, oy - k * 1.6 - 8); ctx.globalAlpha = fadeOut; }
    // callouts: each legend item, once, on one real instance, joined by a dashed leader to a label outside the maze
    const edge = (mz.maxR[Math.min(mz.maxR.length - 1, Math.max(0, Math.ceil(s)))] + 1.2) * k;
    const win = (a, b) => clamp((s - a) / 1.5) * clamp((b - s) / 1.5);
    const callout = (c, text, a, color) => {
      if (a <= 0) return;
      const x = X(c), y = Y(c), side = x >= ox ? 1 : -1, lx = ox + side * edge, wide = W - 2 * edge > 380;
      ctx.globalAlpha = fadeOut * a; ctx.fillStyle = color; ctx.strokeStyle = color; ctx.lineWidth = 1.6;
      if (wide) {
        ctx.setLineDash([4, 5]); ctx.beginPath(); ctx.moveTo(x + side * 9, y); ctx.lineTo(lx, y); ctx.stroke(); ctx.setLineDash([]);
        ctx.textAlign = side > 0 ? 'left' : 'right'; label(text, lx + side * 10, y + 7);
      } else {
        const half = ctx.measureText(text).width / 2 + 6;
        ctx.textAlign = 'center'; label(text, Math.max(half, Math.min(W - half, x)), y < oy ? y - 16 : y + 28);
      }
      ctx.globalAlpha = fadeOut;
    };
    const A = mz.agent; let head = 0; while (head < A.length - 1 && born[A[head + 1]] <= s) head++;
    callout(A[head], 'an agent at work', win(4, mz.ready * .3 + 2), GOOD);
    if (mz.dead) {
      const [dc, dd] = mz.dead, da = win(dd, dd + 7);
      if (da > 0) {   // keep its ✕ visible for as long as the label is up
        ctx.globalAlpha = fadeOut * da; ctx.strokeStyle = BAD; ctx.lineWidth = Math.max(1.2, k * .14);
        const x = X(dc), y = Y(dc); ctx.beginPath(); ctx.moveTo(x - xs, y - xs); ctx.lineTo(x + xs, y + xs); ctx.moveTo(x + xs, y - xs); ctx.lineTo(x - xs, y + xs); ctx.stroke();
        callout(dc, 'dead end, ruled out', da, BAD);
      }
    }
    const hs = Math.max(mz.dead ? mz.dead[1] + 7.5 : 0, mz.ready * .55);
    callout(mz.holds, 'holds up, others build on it', win(hs, mz.ready + TRACE * RATE + 2), INK);
    ctx.textAlign = 'center';
    // once the dish is full, trace the path that held up all the way
    const tt = t - mz.ready / RATE;
    if (tt > 0) {
      const P = mz.path;
      let grown = 0; while (grown < P.length - 1 && born[P[grown + 1]] <= s) grown++;
      const n = Math.min(clamp(tt / TRACE) * (P.length - 1), grown), m = Math.floor(n);
      ctx.strokeStyle = GOOD; ctx.lineWidth = Math.max(3, k * .42);
      ctx.beginPath(); ctx.moveTo(X(P[0]), Y(P[0]));
      for (let i = 1; i <= m; i++) ctx.lineTo(X(P[i]), Y(P[i]));
      if (m < P.length - 1) { const a = P[m], b = P[m + 1], f = n - m; ctx.lineTo(X(a) + (X(b) - X(a)) * f, Y(a) + (Y(b) - Y(a)) * f); }
      ctx.stroke();
      ctx.beginPath(); ctx.arc(ox + jx[P[0]] * k, oy + jy[P[0]] * k, Math.max(4, k * .45), 0, 6.283); ctx.fillStyle = INK; ctx.fill();
      const arrived = Math.max(TRACE, (born[P[P.length - 1]] - mz.ready) / RATE);
      if (n >= P.length - 1 && tt > arrived) {
        const e = P[P.length - 1], ex = X(e), ey = Y(e), sa = clamp((tt - arrived) / .35), R = Math.max(9, k * .9) * (sa < 1 ? .4 + sa * .75 : 1);
        ctx.beginPath();
        for (let i = 0; i < 10; i++) { const a = -Math.PI / 2 + i * Math.PI / 5, rr = i % 2 ? R * .45 : R; ctx.lineTo(ex + Math.cos(a) * rr, ey + Math.sin(a) * rr); }
        ctx.closePath(); ctx.fillStyle = SIGNAL; ctx.fill(); ctx.strokeStyle = INK; ctx.lineWidth = 2; ctx.stroke();
        // label outside the dish, joined to the star by a dashed leader
        ctx.globalAlpha = fadeOut * sa; ctx.fillStyle = GOOD; ctx.strokeStyle = GOOD; ctx.lineWidth = 1.6;
        const side = ex >= ox ? 1 : -1, edge = (mz.maxR[mz.maxR.length - 1] + 1.2) * k, lx = ox + side * edge, wide = W - 2 * edge > 420;
        const half = ctx.measureText('worth an experiment in a lab').width / 2 + 6, tx = wide ? lx + side * 10 : Math.max(half, Math.min(W - half, ex)), ty = wide ? ey + 7 : (ey > oy ? ey + R + 24 : ey - R - 10);
        if (wide) { ctx.setLineDash([4, 5]); ctx.beginPath(); ctx.moveTo(ex + side * (R + 4), ey); ctx.lineTo(lx, ey); ctx.stroke(); ctx.setLineDash([]); }
        ctx.textAlign = wide ? (side > 0 ? 'left' : 'right') : 'center';
        label('worth an experiment in a lab', tx, ty);
        ctx.globalAlpha = fadeOut;
      }
    }
    ctx.globalAlpha = 1;
  };
  // hand lettering with a white halo so it reads over the corridors
  const label = (txt, x, y) => { ctx.lineWidth = 5; ctx.strokeStyle = '#fff'; ctx.strokeText(txt, x, y); ctx.fillText(txt, x, y); };
  // does c have a child already visible at step s?
  const hasKid = (c, s) => { const ch = kidsOf[c]; if (!ch) return false; for (const n of ch) if (mz.born[n] <= s) return true; return false; };
  let kidsOf = [];
  const index = () => { kidsOf = []; for (let i = 1; i < mz.order.length; i++) { const c = mz.order[i], p = mz.par[c]; (kidsOf[p] ||= []).push(c); } };
  index();

  resize();
  new ResizeObserver(() => { resize(); if (reduce || !running) render(reduce ? total() - FADE - .01 : clock); }).observe(dish);
  let running = false, last = 0;
  if (reduce) render(total() - FADE - .01);
  else {
    const frame = now => {
      if (!running) return;
      clock += Math.min(now - last, 50) / 1000; last = now;
      if (clock >= total()) { clock = 0; zoom = 0; mz = grow(seed += 101); index(); }
      render(clock);
      requestAnimationFrame(frame);
    };
    render(0);
    new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting && !running) { running = true; last = performance.now(); requestAnimationFrame(frame); }
      else if (!entry.isIntersecting) running = false;
    }, {threshold: .2}).observe(dish);
  }
  document.fonts && document.fonts.load('20px Hand');
}

const header = document.querySelector('.top');
const onScroll = () => header.classList.toggle('scrolled', scrollY > 8);
addEventListener('scroll', onScroll, {passive: true});
onScroll();

const museDialog = document.getElementById('muse-dialog');
if (museDialog && museDialog.showModal) {
  const invite = document.querySelector('.muse-invite');
  const prompt = museDialog.querySelector('textarea');
  const status = museDialog.querySelector('[role="status"]');
  invite.hidden = false;
  invite.querySelector('button').addEventListener('click', () => {
    status.textContent = '';
    museDialog.showModal();
    prompt.scrollTop = 0;
  });
  museDialog.querySelector('.cta').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(prompt.value);
      status.textContent = 'Copied ✓ Paste it into Meta Muse.';
    } catch {
      prompt.focus();
      prompt.select();
      status.textContent = 'Copy the selected text, then paste it into Meta Muse.';
    }
  });
}
