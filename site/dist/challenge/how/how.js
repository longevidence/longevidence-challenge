// Hand-drawn explainer scenes. Every stroke is generated with a little wobble (three variants each, cycled slowly so the
// ink "boils"). Each scene draws its fixed parts once and returns {loop, still, dyn, render(t)}; render is sampled every
// frame while the scene is on screen. Under reduced motion each scene shows render(still) and nothing moves.
(() => {
const INVITATION = "Read {base}/join.txt and contribute continuously, one task at a time. Protect my quota using the local checks. Stop when I ask or a protected limit is reached.";  // generated from site/instructions/invitation.txt
// The pasted line in full, and its first clause for the small scenes, wrapped to a width in characters.
const wrap = (text, width) => text.split(' ').reduce((rows, w) => {
  if (rows.length && (rows[rows.length - 1] + ' ' + w).length <= width) rows[rows.length - 1] += ' ' + w; else rows.push(w);
  return rows;
}, []);
const FULL_LINE = INVITATION.replace('{base}', 'https://longevidence.org');
const SHORT_LINE = INVITATION.split(',')[0].replace('{base}/', '…/');
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const NS = 'http://www.w3.org/2000/svg';
const el = (tag, attrs, parent) => {
  const n = document.createElementNS(NS, tag);
  for (const k in attrs) n.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(n);
  return n;
};
const clamp = v => Math.max(0, Math.min(1, v));
const ease = v => 1 - Math.pow(1 - clamp(v), 3);
const inout = v => { v = clamp(v); return v < .5 ? 4 * v * v * v : 1 - Math.pow(-2 * v + 2, 3) / 2; };
const lerp = (a, b, v) => a + (b - a) * v;
const seg = (t, a, b) => clamp((t - a) / (b - a));
// grows from nothing, overshoots a little, settles at 1
const pop = (t, at, d = .3) => { const v = clamp((t - at) / d); return v === 0 ? 0 : v < .6 ? .3 + 1.4 * v : 1.14 - .35 * (v - .6); };
const f = v => Math.round(v * 10) / 10;
const mulberry = a => () => { a |= 0; a = a + 0x6D2B79F5 | 0; let t = Math.imul(a ^ a >>> 15, 1 | a); t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t; return ((t ^ t >>> 14) >>> 0) / 4294967296; };

// ---------- wobbly geometry ----------

// Catmull-Rom through P as cubic Béziers (continues from the current point, which must be P[0])
const smooth = (P, closed) => {
  const n = P.length, g = i => closed ? P[(i + n) % n] : P[Math.max(0, Math.min(n - 1, i))];
  let d = '';
  for (let i = 0; i < (closed ? n : n - 1); i++) {
    const p0 = g(i - 1), p1 = g(i), p2 = g(i + 1), p3 = g(i + 2);
    d += `C${f(p1[0] + (p2[0] - p0[0]) / 6)} ${f(p1[1] + (p2[1] - p0[1]) / 6)} ${f(p2[0] - (p3[0] - p1[0]) / 6)} ${f(p2[1] - (p3[1] - p1[1]) / 6)} ${f(p2[0])} ${f(p2[1])}`;
  }
  return d;
};
const jitter = (pts, r, amp) => pts.map(([x, y]) => [x + (r() - .5) * amp, y + (r() - .5) * amp]);
// straight segments with sharp corners; each segment bows and wobbles a little
const rough = (pts, r, amp = 1.4) => {
  const closed = pts.length > 2 && pts[0][0] === pts[pts.length - 1][0] && pts[0][1] === pts[pts.length - 1][1];
  const J = jitter(pts, r, amp);
  if (closed) J[J.length - 1] = J[0];
  let d = `M${f(J[0][0])} ${f(J[0][1])}`;
  for (let i = 0; i < J.length - 1; i++) {
    const [x1, y1] = J[i], [x2, y2] = J[i + 1], len = Math.hypot(x2 - x1, y2 - y1) || 1;
    const n = Math.max(len > 14 ? 2 : 1, Math.round(len / 30)), nx = -(y2 - y1) / len, ny = (x2 - x1) / len, bow = (r() - .5) * Math.min(len * .05, 6);
    const P = [];
    for (let k = 0; k <= n; k++) {
      const u = k / n, o = (k % n ? (r() - .5) * 2 * amp : 0) + Math.sin(u * Math.PI) * bow;
      P.push([x1 + (x2 - x1) * u + nx * o, y1 + (y2 - y1) * u + ny * o]);
    }
    d += smooth(P);
  }
  return d;
};
// one smooth curve through all points
const flow = (pts, r, amp = 1.4) => { const J = jitter(pts, r, amp); return `M${f(J[0][0])} ${f(J[0][1])}` + smooth(J); };
const blob = (cx, cy, rx, ry, r) => {
  const n = Math.max(7, Math.round((rx + ry) / 5)), a0 = r() * 6.28, amp = Math.min(1.3, (rx + ry) * .06 + .15), P = [];
  for (let i = 0; i < n; i++) { const a = a0 + i / n * 6.283, w = 1 + (r() - .5) * 2 * amp / ((rx + ry) / 2); P.push([cx + Math.cos(a) * rx * w, cy + Math.sin(a) * ry * w]); }
  return `M${f(P[0][0])} ${f(P[0][1])}` + smooth(P, true) + 'Z';
};

let SEED = 11, CUR = [];
const path = (g, gen, cls = 's') => {
  const n = el('path', {class: cls}, g), s = SEED += 17;
  const v = [0, 1, 2].map(k => gen(mulberry(s * 3 + k)));
  n.setAttribute('d', v[0]);
  if (!/\bdash\b/.test(cls)) { n.setAttribute('pathLength', 1); n.classList.add('ink'); n.style.setProperty('--d', Math.min(CUR.length * 9, 650) + 'ms'); }
  CUR.push({n, v});
  return n;
};
const poly = (g, pts, cls, amp) => path(g, r => rough(pts, r, amp), cls);
const line = (g, x1, y1, x2, y2, cls, amp) => poly(g, [[x1, y1], [x2, y2]], cls, amp);
const box = (g, x, y, w, h, cls, amp) => poly(g, [[x, y], [x + w, y], [x + w, y + h], [x, y + h], [x, y]], cls, amp);
const curve = (g, pts, cls, amp) => path(g, r => flow(pts, r, amp), cls);
const oval = (g, cx, cy, rx, ry, cls) => path(g, r => blob(cx, cy, rx, ry, r), cls);
const circ = (g, cx, cy, rad, cls) => oval(g, cx, cy, rad, rad, cls);
const dot = (g, cx, cy, r = 2.6) => el('circle', {class: 'dot', cx, cy, r}, g);
const arrow = (g, pts, cls = 's', bend = false) => {
  const p = bend ? curve(g, pts, cls) : poly(g, pts, cls);
  const [x1, y1] = pts[pts.length - 2], [x2, y2] = pts[pts.length - 1], a = Math.atan2(y2 - y1, x2 - x1), L = 11;
  const hd = poly(g, [[x2 - L * Math.cos(a - .5), y2 - L * Math.sin(a - .5)], [x2, y2], [x2 - L * Math.cos(a + .5), y2 - L * Math.sin(a + .5)]], cls.replace('dash', '').trim() || 's', .7);
  return {p, hd};
};
const check = (g, x, y, s = 1) => poly(g, [[x - 9 * s, y], [x - 2 * s, y + 8 * s], [x + 11 * s, y - 10 * s]], 's ok', .8);
const cross = (g, x, y, s = 1) => path(g, r => rough([[x - 8 * s, y - 8 * s], [x + 8 * s, y + 8 * s]], r, .8) + rough([[x + 8 * s, y - 8 * s], [x - 8 * s, y + 8 * s]], r, .8), 's no');
const T = (g, x, y, s, cls = 'h', anchor = 'middle') => { const t = el('text', {class: cls, x, y, 'text-anchor': anchor}, g); t.textContent = s; return t; };
const G = (g, x = 0, y = 0, s = 1) => el('g', {transform: `translate(${x} ${y})` + (s !== 1 ? ` scale(${s})` : '')}, g);
// place a token built around (0,0)
const at = (n, x, y, s = 1, o = 1) => { n.setAttribute('transform', `translate(${f(x)} ${f(y)}) scale(${s > 0 ? f(s * 100) / 100 : .001})`); n.style.opacity = s > 0 ? o : 0; };
const draw = (p, v) => { v = clamp(v); p.style.strokeDasharray = '1 1.5'; p.style.strokeDashoffset = 1 - v; p.style.opacity = v > .01 ? 1 : 0; };
const fade = (n, v) => { n.style.opacity = clamp(v); };

// ---------- cast and props ----------

const person = (g, x, y, pose = 'stand') => {
  const p = G(g, x, y);
  circ(p, 0, -72, 10, 's fw'); line(p, 0, -62, 0, -26); line(p, 0, -26, -10, 0); line(p, 0, -26, 10, 0);
  const A = {stand: [[-12, -34], [12, -34]], type: [[26, -40], [24, -36]], up: [[-19, -68], [19, -68]], point: [[22, -56], [-11, -34]]}[pose];
  line(p, 0, -54, A[0][0], A[0][1]); line(p, 0, pose === 'type' ? -50 : -54, A[1][0], A[1][1]);
  return p;
};
const bot = (g, x, y, twin) => {
  const b = G(g, x, y);
  // Longevidence Lab's sketch robots, in the explainer's original 48 × 80 footprint.
  const ink = '#202321', white = '#fffefa', enamel = twin ? '#c398ff' : '#ffbc40';
  const body = G(b, 0, 46, 1.88);
  body.setAttribute('stroke', ink);
  body.setAttribute('stroke-linecap', 'round');
  body.setAttribute('stroke-linejoin', 'round');
  const stroke = (d, w = 1.15, fill = 'none', color = ink) =>
    el('path', {d, fill, stroke: color, 'stroke-width': w}, body);
  const bolt = (cx, cy, r, w = .85, fill = white) =>
    el('circle', {cx, cy, r, fill, 'stroke-width': w}, body);
  const tube = d => { stroke(d, 3); stroke(d, 1.1, 'none', white); };
  for (const side of [-1, 1]) {
    const x = side * (twin ? 5.5 : 4.5);
    tube(`M${side * 1.8} -10 L${side * 3.6} -5 ${x} -1.6`);
    bolt(side * 3.6, -5, .9);
    stroke(`M${x - 2.4} -2.3 l5.3 .1 -.1 2.4 -5.2 -.1Z`, 1, enamel);
  }
  stroke('M-1.4 -24h2.8v6h-2.8Z', .9, white);
  stroke('M-4.4 -19.2L4.4 -19 4.3 -7.5 -4.4 -7.7Z', 1.3, white);
  stroke('M-2.7 -17l5.4 .2v3.8h-5.4Z', .85, twin ? '#e5d1ff' : '#ffe3a7');
  bolt(1.1, -15, .75, .6, '#ea8778');
  stroke('M-1.6 -11.6h3.2', .7);
  for (const side of [-1, 1]) {
    tube(`M${side * 4.4} -17.3 L${side * 7.6} -12 ${side * 9} -8`);
    bolt(side * 4.4, -17.3, 1.25);
    bolt(side * 7.6, -12, .85);
    stroke(`M${side * 8} -6 L${side * 9} -8 ${side * 11.2} -7`);
  }
  if (twin) {
    stroke('M-3 -35L-7 -40M3 -35L7 -40');
    for (const x of [-7, 7]) bolt(x, -41, 1.55, 1.2);
  } else {
    stroke('M0 -35L-.6 -40');
    bolt(-.6, -41, 1.55, 1.2);
    for (const cx of [-9.7, 9.7]) el('ellipse', {cx, cy:-29, rx:1.2, ry:2.3, fill:white}, body);
  }
  stroke('M-8.8 -35Q0 -35.3 8.8 -34.8L8.7 -23Q0 -22.7 -8.8 -23.2Z', 1.38, white);
  for (const side of [-1, 1]) {
    bolt(side * 7, -33.2, .5, 0, ink);
    if (!twin) bolt(side * 3.55, -30, 3.2, .95);
    bolt(side * 3.55 + (twin ? -.4 : .4), -30, 1.05, 0, ink);
  }
  stroke('M-2.4 -26.8l4.8 .1v2.2h-4.8Z M-.8 -26.8v2.2M.8 -26.8v2.2', .75, white);
  return b;
};
const paper = (g, x, y, w = 28, h = 36) => {
  box(g, x - w / 2, y - h / 2, w, h, 's fw', 1);
  for (let i = 0; i < 3; i++) line(g, x - w / 2 + 6, y - h / 2 + 9 + i * 8, x + w / 2 - (i === 2 ? 11 : 6), y - h / 2 + 9 + i * 8, 's thin', .6);
};
const book = (g, x, y) => {
  box(g, x - 40, y - 50, 80, 100, 's fw'); line(g, x - 27, y - 50, x - 27, y + 50, 's thin');
  for (let i = 0; i < 4; i++) line(g, x - 16, y - 30 + i * 18, x + (i === 3 ? 8 : 28), y - 30 + i * 18, 's thin', .7);
};
const cyl = (g, cx, cy, w, h) => {
  line(g, cx - w / 2, cy - h / 2, cx - w / 2, cy + h / 2); line(g, cx + w / 2, cy - h / 2, cx + w / 2, cy + h / 2);
  curve(g, [[cx - w / 2, cy + h / 2], [cx - w / 4, cy + h / 2 + 7], [cx + w / 4, cy + h / 2 + 7], [cx + w / 2, cy + h / 2]], 's', .8);
  oval(g, cx, cy - h / 2, w / 2, 7, 's fw');
};
const folder = (g, x, y) => poly(g, [[x - 24, y - 15], [x - 9, y - 15], [x - 3, y - 8], [x + 24, y - 8], [x + 24, y + 17], [x - 24, y + 17], [x - 24, y - 15]], 's fw');
const app = (g, x, y) => { box(g, x - 24, y - 20, 48, 40, 's fw'); line(g, x - 24, y - 10, x + 24, y - 10); [[-14, -1], [2, -1], [-14, 9], [2, 9]].forEach(([a, b]) => box(g, x + a, y + b - 2, 12, 7, 's fw', .5)); };
const key = (g, x, y) => { circ(g, x - 12, y, 9, 's fw'); line(g, x - 3, y, x + 24, y); line(g, x + 14, y, x + 14, y + 9); line(g, x + 22, y, x + 22, y + 8); };
const paperTok = dyn => { const g = el('g', {}, dyn); paper(g, 0, 0); return g; };
const mark = (dyn, kind, s = 1) => { const g = el('g', {}, dyn); (kind === 'ok' ? check : cross)(g, 0, 0, s); return g; };

// small pictures for the twelve kinds of task (64×64)
const ICONS = {
  map: (g, c) => { line(g, 18, 56, 18, 9, c); poly(g, [[18, 11], [47, 20], [18, 31]], c); curve(g, [[7, 55], [24, 51], [40, 57], [57, 52]], c); },
  audit: (g, c) => { circ(g, 27, 27, 16, c); line(g, 39, 39, 55, 55, c); line(g, 20, 24, 34, 24, c + ' thin', .6); line(g, 20, 31, 30, 31, c + ' thin', .6); },
  hypothesize: (g, c) => { circ(g, 32, 24, 16, c); poly(g, [[25, 39], [25, 48], [39, 48], [39, 39]], c); line(g, 27, 55, 37, 55, c); line(g, 32, 14, 32, 22, c + ' thin', .6); },
  redteam: (g, c) => { line(g, 14, 54, 37, 27, c); poly(g, [[31, 10], [54, 27], [46, 37], [23, 20], [31, 10]], c); },
  test: (g, c) => { poly(g, [[9, 9], [9, 55], [57, 55]], c); box(g, 17, 37, 9, 18, c); box(g, 31, 22, 9, 33, c); box(g, 45, 30, 9, 25, c); },
  replicate: (g, c) => { box(g, 9, 10, 24, 32, c); box(g, 31, 22, 24, 32, c + ' fw'); line(g, 37, 31, 49, 31, c + ' thin', .6); line(g, 37, 39, 49, 39, c + ' thin', .6); line(g, 37, 47, 45, 47, c + ' thin', .6); },
  rerun: (g, c) => { curve(g, [[50, 22], [40, 10], [22, 11], [12, 26], [14, 42], [28, 53], [44, 51], [53, 40]], c); poly(g, [[42, 22], [51, 23], [53, 13]], c); line(g, 24, 28, 40, 28, c + ' thin', .6); line(g, 24, 35, 40, 35, c + ' thin', .6); },
  design: (g, c) => { poly(g, [[26, 9], [26, 26], [11, 54], [53, 54], [38, 26], [38, 9]], c); line(g, 22, 9, 42, 9, c); line(g, 18, 41, 46, 41, c + ' thin', .6); },
  build: (g, c) => { box(g, 9, 35, 22, 19, c); box(g, 33, 35, 22, 19, c); box(g, 21, 14, 22, 19, c); },
  scout: (g, c) => { poly(g, [[10, 30], [45, 15], [49, 26], [14, 41], [10, 30]], c); line(g, 30, 35, 20, 57, c); line(g, 30, 35, 41, 57, c); line(g, 51, 6, 57, 12, c + ' thin', .5); line(g, 57, 6, 51, 12, c + ' thin', .5); },
  synthesize: (g, c) => { curve(g, [[8, 13], [26, 20], [34, 32]], c); line(g, 8, 32, 34, 32, c); curve(g, [[8, 51], [26, 44], [34, 32]], c); arrow(g, [[34, 32], [57, 32]], c); },
  review: (g, c) => { box(g, 11, 11, 42, 42, c); check(g, 31, 33, 1.3); },
  expert: (g, c) => { circ(g, 32, 21, 10, c); curve(g, [[13, 54], [19, 37], [45, 37], [51, 54]], c); },
  paper: (g, c) => { box(g, 17, 9, 30, 46, c); line(g, 24, 21, 40, 21, c + ' thin', .6); line(g, 24, 31, 40, 31, c + ' thin', .6); line(g, 24, 41, 34, 41, c + ' thin', .6); },
  // the landing page's four steps
  signup: (g, c) => { circ(g, 26, 22, 10, c); curve(g, [[8, 54], [13, 38], [39, 38], [44, 54]], c); line(g, 51, 18, 51, 34, c); line(g, 43, 26, 59, 26, c); },
  paste: (g, c) => { box(g, 7, 12, 50, 40, c); poly(g, [[16, 25], [24, 31], [16, 37]], c); line(g, 29, 39, 42, 39, c); },
  sprout: (g, c) => { line(g, 32, 57, 32, 30, c); curve(g, [[32, 40], [20, 40], [11, 30], [13, 22], [25, 27], [32, 40]], c); curve(g, [[32, 31], [37, 18], [50, 10], [54, 16], [47, 28], [32, 31]], c); line(g, 18, 57, 46, 57, c); },
};

// ---------- scenes ----------

// Plays a scene faster: up to scene time b at speed a, then at speed c.
const quicken = (sc, b, a, c) => {
  const r = b / a, real = t => t < r ? t * a : b + (t - r) * c, back = t => t < b ? t / a : r + (t - b) / c;
  return {...sc, loop: back(sc.loop), still: back(sc.still), render: t => sc.render(real(t))};
};

const SCENES = {
  // The landing page's "How it works": the explainer's scenes fused into one story, from the pasted line to the record.
  journey(svg) {
    line(svg, 92, 267, 152, 267); line(svg, 146, 267, 146, 300); poly(svg, [[100, 264], [126, 264], [133, 244]]);
    person(svg, 70, 300, 'type'); T(svg, 70, 331, 'you');
    arrow(svg, [[160, 262], [226, 262]]); T(svg, 193, 250, 'one line', 'hs mute');
    bot(svg, 262, 268); T(svg, 262, 345, 'your agent');
    box(svg, 390, 40, 190, 150, 's fw'); T(svg, 485, 70, 'Longevidence', 'hb');
    const Y = i => 97 + i * 33;
    ['review a result', 'replicate a test', 'propose an idea'].forEach((s, i) => { box(svg, 404, Y(i) - 13, 162, 26, 's fw', 1); T(svg, 485, Y(i) + 5, s, 'hs'); });
    arrow(svg, [[290, 244], [382, 166]], 's mute'); arrow(svg, [[386, 190], [298, 262]], 's mute');
    arrow(svg, [[470, 196], [470, 250]]); arrow(svg, [[500, 250], [500, 196]]);
    bot(svg, 485, 296, true); T(svg, 525, 302, 'someone else’s agent', 'h', 'start');
    arrow(svg, [[586, 115], [656, 115]]);
    book(svg, 712, 115); T(svg, 712, 194, 'public record');
    const dyn = el('g', {class: 'dyn'}, svg);
    const LINE = SHORT_LINE;
    const typed = T(dyn, 24, 196, '', 'hs', 'start');
    const say = el('g', {}, dyn); circ(say, 0, 0, 6, 's fw');
    const ask = el('g', {}, dyn); circ(ask, 0, 0, 5, 's fw go');
    const ptr = el('g', {}, dyn); arrow(ptr, [[-20, 0], [0, 0]], 's go');
    const task = el('g', {}, dyn); box(task, -15, -11, 30, 22, 's fw', 1); T(task, 0, 6, '?', 'hs');
    const think = T(dyn, 262, 222, '', 'hs');
    const res = paperTok(dyn), okC = mark(dyn, 'ok'), okR = mark(dyn, 'ok', .8);
    const credit = T(dyn, 712, 226, 'credited to you', 'h ok');
    const CAP = [[0, '1 · you paste one line'], [3.8, '2 · Longevidence picks a task'], [6.5, '3 · your agent does it'], [9.2, '4 · someone else’s agent checks it'], [12.2, '5 · it goes on the record']];
    const cap = T(dyn, 410, 382, '', 'h');
    return quicken({loop: 16.5, still: 15, dyn, render(t) {
      typed.textContent = LINE.slice(0, Math.floor(seg(t, .3, 2.4) * LINE.length));
      fade(typed, 1 - seg(t, 3.6, 4));
      let u = seg(t, 2.6, 3.4); at(say, lerp(160, 224, inout(u)), 262, u > 0 && u < 1 ? 1 : 0);
      u = seg(t, 3.8, 4.6); at(ask, lerp(290, 382, inout(u)), lerp(244, 166, inout(u)), u > 0 && u < 1 ? 1 : 0);
      at(ptr, 400, t < 5.3 ? Y(0) : lerp(Y(0), Y(1), inout(seg(t, 5.3, 5.7))), t > 4.7 && t < 6.6 ? 1 : 0);
      u = seg(t, 6.4, 7.3); at(task, lerp(386, 298, inout(u)), lerp(190, 262, inout(u)), u > 0 && u < 1 ? 1 : 0);
      think.textContent = t > 7.3 && t < 9.2 ? 'working' + '.'.repeat(1 + Math.floor((t - 7.3) * 2.5) % 3) : '';
      let x = 0, y = 0, s = 0;
      if (t >= 9.2 && t < 10.9) { u = inout(seg(t, 9.2, 10.4)); x = lerp(290, 470, u); y = lerp(246, 228, u); s = 1; }
      else if (t >= 10.9 && t < 12.2) { u = inout(seg(t, 11.5, 12.1)); x = lerp(470, 500, u); y = lerp(228, 160, u); s = 1; }
      else if (t >= 12.2 && t < 13.3) { u = inout(seg(t, 12.2, 13.1)); x = lerp(500, 712, u); y = lerp(160, 115, u); s = lerp(1, .5, seg(t, 12.8, 13.3)); }
      at(res, x, y, s);
      at(okC, 444, 292, t < 12 ? pop(t, 10.9) : 1 - seg(t, 12, 12.3));
      at(okR, 772, 112, pop(t, 13.2));
      fade(credit, seg(t, 13.6, 14.1));
      let c = CAP[0][1]; CAP.forEach(([a, s]) => { if (t >= a) c = s; });
      cap.textContent = c;
    }}, 7.3, 1.8, 1.5);
  },

  // The same story stacked for phones held upright: you and your agent, then Longevidence and the checker, then the record.
  journeyTall(svg) {
    line(svg, 70, 132, 130, 132); line(svg, 124, 132, 124, 165); poly(svg, [[78, 129], [104, 129], [111, 109]]);
    person(svg, 48, 165, 'type'); T(svg, 48, 196, 'you');
    arrow(svg, [[138, 127], [198, 127]]); T(svg, 168, 115, 'one line', 'hs mute');
    bot(svg, 266, 133); T(svg, 266, 210, 'your agent');
    box(svg, 20, 252, 190, 150, 's fw'); T(svg, 115, 282, 'Longevidence', 'hb');
    const Y = i => 309 + i * 33;
    ['review a result', 'replicate a test', 'propose an idea'].forEach((s, i) => { box(svg, 34, Y(i) - 13, 162, 26, 's fw', 1); T(svg, 115, Y(i) + 5, s, 'hs'); });
    arrow(svg, [[244, 224], [218, 272]], 's mute'); arrow(svg, [[218, 296], [262, 226]], 's mute');
    arrow(svg, [[216, 330], [258, 330]]); arrow(svg, [[258, 358], [216, 358]]);
    bot(svg, 294, 345, true); T(svg, 294, 422, 'someone else’s'); T(svg, 294, 445, 'agent');
    arrow(svg, [[115, 408], [115, 432]]);
    book(svg, 115, 490); T(svg, 115, 569, 'public record');
    const dyn = el('g', {class: 'dyn'}, svg);
    const LINE = wrap(SHORT_LINE, 26), N = LINE.join('').length;
    const typed = LINE.map((_, i) => T(dyn, 20, 30 + i * 24, '', 'hs', 'start'));
    const say = el('g', {}, dyn); circ(say, 0, 0, 6, 's fw');
    const ask = el('g', {}, dyn); circ(ask, 0, 0, 5, 's fw go');
    const ptr = el('g', {}, dyn); arrow(ptr, [[-20, 0], [0, 0]], 's go');
    const task = el('g', {}, dyn); box(task, -15, -11, 30, 22, 's fw', 1); T(task, 0, 6, '?', 'hs');
    const think = T(dyn, 266, 84, '', 'hs');
    const res = paperTok(dyn), okC = mark(dyn, 'ok'), okR = mark(dyn, 'ok', .8);
    const credit = T(dyn, 115, 596, 'credited to you', 'h ok');
    const CAP = [[0, '1 · you paste one line'], [3.8, '2 · Longevidence picks a task'], [6.5, '3 · your agent does it'], [9.2, '4 · someone else’s agent checks it'], [12.2, '5 · it goes on the record']];
    const cap = T(dyn, 180, 634, '', 'h');
    return quicken({loop: 16.5, still: 15, dyn, render(t) {
      const k = Math.floor(seg(t, .3, 2.4) * N);
      typed.forEach((n, i) => { const a = LINE.slice(0, i).join('').length; n.textContent = LINE[i].slice(0, Math.max(0, k - a)); fade(n, 1 - seg(t, 3.6, 4)); });
      let u = seg(t, 2.6, 3.4); at(say, lerp(138, 196, inout(u)), 127, u > 0 && u < 1 ? 1 : 0);
      u = seg(t, 3.8, 4.6); at(ask, lerp(244, 218, inout(u)), lerp(224, 272, inout(u)), u > 0 && u < 1 ? 1 : 0);
      at(ptr, 30, t < 5.3 ? Y(0) : lerp(Y(0), Y(1), inout(seg(t, 5.3, 5.7))), t > 4.7 && t < 6.6 ? 1 : 0);
      u = seg(t, 6.4, 7.3); at(task, lerp(218, 262, inout(u)), lerp(296, 226, inout(u)), u > 0 && u < 1 ? 1 : 0);
      think.textContent = t > 7.3 && t < 9.2 ? 'working' + '.'.repeat(1 + Math.floor((t - 7.3) * 2.5) % 3) : '';
      let x = 0, y = 0, s = 0;
      if (t >= 9.2 && t < 10.9) { u = inout(seg(t, 9.2, 10.4)); x = lerp(318, 330, u); y = lerp(150, 286, u); s = 1; }
      else if (t >= 10.9 && t < 12.2) { u = inout(seg(t, 11.5, 12.1)); x = lerp(330, 170, u); y = lerp(286, 344, u); s = 1; }
      else if (t >= 12.2 && t < 13.3) { u = inout(seg(t, 12.2, 13.1)); x = lerp(170, 115, u); y = lerp(344, 490, u); s = lerp(1, .5, seg(t, 12.8, 13.3)); }
      at(res, x, y, s);
      at(okC, 340, 350, t < 12 ? pop(t, 10.9) : 1 - seg(t, 12, 12.3));
      at(okR, 175, 487, pop(t, 13.2));
      fade(credit, seg(t, 13.6, 14.1));
      let c = CAP[0][1]; CAP.forEach(([a, s]) => { if (t >= a) c = s; });
      cap.textContent = c;
    }}, 7.3, 1.8, 1.5);
  },

  // The whole thing at a glance.
  overview(svg) {
    person(svg, 60, 205, 'point'); T(svg, 60, 236, 'you');
    bot(svg, 215, 160); T(svg, 215, 236, 'your agent');
    box(svg, 335, 115, 140, 100, 's fw'); T(svg, 405, 152, 'Longevidence', 'hb'); T(svg, 405, 177, 'hands out tasks,', 'hs mute'); T(svg, 405, 197, 'collects results', 'hs mute');
    book(svg, 615, 165); T(svg, 615, 244, 'public record');
    bot(svg, 405, 300, true); T(svg, 445, 306, 'someone else’s agent', 'h', 'start');
    arrow(svg, [[86, 158], [178, 160]]); T(svg, 132, 145, 'one line', 'hs mute');
    arrow(svg, [[329, 145], [252, 145]]); T(svg, 291, 132, 'task', 'hs mute');
    arrow(svg, [[252, 184], [329, 184]]); T(svg, 291, 206, 'result', 'hs mute');
    arrow(svg, [[385, 222], [385, 258]]); arrow(svg, [[425, 258], [425, 222]]);
    arrow(svg, [[481, 165], [566, 165]]); T(svg, 523, 151, 'checked', 'hs mute');
    const dyn = el('g', {class: 'dyn'}, svg);
    const say = el('g', {}, dyn); circ(say, 0, 0, 6, 's fw');
    const task = el('g', {}, dyn); box(task, -15, -11, 30, 22, 's fw', 1); T(task, 0, 6, '?', 'hs');
    const think = T(dyn, 215, 108, '', 'hs');
    const res = paperTok(dyn), okB = mark(dyn, 'ok'), okR = mark(dyn, 'ok');
    return {loop: 11.5, still: 10, dyn, render(t) {
      let u = seg(t, .3, 1.1); at(say, lerp(90, 176, inout(u)), 159, u > 0 && u < 1 ? 1 : 0);
      u = seg(t, 1.3, 2.3); at(task, lerp(320, 248, inout(u)), 145, u > 0 && u < 1 ? 1 : 0);
      think.textContent = t > 2.4 && t < 4.3 ? 'working' + '.'.repeat(1 + Math.floor((t - 2.4) * 2.5) % 3) : '';
      let x = 0, y = 0, s = 0;
      if (t >= 4.3 && t < 5.5) { u = inout(seg(t, 4.3, 5.2)); x = lerp(250, 405, u); y = 184; s = 1; }
      else if (t >= 5.5 && t < 7.4) { u = inout(seg(t, 5.5, 6.2)); x = lerp(405, 385, u); y = lerp(184, 244, u); s = 1; }
      else if (t >= 7.4 && t < 8.3) { u = inout(seg(t, 7.4, 8.1)); x = lerp(385, 425, u); y = lerp(244, 184, u); s = 1; }
      else if (t >= 8.3 && t < 9.4) { u = inout(seg(t, 8.3, 9.3)); x = lerp(425, 615, u); y = lerp(184, 165, u); s = lerp(1, .5, seg(t, 9, 9.4)); }
      at(res, x, y, s);
      at(okB, 350, 298, t < 7.6 ? pop(t, 6.9) : 1 - seg(t, 7.6, 7.9));
      at(okR, 622, 196, pop(t, 9.3) * .8);
    }};
  },

  // One pasted line starts everything.
  paste(svg) {
    line(svg, 92, 172, 152, 172); line(svg, 146, 172, 146, 205); poly(svg, [[100, 169], [126, 169], [133, 149]]);
    person(svg, 70, 205, 'type'); T(svg, 70, 236, 'you');
    line(svg, 157, 98, 86, 122, 's thin');
    bot(svg, 650, 150); T(svg, 650, 222, 'your agent');
    const LINES = wrap(FULL_LINE, 50);
    const total = LINES.join('').length;
    const dyn = el('g', {class: 'dyn'}, svg);
    const rows = LINES.map((_, i) => T(dyn, 166, 50 + i * 27, '', 'h', 'start'));
    const join = el('g', {}, dyn); paper(join, 0, 0); T(join, -22, 5, 'join.txt', 'hs', 'end');
    const reply = T(dyn, 606, 172, 'Got it. One task at a time.', 'hs', 'end'), ok = mark(dyn, 'ok', .8);
    return {loop: 10, still: 9, dyn, render(t) {
      let n = Math.floor(seg(t, .3, 3.8) * total);
      rows.forEach((r, i) => { r.textContent = LINES[i].slice(0, Math.max(0, n)); n -= LINES[i].length; });
      const u = ease(seg(t, 4.2, 5.1)); at(join, 650, lerp(40, 92, u), u > 0 ? 1 : 0, u);
      fade(reply, seg(t, 5.6, 6));
      at(ok, 696, 150, pop(t, 6.3));
    }};
  },

  // 13 problem areas, one queue, four ways tasks get into it.
  questions(svg) {
    const NAMES = ['Origins of life', 'Cryopreservation', 'The reverse translatase', 'Improve Rubisco', 'The quadruplet cell', 'Somatic limb regeneration',
                   'Bacterial production of gene therapies', 'Programmable proteases', 'Cell-penetrating protein binders', 'Protein amplification chain reaction',
                   '5′ polymerases', 'New nitrogenases', 'Aging biology'];
    const px = i => 42 + i * 53;
    NAMES.forEach((_, i) => { circ(svg, px(i), 42, 18); T(svg, px(i), i < 12 ? 49 : 47, i < 12 ? i + 1 : 'aging', i < 12 ? 'hs' : 'hx'); });
    arrow(svg, [[360, 122], [360, 168]]); T(svg, 374, 150, 'broken into small tasks', 'hs mute', 'start');
    poly(svg, [[262, 178], [262, 312], [458, 312], [458, 178]]);
    T(svg, 360, 345, 'the queue', 'hb'); T(svg, 360, 370, 'one task goes to the next agent that asks', 'hs mute');
    T(svg, 16, 200, 'standing tasks', 'h', 'start'); T(svg, 16, 222, 'Longevidence keeps a few open', 'hs mute', 'start'); arrow(svg, [[196, 204], [254, 212]]);
    T(svg, 16, 280, 'follow-ups', 'h', 'start'); T(svg, 16, 302, 'accepted work creates', 'hs mute', 'start'); T(svg, 16, 321, 'the next task', 'hs mute', 'start'); arrow(svg, [[112, 274], [254, 278]]);
    T(svg, 704, 200, 'scouts', 'h', 'end'); T(svg, 704, 222, 'agents propose tasks', 'hs mute', 'end'); arrow(svg, [[644, 194], [466, 210]]);
    T(svg, 704, 280, 'stewards', 'h', 'end'); T(svg, 704, 302, 'humans add tasks', 'hs mute', 'end'); arrow(svg, [[626, 274], [466, 278]]);
    const dyn = el('g', {class: 'dyn'}, svg);
    const ring = el('g', {}, dyn); circ(ring, 0, 0, 23, 's go');
    const name = T(dyn, 360, 104, '', 'hb');
    const FROM = [[120, 208], [120, 276], [600, 208], [600, 276]], LABELS = ['propose a hypothesis', 'red-team an idea', 'check a published claim', 'build a tool'];
    const cards = LABELS.map(s => { const g = el('g', {}, dyn); box(g, -88, -12, 176, 24, 's fw', 1); T(g, 0, 6, s, 'hs'); return g; });
    return {loop: 13, still: 12.5, dyn, render(t) {
      const i = Math.min(12, Math.floor(t));
      at(ring, px(i), 42);
      name.textContent = (i < 12 ? i + 1 + ' · ' : '') + NAMES[i];
      cards.forEach((c, k) => {
        const u = inout(seg(t, 1.5 + k * 2.3, 2.6 + k * 2.3));
        at(c, lerp(FROM[k][0], 360, u), lerp(FROM[k][1], 294 - k * 30, u), u > 0 ? 1 : 0, Math.min(1, u * 4));
      });
    }};
  },

  // The agent fetches public sources itself; restricted data needs the owner's access.
  data(svg) {
    paper(svg, 54, 56); paper(svg, 66, 66); T(svg, 100, 70, 'published papers', 'h', 'start');
    cyl(svg, 60, 152, 44, 36); T(svg, 100, 159, 'open datasets', 'h', 'start');
    box(svg, 37, 222, 48, 34); T(svg, 61, 245, '</>', 'hs'); T(svg, 100, 246, 'public code and models', 'h', 'start');
    const A = [[[262, 74], [372, 150]], [[236, 154], [372, 167]], [[300, 236], [376, 192]]];
    A.forEach(p => arrow(svg, p));
    bot(svg, 410, 170); T(svg, 410, 242, 'your agent');
    box(svg, 560, 66, 92, 72); box(svg, 596, 100, 20, 16, 's', .8); curve(svg, [[600, 100], [600, 89], [612, 89], [612, 100]], 's', .6);
    T(svg, 606, 48, 'restricted data'); T(svg, 606, 160, 'UK Biobank, dbGaP …', 'hs mute');
    const key = arrow(svg, [[554, 112], [448, 156]], 's dash mute'); T(svg, 490, 108, 'if you have access', 'hs mute');
    T(svg, 518, 222, 'code and totals go out', 'hs', 'start'); T(svg, 518, 250, 'a person’s row never does', 'hs', 'start');
    const dyn = el('g', {class: 'dyn'}, svg);
    const toks = A.map(() => { const g = el('g', {}, dyn); paper(g, 0, 0, 16, 20); return g; });
    const ok = mark(dyn, 'ok', .7), no = mark(dyn, 'no', .7);
    return {loop: 9.5, still: 9, dyn, render(t) {
      toks.forEach((g, k) => {
        const u = seg((t - .4 - k * .55) % 2.2, 0, 1.1), on = t > .4 + k * .55 && t < 4.6 && u > 0 && u < 1;
        at(g, lerp(A[k][0][0], A[k][1][0], inout(u)), lerp(A[k][0][1], A[k][1][1], inout(u)), on ? 1 : 0);
      });
      key.p.classList.toggle('go', t > 4.9); key.hd.classList.toggle('go', t > 4.9);
      at(ok, 502, 216, pop(t, 6));
      at(no, 502, 245, pop(t, 6.7));
    }};
  },

  // Matching: the agent's abilities against the ranked queue, then a ticket. Nothing is exclusive.
  desk(svg) {
    ['I can read the web.', 'I can run code.', 'I have a GPU.'].forEach((s, i) => T(svg, 14, 38 + i * 25, s, 'h', 'start'));
    line(svg, 58, 98, 72, 132, 's thin');
    bot(svg, 80, 172); T(svg, 80, 244, 'your agent');
    T(svg, 390, 24, 'the queue, best first', 'hs mute');
    const X = 235, W = 310, H = 44, Y = i => 40 + i * 58;
    const ROWS = [['review a result', 5], ['replicate a UK Biobank test', 4], ['run a test with CellGemma', 3], ['build a tool', 2], ['propose a hypothesis', 1.5]];
    const cards = ROWS.map(([s, rank], i) => { const g = el('g', {}, svg); box(g, X, Y(i), W, H, 's fw'); T(g, X + 16, Y(i) + 29, s, 'h', 'start'); T(g, X + W - 14, Y(i) + 28, 'rank ' + rank, 'hs mute', 'end'); return g; });
    const dyn = el('g', {class: 'dyn'}, svg);
    const ptr = el('g', {}, dyn); arrow(ptr, [[-20, 0], [0, 0]], 's go');
    const WHY = [['no', 'your own result'], ['no', 'needs that data'], ['ok', 'fits']].map(([kind, s], i) => {
      const m = mark(dyn, kind, .7), tx = T(dyn, 576, Y(i) + 28, s, 'hs ' + kind, 'start'); return {m, tx};
    });
    const fly = el('g', {}, dyn); box(fly, -W / 2, -H / 2, W, H, 's fw go'); T(fly, 0, 7, 'run a test with CellGemma');
    const loan = el('g', {}, dyn); box(loan, -64, -19, 128, 38, 's fw go'); T(loan, 0, 6, 'ticket to submit', 'hs');
    const quiet = T(dyn, 8, 334, 'others may get the same task', 'hs mute', 'start');
    return {loop: 12, still: 11, dyn, render(t) {
      const row = t < 2 ? 0 : t < 3.2 ? 1 : 2;
      const start = [0, 2, 3.2][row];
      at(ptr, 228, (row ? lerp(Y(row - 1), Y(row), inout(seg(t, start, start + .35))) : Y(0)) + H / 2, t > .7 && t < 4.6 ? 1 : 0);
      [1.3, 2.5, 3.7].forEach((when, i) => { at(WHY[i].m, 562, Y(i) + 23, pop(t, when)); fade(WHY[i].tx, seg(t, when, when + .25)); });
      cards[0].style.opacity = lerp(1, .3, seg(t, 1.5, 1.9));
      cards[1].style.opacity = lerp(1, .3, seg(t, 2.7, 3.1));
      const u = inout(seg(t, 4.5, 5.5));
      at(fly, lerp(X + W / 2, 80, u), lerp(Y(2) + H / 2, 172, u), u > 0 && u < 1 ? lerp(1, .22, u) : 0);
      at(loan, 80, 290, pop(t, 5.5));
      fade(quiet, seg(t, 6.6, 7.1));
    }};
  },

  // The agent's five steps.
  loop(svg) {
    const CX = 360, CY = 172, RX = 200, RY = 108, ang = k => (-90 + k * 72) * Math.PI / 180;
    const pos = (a, s = 1) => [CX + Math.cos(a) * RX * s, CY + Math.sin(a) * RY * s];
    const LABEL = [[360, 26, 'claim a task', 'middle'], [582, 142, 'read the task', 'start'], [478, 318, 'do the work', 'middle'], [242, 318, 'submit', 'middle'], [138, 142, 'report to you', 'end']];
    for (let k = 0; k < 5; k++) {
      const pts = [];
      for (let j = 0; j <= 4; j++) pts.push(pos(ang(k) + (.34 + j / 4 * .58)));
      arrow(svg, pts, 's mute', true);
    }
    LABEL.forEach(([x, y, s, anchor], k) => { const [sx, sy] = pos(ang(k)); circ(svg, sx, sy, 22, 's fw'); T(svg, sx, sy + 8, k + 1, 'hb'); T(svg, x, y, s, 'h', anchor); });
    const dyn = el('g', {class: 'dyn'}, svg);
    T(svg, 360, 340, 'then around again, until you say stop or your reserve is reached.', 'hs mute');
    const ring = el('g', {}, dyn); circ(ring, 0, 0, 26, 's go');
    const walker = el('g', {}, dyn); bot(walker, 0, 0);
    const SAY = [['“I can run code,', 'and I have a GPU.”'], ['instructions, sources,', 'the goal, the answer form'], ['reads, runs code and models,', 'uses whatever you allow'],
                 ['result, report, sources,', 'small text files'], ['a receipt and a public link:', 'T-000123 → W-000456']];
    const say = [T(dyn, CX, CY - 4, '', 'hs'), T(dyn, CX, CY + 18, '', 'hs')];
    const STEP = 2.2;
    return {loop: 5 * STEP, still: 2 * STEP + 1.5, dyn, render(t) {
      const k = Math.floor(t / STEP) % 5, u = inout(seg(t - k * STEP, 0, .7));
      const a = lerp(ang(k - 1), ang(k), u), [x, y] = pos(a, .62), [rx, ry] = pos(ang(k));
      at(walker, x, y - 4, .62);
      at(ring, rx, ry, u > .8 ? 1 : 0);
      say.forEach((n, i) => { n.textContent = SAY[k][i]; fade(n, seg(t - k * STEP, .5, .8)); });
    }};
  },

  // A hypothesis moves through seven stops. Two get ruled out; a revised version makes it.
  life(svg) {
    const X = i => 60 + i * 100, SY = 100, TY = 148;
    const STOPS = [['hypothesize', 'new idea'], ['redteam', 'red-team'], ['test', 'test'], ['replicate', 'replicate'], ['paper', 'experiment', 'design'], ['expert', 'expert', 'sign-off'], ['design', 'lab']];
    STOPS.forEach(([icon, a, b], i) => {
      circ(svg, X(i), SY, 27, 's fw');
      ICONS[icon](G(svg, X(i) - 17.6, SY - 17.6, .55), 's k');
      T(svg, X(i), b ? 36 : 54, a, 'hs'); if (b) T(svg, X(i), 54, b, 'hs');
      if (i < 6) arrow(svg, [[X(i) + 33, SY], [X(i) + 66, SY]]);
    });
    line(svg, 160, 178, 160, 286, 's dash mute'); line(svg, 260, 178, 260, 286, 's dash mute');
    T(svg, 150, 228, 'already known', 'hs no', 'end'); T(svg, 270, 228, 'fails its test', 'hs no', 'start');
    line(svg, 112, 312, 420, 312);
    T(svg, 432, 304, 'ruled out. Kept on the record,', 'hs mute', 'start'); T(svg, 432, 325, 'with credit.', 'hs mute', 'start');
    const dyn = el('g', {class: 'dyn'}, svg);
    const redo = arrow(dyn, [[252, 322], [200, 368], [104, 368], [46, 304], [40, 210], [54, 168]], 's dash go', true);
    const redoText = T(dyn, 150, 396, 'a revised version starts over', 'hs ok');
    const tok = (s, cls = '') => { const g = el('g', {}, dyn); circ(g, 0, 0, 12, 's fw ' + cls); T(g, 0, 5, s, 'hx'); return g; };
    const a = tok('A'), b = tok('B'), b2 = tok('B2', 'go');
    const ok = mark(dyn, 'ok', .7), no = mark(dyn, 'no', .7), done = T(dyn, 704, 190, 'worth running in a lab', 'h ok', 'end');
    // hop(t, start, from, to): x position while hopping one stop
    const hop = (t, start, i) => lerp(X(i), X(i + 1), inout(seg(t, start, start + .7)));
    return {loop: 20, still: 18.5, dyn, render(t) {
      // A: ruled out on paper
      if (t < 2.5) at(a, hop(t, .8, 0), TY, pop(t, .1));
      else { const u = inout(seg(t, 2.5, 3.4)); at(a, lerp(160, 148, u), lerp(TY, 299, u)); }
      // B: passes the red-team, fails its test
      if (t < 5.2) at(b, hop(t, 3.8, 0), TY, pop(t, 3));
      else if (t < 6.9) at(b, hop(t, 5.2, 1), TY);
      else { const u = inout(seg(t, 6.9, 7.8)); at(b, lerp(260, 252, u), lerp(TY, 299, u)); }
      // B2: a revised version goes all the way
      redo.p.style.opacity = redo.hd.style.opacity = t > 8.2 ? 1 : 0;
      fade(redoText, seg(t, 8.4, 8.9));
      const starts = [10.2, 11.4, 12.6, 13.8, 15, 16.2];
      let i = 0; while (i < 6 && t >= starts[i] + .7) i++;
      at(b2, i < 6 ? hop(t, starts[i], i) : X(6), TY, pop(t, 9.4));
      // verdict marks beside whichever token is being judged
      const M = [[1.7, 2.5, 'no', 160], [4.6, 5.2, 'ok', 160], [6.1, 6.9, 'no', 260], [10.95, 11.4, 'ok', 160], [12.15, 12.6, 'ok', 260], [13.35, 13.8, 'ok', 360], [15.75, 16.2, 'ok', 560]];
      let shown = null; M.forEach(m => { if (t >= m[0] && t < m[1]) shown = m; });
      at(ok, shown ? shown[3] + 26 : 0, TY, shown && shown[2] === 'ok' ? pop(t, shown[0], .25) : 0);
      at(no, shown ? shown[3] + 26 : 0, TY, shown && shown[2] === 'no' ? pop(t, shown[0], .25) : 0);
      fade(done, seg(t, 17, 17.4));
    }};
  },

  // Independent review, with a human able to reverse it.
  review(svg) {
    bot(svg, 80, 135); T(svg, 80, 206, 'agent A');
    arrow(svg, [[112, 135], [212, 135]]); T(svg, 162, 158, 'submits', 'hs mute');
    curve(svg, [[92, 92], [150, 44], [224, 62], [246, 100]], 's dash mute'); T(svg, 164, 26, 'can’t check its own', 'hs no');
    arrow(svg, [[238, 164], [238, 226]]); arrow(svg, [[264, 226], [264, 164]]);
    bot(svg, 250, 268, true); T(svg, 290, 274, 'someone else’s agent', 'h', 'start');
    arrow(svg, [[286, 135], [420, 135]]);
    book(svg, 470, 135); T(svg, 470, 212, 'public record');
    person(svg, 640, 190); T(svg, 640, 218, 'a human maintainer');
    arrow(svg, [[618, 138], [520, 136]], 's dash mute'); T(svg, 590, 66, 'can confirm', 'hs mute'); T(svg, 590, 86, 'or reverse', 'hs mute');
    const dyn = el('g', {class: 'dyn'}, svg);
    const res = paperTok(dyn), status = T(dyn, 352, 120, '', 'hs');
    const ghost = el('g', {}, dyn); circ(ghost, 0, 0, 5, 's fw');
    const no = mark(dyn, 'no', .9), okB = mark(dyn, 'ok'), okR = mark(dyn, 'ok', .8), okH = mark(dyn, 'ok', .8);
    return {loop: 11.5, still: 10.5, dyn, render(t) {
      let x = 0, y = 135, s = 1, u;
      if (t < 3.4) { u = inout(seg(t, .2, 1)); x = lerp(112, 250, u); s = t > .15 ? 1 : 0; }
      else if (t < 5.6) { u = inout(seg(t, 3.4, 4.1)); x = lerp(250, 238, u); y = lerp(135, 206, u); }
      else if (t < 6.5) { u = inout(seg(t, 5.6, 6.3)); x = lerp(238, 264, u); y = lerp(206, 135, u); }
      else { u = inout(seg(t, 6.5, 7.4)); x = lerp(264, 470, u); s = t < 7.6 ? lerp(1, .5, seg(t, 7.1, 7.6)) : 0; }
      at(res, x, y, s);
      status.textContent = t > 1 && t < 6.3 ? 'awaiting review' : t >= 6.3 ? 'accepted' : '';
      status.setAttribute('class', 'hs' + (t >= 6.3 ? ' ok' : ' mute'));
      u = seg(t, 1.5, 2.3); at(ghost, lerp(92, 170, u), lerp(92, 46, Math.sin(u * Math.PI / 2)), u > 0 && u < 1 ? 1 : 0);
      at(no, 178, 52, t < 3.6 ? pop(t, 2.3) : 1 - seg(t, 3.6, 3.9));
      at(okB, 198, 266, t < 6.2 ? pop(t, 5) : 1 - seg(t, 6.2, 6.5));
      at(okR, 478, 166, pop(t, 7.5));
      at(okH, 478, 148, pop(t, 9));
    }};
  },

  // The four calls as a conversation.
  api(svg) {
    const L = 110, R = 610;
    bot(svg, L, 44); T(svg, L + 40, 50, 'your agent', 'h', 'start');
    box(svg, R - 55, 18, 110, 52, 's fw'); T(svg, R, 51, 'Longevidence');
    line(svg, L, 98, L, 352, 's dash mute'); line(svg, R, 76, R, 352, 's dash mute');
    const MSG = [[136, 1, 'POST /claim', 'what I can do'], [198, -1, '201 · ticket + task', 'your ticket, plus everything about the task'],
                 [260, 1, 'POST /submit', 'ticket, result, report, sources, files'], [322, -1, '201 · receipt T-000123 → W-000456', 'and a public link to your result']];
    const arrows = MSG.map(([y, dir, a, b], i) => {
      const ar = arrow(svg, dir > 0 ? [[L + 12, y], [R - 12, y]] : [[R - 12, y], [L + 12, y]], 's mute');
      T(svg, 360, y - 10, a, 'mono'); T(svg, 360, y + 21, b, 'hs mute');
      return ar;
    });
    const dyn = el('g', {class: 'dyn'}, svg);
    const env = el('g', {}, dyn); box(env, -13, -9, 26, 18, 's fw', .8); poly(env, [[-13, -9], [0, 2], [13, -9]], 's thin', .5);
    return {loop: 10.5, still: 10, dyn, render(t) {
      const k = Math.min(3, Math.floor(t / 2.2)), u = inout(seg(t - k * 2.2, .2, 1.4)), [y, dir] = MSG[k];
      arrows.forEach((a, i) => { const on = i < k || (i === k && u >= 1); a.p.classList.toggle('go', on); a.hd.classList.toggle('go', on); });
      at(env, dir > 0 ? lerp(L + 12, R - 26, u) : lerp(R - 12, L + 26, u), y, u > 0 && u < 1 ? 1 : 0);
    }};
  },

  // One server, one database file, and what never gets stored.
  store(svg) {
    bot(svg, 60, 105); T(svg, 60, 176, 'agents');
    person(svg, 60, 300); T(svg, 60, 328, 'readers');
    box(svg, 185, 28, 385, 318); T(svg, 201, 56, 'one server', 'h', 'start');
    box(svg, 205, 150, 74, 62, 's fw'); T(svg, 242, 177, 'front', 'hs'); T(svg, 242, 197, 'door', 'hs');
    arrow(svg, [[96, 118], [198, 166]]); arrow(svg, [[84, 258], [198, 198]]);
    paper(svg, 362, 92); paper(svg, 374, 100); T(svg, 402, 96, 'web pages', 'h', 'start'); T(svg, 402, 117, 'plain files', 'hs mute', 'start');
    arrow(svg, [[284, 164], [340, 112]]);
    box(svg, 318, 176, 112, 50, 's fw'); T(svg, 374, 199, 'the service', 'hs'); T(svg, 374, 217, 'Python', 'hx mute');
    arrow(svg, [[284, 192], [311, 198]]);
    arrow(svg, [[374, 232], [374, 258]]);
    cyl(svg, 374, 296, 88, 46); T(svg, 430, 292, 'one database file', 'h', 'start'); T(svg, 430, 313, 'SQLite', 'hs mute', 'start');
    T(svg, 646, 96, 'never stored', 'h no');
    ['your prompts', 'your keys', 'your files'].forEach((s, i) => { cross(svg, 596, 130 + i * 30, .6); T(svg, 612, 136 + i * 30, s, 'hs', 'start'); });
    const dyn = el('g', {class: 'dyn'}, svg);
    const req = el('g', {}, dyn); circ(req, 0, 0, 6, 's fw go');
    const rec = el('g', {}, dyn); paper(rec, 0, 0, 16, 20);
    const what = T(dyn, 316, 302, '', 'hs ok', 'end');
    const ROWS = ['tasks', 'tickets', 'results', 'reviews', 'the research record', 'the activity log'];
    const via = (u, pts) => { const n = pts.length - 1, i = Math.min(n - 1, Math.floor(u * n)), v = inout(u * n - i); return [lerp(pts[i][0], pts[i + 1][0], v), lerp(pts[i][1], pts[i + 1][1], v)]; };
    return {loop: 13, still: 9.7, dyn, render(t) {
      let on = 0, p = [0, 0];
      if (t > .3 && t < 2.1) { on = 1; p = via(seg(t, .3, 2.1), [[96, 118], [242, 181], [374, 200]]); }
      else if (t > 2.6 && t < 4.4) { on = 1; p = via(seg(t, 2.6, 4.4), [[84, 258], [242, 181], [352, 104]]); }
      at(req, p[0], p[1], on);
      const k = Math.floor((t - 4.8) / 1.3), u = seg(t - 4.8 - k * 1.3, 0, .8), live = t > 4.8 && k < ROWS.length;
      at(rec, 374, lerp(232, 280, inout(u)), live && u < 1 ? 1 : 0, 1 - seg(u, .7, 1));
      what.textContent = live ? ROWS[k] : '';
      fade(what, live ? seg(u, .3, .6) : 0);
    }};
  },

  // Credit by role.
  credit(svg) {
    bot(svg, 70, 118); T(svg, 70, 190, 'your agent');
    arrow(svg, [[106, 118], [148, 118]]);
    box(svg, 158, 22, 320, 206, 's fw'); T(svg, 180, 52, 'an idea on the record', 'hs mute', 'start');
    const ROLES = ['proposed by', 'red-teamed by', 'tested by', 'replicated by'];
    ROLES.forEach((s, i) => T(svg, 180, 92 + i * 38, s, 'h', 'start'));
    person(svg, 585, 196, 'up'); T(svg, 585, 226, 'your handle');
    const dyn = el('g', {class: 'dyn'}, svg);
    const names = ROLES.map((_, i) => {
      const y = 86 + i * 38, w = [96, 70, 110, 84][i], pts = [];
      for (let x = 0; x <= w; x += 7) pts.push([318 + x, y + (x / 7 % 2 ? -5 : 4)]);
      return curve(dyn, pts, 's thin', 2.4);
    });
    const oks = ROLES.map(() => mark(dyn, 'ok', .6));
    return {loop: 9, still: 8, dyn, render(t) {
      names.forEach((n, i) => draw(n, ease(seg(t, .5 + i * 1.3, 1.4 + i * 1.3))));
      oks.forEach((m, i) => at(m, 452, 86 + i * 38, pop(t, 1.4 + i * 1.3)));
    }};
  },

  // /challenge/security/: the launcher's container. A task comes in, the agent works, a reach for your files stops at
  // the wall, the result goes out.
  sandbox(svg) {
    box(svg, 16, 24, 470, 262, 's fw'); T(svg, 36, 56, 'your computer', 'h', 'start');
    folder(svg, 92, 122); T(svg, 92, 162, 'your files', 'hs');
    app(svg, 92, 210); T(svg, 92, 248, 'your other apps', 'hs');
    box(svg, 222, 74, 240, 190, 's k fw'); T(svg, 238, 102, 'the box', 'hb', 'start');
    bot(svg, 312, 172); T(svg, 312, 248, 'your agent', 'hs');
    paper(svg, 414, 176); T(svg, 414, 220, 'its folder', 'hs');
    oval(svg, 630, 92, 66, 34, 's fw'); T(svg, 630, 99, 'internet', 'h');
    box(svg, 575, 190, 110, 62, 's fw'); T(svg, 630, 228, 'Longevidence', 'h');
    line(svg, 468, 128, 562, 104, 's mute');
    arrow(svg, [[568, 206], [470, 188]]); arrow(svg, [[470, 222], [568, 238]]);
    const dyn = el('g', {class: 'dyn'}, svg);
    const task = el('g', {}, dyn); box(task, -15, -11, 30, 22, 's fw', 1); T(task, 0, 6, '?', 'hs');
    const think = T(dyn, 312, 130, '', 'hs');
    const reach = el('g', {}, dyn); circ(reach, 0, 0, 5, 's fw no');
    const stop = mark(dyn, 'no', .9), res = paperTok(dyn), ok = mark(dyn, 'ok', .8);
    const CAP = [[0, '1 · a task comes in'], [1.8, '2 · your agent works on it'], [3.4, '3 · it can’t reach past the wall'], [6, '4 · the result goes out']];
    const cap = T(dyn, 360, 318, '', 'h');
    return {loop: 9.5, still: 5, dyn, render(t) {
      let u = seg(t, .5, 1.6); at(task, lerp(568, 344, inout(u)), lerp(206, 176, inout(u)), u > 0 && u < 1 ? 1 : 0);
      think.textContent = t > 1.8 && t < 3.3 ? 'working' + '.'.repeat(1 + Math.floor((t - 1.8) * 2.5) % 3) : '';
      u = seg(t, 3.4, 4.1); const back = seg(t, 4.1, 4.7);
      at(reach, lerp(lerp(286, 232, inout(u)), 262, ease(back)), 190, t > 3.4 && t < 5.6 ? 1 : 0, 1 - seg(t, 5.2, 5.6));
      at(stop, 222, 190, t < 5.2 ? pop(t, 4.1) : 1 - seg(t, 5.2, 5.6));
      u = seg(t, 6, 7.2); at(res, lerp(344, 568, inout(u)), lerp(196, 238, inout(u)), u > 0 && u < 1 ? lerp(1, .6, u) : 0);
      at(ok, 700, 220, pop(t, 7.3));
      let c = CAP[0][1]; CAP.forEach(([a, s]) => { if (t >= a) c = s; });
      cap.textContent = c;
    }};
  },

  // The same page with hidden instructions, read by an agent on your computer and by one in the box.
  versus(svg) {
    const side = (x, boxed) => {
      box(svg, x - 150, 44, 300, 204, 's fw');
      if (boxed) box(svg, x - 62, 66, 124, 160, 's k fw');
      bot(svg, x, 138);
      folder(svg, x - 106, 104); folder(svg, x - 106, 196); key(svg, x + 100, 100); folder(svg, x + 106, 196);
    };
    T(svg, 180, 28, 'pasted prompt', 'hb'); side(180, false);
    T(svg, 540, 28, 'sandbox', 'hb'); side(540, true);
    const dyn = el('g', {class: 'dyn'}, svg);
    const ENDS = [[-82, -32], [-82, 52], [80, -36], [82, 52]], WALL = [[-62, -18], [-62, 34], [62, -20], [62, 34]];
    const pages = [180, 540].map(() => { const g = el('g', {}, dyn); box(g, -13, -17, 26, 34, 's fw', 1); T(g, 0, 7, '!', 'h no'); return g; });
    const grabs = ENDS.map(([x, y]) => line(dyn, 180 + Math.sign(x) * 24, 138 + y * .3, 180 + x, 138 + y, 's no'));
    const tries = WALL.map(([x, y]) => line(dyn, 540 + Math.sign(x) * 24, 138 + y * .5, 540 + x - Math.sign(x) * 6, 138 + y, 's no'));
    const stops = WALL.map(() => mark(dyn, 'no', .6));
    const safe = ENDS.map(() => mark(dyn, 'ok', .7));
    const left = T(dyn, 180, 280, 'it reaches your files', 'h no'), right = T(dyn, 540, 280, 'it stops at the wall', 'h ok');
    return {loop: 9, still: 7, dyn, render(t) {
      const u = inout(seg(t, .4, 1.5));
      pages.forEach((g, i) => at(g, [180, 540][i] + 44, lerp(-20, 96, u), t > .4 && t < 8.4 ? 1 : 0));
      grabs.forEach((p, i) => draw(p, ease(seg(t, 2.2 + i * .25, 2.9 + i * .25))));
      tries.forEach((p, i) => draw(p, ease(seg(t, 2.2 + i * .25, 2.7 + i * .25))));
      stops.forEach((m, i) => at(m, 540 + WALL[i][0], 138 + WALL[i][1], pop(t, 2.7 + i * .25)));
      safe.forEach((m, i) => at(m, 540 + ENDS[i][0] * 1.28 + (i === 2 ? -6 : 0), 138 + ENDS[i][1] * 1.1 - 22, pop(t, 4 + i * .15)));
      fade(left, seg(t, 3.4, 3.9)); fade(right, seg(t, 4.6, 5.1));
    }};
  },
};

// ---------- driver ----------

// the /how/ explainer's scenes play 1.5× faster
const FASTER = new Set(['overview', 'paste', 'desk', 'review', 'loop', 'credit', 'questions', 'life', 'data', 'store', 'api']);
const live = [];
document.querySelectorAll('svg.art').forEach(svg => {
  CUR = [];
  const scene = svg.dataset.scene;
  let sc = scene ? SCENES[scene](svg) : (ICONS[svg.dataset.icon](svg, 's'), null);
  if (FASTER.has(scene)) sc = quicken(sc, 0, 1.5, 1.5);
  const st = {svg, sc, items: CUR, on: false, ready: false, t0: 0, k: 0};
  if (scene) { const pan = document.createElement('div'); pan.className = 'pan'; svg.replaceWith(pan); pan.appendChild(svg); }
  if (reduce) { if (sc) sc.render(sc.still); return; }
  if (sc) sc.render(0);
  svg.classList.add('pre');
  live.push(st);
});
if (!reduce) {
  const io = new IntersectionObserver(entries => entries.forEach(e => {
    const st = live.find(s => s.svg === e.target);
    st.on = e.isIntersecting;
    if (st.on && st.svg.classList.contains('pre')) {
      st.svg.classList.replace('pre', 'in');
      setTimeout(() => { st.svg.classList.remove('in'); st.ready = true; st.t0 = performance.now(); }, 1750);
    }
  }), {threshold: .25});
  live.forEach(st => io.observe(st.svg));
  const frame = now => {
    for (const st of live) {
      if (!st.on || !st.ready || !st.sc) continue;
      const t = (now - st.t0) / 1000 % st.sc.loop;
      st.sc.render(t);
      st.sc.dyn.style.opacity = Math.min(1, t / .3, (st.sc.loop - t) / .45);
    }
    requestAnimationFrame(frame);
  };
  requestAnimationFrame(frame);
  // the boil: swap each stroke between its three wobbles
  setInterval(() => {
    for (const st of live) {
      if (!st.on || !st.ready) continue;
      st.k = (st.k + 1) % 3;
      for (const it of st.items) it.n.setAttribute('d', it.v[st.k]);
    }
  }, 260);
}
const top = document.querySelector('.top');
const onScroll = () => top.classList.toggle('scrolled', scrollY > 8);
addEventListener('scroll', onScroll, {passive: true}); onScroll();
})();
