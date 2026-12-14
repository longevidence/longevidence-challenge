'use strict';

const $ = (id) => document.getElementById(id);
const names = Object.fromEntries(robots.map(([name]) => [name.toLowerCase(), name]));
const agents = ['miso', 'pip', 'moss'];
const robotId = (agent) => robots.findIndex(([name]) => name === names[agent]);
const actions = {
  ...Object.fromEntries(Object.entries(modelStations).map(([id, s]) => [id, s.title])),
  idle: 'Standing by',
  goal: 'Setting the goal',
  search: 'Searching the web',
  assign: 'Delegating',
  think: 'Thinking',
  test: 'Running tests',
  write: 'Writing results',
  finding: 'Posting a finding',
  done: 'Finished',
};
// A dramatization of Challenge W-16 and W-34. Only the results are historical.
const demo = [
  [
    'miso',
    'goal',
    'Can we reproduce the Aging Trial Calculator?',
    'It estimates how long a study needs to run.',
  ],
  [
    'miso',
    'assign',
    'Pip, track down the original data.',
    'We need the same starting numbers as the calculator.',
    'pip',
  ],
  ['pip', 'search', 'I’m looking up the 2022 CDC life tables.', 'They list the chance of dying at each age.'],
  [
    'miso',
    'assign',
    'Moss, run the calculator’s tests.',
    'Let’s catch any bugs before we rerun the simulations.',
    'moss',
  ],
  [
    'moss',
    'finding',
    'All nine files are accounted for.',
    'I’ll check whether the calculator runs with just those files.',
  ],
  [
    'moss',
    'test',
    'I’m running the test suite in a clean folder.',
    'That checks whether the nine files work on their own.',
  ],
  ['pip', 'finding', 'The calculator cites 13 sources.', 'One is the CDC’s 2022 life table.'],
  ['pip', 'search', 'I’m checking the original CDC tables against the calculator’s saved rates.'],
  [
    'miso',
    'think',
    'Pip is checking the sources while Moss runs the tests.',
    'Then we’ll see if we can get the same numbers from scratch.',
  ],
  ['moss', 'finding', 'All 20 tests passed.', 'The calculator works with just the nine files we downloaded.'],
  [
    'miso',
    'assign',
    'Moss, rerun all 10,000 simulations.',
    'We need to compare the new results with the published ones.',
    'moss',
  ],
  [
    'moss',
    'test',
    'I’m rerunning the simulations with the original settings.',
    'That way we can compare the files byte for byte.',
  ],
  [
    'pip',
    'finding',
    'The CDC rates match exactly.',
    'I rebuilt the input file from the original life tables.',
  ],
  [
    'miso',
    'write',
    'I’m writing up how we checked the data and the code.',
    'The next team can follow the same steps.',
  ],
  ['moss', 'finding', 'The 10,000-run audit matched.', 'The scenario table matched too.'],
  [
    'miso',
    'done',
    'We reproduced the calculator!',
    'The reviewer accepted it, so other teams can use it to plan studies.',
  ],
].map(([agent, action, text, why, to]) => ({ agent, action, text, why, to }));

// Small pixel icons drawn on a common 16×16 grid.
const icons = {
  rooms: 'M1 1h6v6H1zm8 0h6v6H9zM1 9h6v6H1zm8 0h6v6H9z',
  reopen: 'M1 2h2v3h2V3h8v2h2v8H6v-2h7V5H6v2h2v2H1z',
  computer: 'M1 1h14v10H9v2h4v2H3v-2h4v-2H1z',
  pin: 'M4 1h8v2h-1v4h2v3H9v4H8v2H7v-6H3V7h2V3H4z',
  cli: 'M1 3h2v2H1zm2 2h2v2H3zm2 2h2v2H5zM3 9h2v2H3zm-2 2h2v2H1zm6 0h8v2H7z',
  arrow: 'M4 2h10v10h-2V6h-2V4H4z M8 6h2v2H8zm-2 2h2v2H6zm-2 2h2v2H4zm-2 2h2v2H2zM10 4h2v2h-2z',
  next: 'M2 2h2v2h3v2h3v4H7v2H4v2H2zM11 2h3v12h-3z',
  prev: 'M14 2h-2v2H9v2H6v4h3v2h3v2h2zM5 2H2v12h3z',
  pause: 'M3 2h4v12H3zm6 0h4v12H9z',
  play: 'M3 1h2v2h3v2h3v2h3v2h-3v2H8v2H5v2H3z',
  expand: 'M1 1h6v2H3v4H1zm8 0h6v6h-2V3H9zM1 9h2v4h4v2H1zm12 0h2v6H9v-2h4z',
  log: 'M1 2h3v3H1zm5 0h9v3H6zM1 7h3v3H1zm5 0h9v3H6zM1 12h3v3H1zm5 0h9v3H6z',
  mute: 'M0 5h4V3h2V1h2v14H6v-2H4v-2H0zm10 0h2v2h-2zm4 0h2v2h-2zm-2 2h2v2h-2zm-2 2h2v2h-2zm4 0h2v2h-2z',
  sound: 'M0 5h4V3h2V1h2v14H6v-2H4v-2H0zm10 0h2v6h-2zm2-3h2v2h-2zm2 2h2v8h-2zm-2 8h2v2h-2z',
  heart: 'M1 3h2V1h4v2h2V1h4v2h2v6h-2v2h-2v2H9v2H7v-2H5v-2H3V9H1z',
  board: 'M2 2h3V1h2V0h2v1h2v1h3v14H2z',
  check: 'M0 2h2V0h12v2h2v12h-2v2H2v-2H0z',
  search: 'M1 3h2V1h7v2h2v7h-1v1h2v2h2v2h-3v-2h-2v-2H3v-1H1z',
  test: 'M5 1h6v2h-1v4h1v1h1v2h2v4h-1v1H3v-1H2v-4h2V8h1V7h1V3H5z',
  think: 'M4 1h8v1h2v7h-2v2h-1v2H5v-2H4V9H2V3h2zm2 13h4v2H6z',
  write: 'M1 11h2V9h2V7h2V5h2V3h2V1h3v1h1v3h-2v2h-2v2H9v2H7v2H5v2H1z',
  assign: 'M0 3h16v10H0z',
  close:
    'M2 2h2v2H2zm2 2h2v2H4zm2 2h4v4H6zm4 4h2v2h-2zm2 2h2v2h-2zM2 12h2v2H2zm2-2h2v2H4zm6-6h2v2h-2zm2-2h2v2h-2z',
  idle: 'M1 7h3v3H1zm6 0h3v3H7zm6 0h3v3h-3z',
};
const accents = {
  computer: '<path fill="#9de9ed" d="M3 3h10v6H3z"/>',
  pin: '<path fill="#ff8f7a" d="M6 3h4v5H6z"/>',
  heart:
    '<path fill="#ff7983" d="M2 4h2V2h2v1h1v2h2V3h1V2h2v2h2v4h-2v2h-2v2H9v1H7v-1H6v-2H4V8H2z"/><path fill="white" d="M4 4h2v2H4z"/>',
  board:
    '<path fill="#e99c60" d="M3 3h10v12H3z"/><path fill="#fffada" d="M4 4h8v10H4z"/><path d="M5 2h6v3H5zm0 5h6v1H5zm0 2h6v1H5zm0 2h4v1H5z"/><path fill="#aaa0c5" d="M6 2h4v2H6z"/>',
  check:
    '<path fill="#93e3b2" d="M1 2h1V1h12v1h1v12h-1v1H2v-1H1z"/><path d="M3 7h2v2H3zm2 2h2v2H5zm2-2h2v2H7zm2-2h2v2H9zm2-2h2v2h-2z"/>',
  search: '<path fill="#86dffc" d="M3 4h1V3h5v1h1v4H9v1H4V8H3z"/><path fill="white" d="M4 4h2v2H4z"/>',
  test: '<path fill="white" d="M7 3h2v6H7z"/><path fill="#70e6b9" d="M5 9h6v2h2v2H3v-2h2z"/>',
  think: '<path fill="#ffdb6c" d="M5 2h6v1h1v5h-2v2H6V8H4V3h1z"/><path fill="white" d="M5 4h2v2H5z"/>',
  write: '<path fill="#ffac59" d="M3 11h2V9h2V7h2V5h2v2H9v2H7v2H5v2H3z"/>',
  assign: '<path fill="#ffc586" d="M1 5h14v7H1z"/><path fill="none" stroke="currentColor" d="M1 4l7 5 7-5"/>',
};
function icon(key) {
  if (modelStations[key]) key = 'test';
  key = { goal: 'board', finding: 'check', done: 'check' }[key] || key;
  return (
    '<svg aria-hidden="true" viewBox="0 0 16 16" shape-rendering="crispEdges" fill="currentColor"><path d="' +
    icons[key] +
    '"/>' +
    (accents[key] || '') +
    '</svg>'
  );
}
for (const root of [document, $('menu').content]) {
  root.querySelectorAll('[data-icon]').forEach((i) => (i.innerHTML = icon(i.dataset.icon)));
}
const saved = $('recording');
const params = new URLSearchParams(location.search);
const remote = !saved && (window.pocketRemote || params.has('rooms'));
const compact = window.pocketDesktop || params.has('compact') || remote;
const followCLI = !saved && params.has('live') && !remote;
const rooms = saved
  ? { recording: { title: 'Recording', events: JSON.parse(saved.textContent), phase: 'replay' } }
  : followCLI
    ? { home: { title: 'Pocket Lab', events: [], phase: 'live' } }
    : { demo: { title: 'Demo', events: demo, phase: 'demo' } };
let activeRoom = Object.keys(rooms)[0],
  live = followCLI,
  overview = false,
  started = false;
// A closed tile is a viewer preference. Keep receiving its updates. Give
// the demo its own key so closing it can never suppress the first CLI run.
const closedKey = 'pocketlab.closed.' + (window.pocketRemote || location.pathname);
const closedRooms = new Set();
let showDemoAlongsideCLI = false;
try {
  showDemoAlongsideCLI = localStorage.getItem(closedKey + '.demo') === 'open';
  for (const id of JSON.parse(localStorage.getItem(closedKey) || '[]')) closedRooms.add(id);
} catch {}
function saveClosedRooms() {
  try {
    localStorage.setItem(closedKey, JSON.stringify([...closedRooms]));
    if (rooms.demo) localStorage.setItem(closedKey + '.demo', showDemoAlongsideCLI ? 'open' : 'closed');
  } catch {}
}
const solo = () => jobs[activeRoom];
const running = (room) => ['running', 'finishing', 'live'].includes(room.phase);
const timestamp = (e) =>
  e.at ? new Date(e.at).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false }) : '';

const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
let sketch = true;
try {
  sketch = localStorage.getItem('pocketlab.theme') !== 'pixel';
} catch {}
document.documentElement.classList.toggle('sketch', sketch);
function renderer(canvas, resident, scale = 3) {
  canvas.width = 320 * (sketch ? scale : 1);
  canvas.height = 192 * (sketch ? scale : 1);
  return (sketch ? makeSketchRoom : makeRoom)(canvas, resident);
}
let paint = renderer($('scene'));
const dialog = document.querySelector('dialog');
const tags = [...document.querySelectorAll('.pet')];
const waiting = {
  agent: 'miso',
  action: 'idle',
  text: 'Waiting for the first update. Use Connect agent to start a goal.',
};
let events = rooms[activeRoom].events;
// Open the sample while the whole team is working. Recorded sessions start at the goal.
let pos = events === demo ? 8 : 0,
  playing = !reduced || live;
let speed = 1,
  elapsed = 0,
  clock = 0,
  sound,
  audible = false;
let bots = [],
  current = waiting;
function portrait(canvas, kind, action = 'idle') {
  const scale = sketch ? 4 : 1;
  canvas.width = canvas.height = 44 * scale;
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  const drawActor = sketch ? drawSketchRobot : drawRobot;
  if (sketch) {
    ctx.translate(22, 41);
    ctx.scale(0.84, 0.84);
    drawActor(ctx, kind, 0, 0, 0, action);
  } else drawActor(ctx, kind, 22, 40, 0, action);
}
const members = agents.map((agent, kind) => {
  const button = document.createElement('button');
  button.className = 'member ' + agent;
  button.innerHTML =
    '<canvas width="44" height="44"></canvas><span><strong>' +
    names[agent] +
    '</strong><span class="role">' +
    (kind ? 'Subagent' : 'Lead') +
    '</span><small></small></span><i></i>';
  portrait(button.firstChild, kind);
  $('roster').append(button);
  tags[kind].onclick = () => showLog(solo() ? current.agent : agent);
  button.onclick = () => showLog(agent);
  return button;
});
function chirp(notes = [523, 659]) {
  if (!audible) return;
  notes.forEach((hz, i) => {
    const tone = sound.createOscillator(),
      amp = sound.createGain(),
      start = sound.currentTime + i * 0.09;
    tone.type = 'square';
    tone.frequency.value = hz;
    amp.gain.setValueAtTime(0.035, start);
    amp.gain.exponentialRampToValueAtTime(0.0001, start + 0.14);
    tone.connect(amp).connect(sound.destination);
    tone.start(start);
    tone.stop(start + 0.15);
  });
}
function togglePlay(on) {
  playing = on;
  const title = on ? 'Pause' : live ? 'Follow live' : pos === events.length - 1 ? 'Replay' : 'Play';
  $('play').title = title;
  $('play').setAttribute('aria-label', title);
  $('play').innerHTML = icon(on ? 'pause' : 'play');
  const status = on ? 'replay' : pos === events.length - 1 ? 'complete' : 'paused';
  const phase = solo() ? rooms[activeRoom].phase : 'Live';
  $('mode').classList.toggle('live', live && on && (!solo() || running(rooms[activeRoom])));
  $('mode').textContent = live ? (on ? phase : 'Paused') : (saved ? 'Lab ' : 'Demo ') + status;
  $('speed').hidden = live;
}
function describe(event) {
  const { model, action } = activity(event);
  if (model || modelStations[action])
    return [model, actions[action], solo() && timestamp(event)].filter(Boolean).join(' · ');
  if (solo()) return timestamp(event) || 'Goal';
  return event.to ? 'To ' + names[event.to] : actions[event.action];
}
function render(index, animate = true) {
  pos = Math.max(0, Math.min(index, events.length - 1));
  elapsed = 0;
  current = events[pos] || waiting;
  const history = events.slice(0, pos + 1);
  const goal = history.find((e) => e.action === 'goal');
  $('goal').textContent = goal?.text || 'Waiting for a goal…';
  const findings = history.filter((e) => e.action === 'finding');
  $('count').textContent = findings.length;
  const list = $('findings');
  list.replaceChildren();
  for (const item of findings) {
    const li = document.createElement('li');
    li.innerHTML = '<i>' + icon('check') + '</i>';
    const span = document.createElement('span');
    span.textContent = item.finding || item.text;
    li.append(span);
    list.append(li);
  }
  if (!findings.length) list.innerHTML = '<li class="empty">The team will pin discoveries here.</li>';
  list.scrollTop = list.scrollHeight;
  listUpdates();
  $('portrait').className = $('doing').className = current.agent;
  portrait($('portrait'), robotId(current.agent), current.action === 'done' ? 'done' : 'idle');
  $('who').textContent = solo()
    ? pos === events.length - 1
      ? 'Latest update'
      : 'Earlier update'
    : names[current.agent];
  $('doing').textContent = describe(current);
  const message = [current.text, current.why].filter(Boolean).join(' ');
  $('message').textContent = solo()
    ? message
        .split(/(?<=[.!?])\s+/)
        .slice(0, 2)
        .join(' ')
    : message;
  $('message').title = message;
  const cast = castFor(
    history,
    solo() ? [current.agent] : agents,
    solo() && playing && !running(rooms[activeRoom]),
  );
  tags.forEach((tag, i) => (tag.hidden = members[i].hidden = i >= cast.length));
  bots = cast.map(({ agent, kind, x, y, action, model }, i) => {
    const prev = animate && !reduced && bots[i];
    const row = members[i];
    row.querySelector('small').textContent = model || actions[action];
    row.querySelector('i').innerHTML = icon(action);
    tags[i].textContent = names[agent];
    const station = modelStations[action];
    if (station || model) {
      const badge = document.createElement('small');
      badge.textContent = model || station.title;
      tags[i].append(badge);
    }
    tags[i].className = 'pet ' + agent;
    tags[i].title = [model, actions[action]].filter(Boolean).join(' · ');
    tags[i].setAttribute('aria-label', 'Inspect ' + names[agent] + ' · ' + tags[i].title);
    return { kind, x: prev ? prev.x : x, y: prev ? prev.y : y, tx: x, ty: y, pose: action };
  });
  const slider = $('progress');
  slider.max = Math.max(1, events.length - 1);
  slider.value = pos;
  slider.disabled = events.length < 2;
  slider.style.setProperty('--pct', (pos / slider.max) * 100 + '%');
  $('step').textContent = (events.length ? pos + 1 : 0) + ' / ' + events.length;
  $('prev').disabled = !pos;
  $('next').disabled = pos >= events.length - 1;
  togglePlay(playing && (live || pos < events.length - 1 || animate));
  draw(0);
}
// Every update in the room, newest first. The goal has its own note.
// Rebuild only when the feed changes so seeking keeps the scroll position.
let listed;
function listUpdates() {
  const box = $('updates');
  if (listed?.events !== events || listed.length !== events.length) {
    listed = { events, length: events.length };
    box.replaceChildren();
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.action === 'goal') continue;
      const { model, action } = activity(e);
      const button = document.createElement('button');
      button.className = 'update ' + e.agent;
      button.dataset.index = i;
      const kind = document.createElement('i');
      kind.title = actions[action];
      kind.innerHTML = icon(action);
      const words = document.createElement('span');
      const meta = document.createElement('small');
      meta.textContent = [
        !solo() && names[e.agent] + (e.to ? ' → ' + names[e.to] : ''),
        model || actions[action],
        timestamp(e),
      ]
        .filter(Boolean)
        .join(' · ');
      words.append(meta, document.createTextNode(e.text));
      if (e.why) {
        const why = document.createElement('em');
        why.textContent = e.why;
        words.append(why);
      }
      button.append(kind, words);
      button.onclick = () => seek(i);
      box.append(button);
    }
    if (!box.children.length) box.innerHTML = '<p class="empty">Updates will appear here.</p>';
  }
  $('updateCount').textContent = box.querySelectorAll('.update').length;
  let shown;
  for (const row of box.children) {
    const i = Number(row.dataset.index);
    row.classList.toggle('current', i === pos);
    row.classList.toggle('later', i > pos);
    if (i === pos) shown = row;
  }
  // Follow the timeline inside the list without scrolling the page.
  if (shown && listed.pos !== pos) {
    const top = shown.offsetTop;
    if (top < box.scrollTop || top + shown.offsetHeight > box.scrollTop + box.clientHeight)
      box.scrollTop = top - 8;
  }
  listed.pos = pos;
}
// Allocate the closest side of the room first. On ties, the first robot
// there keeps its place. Each column fits one 55px work area and name tag.
function workSpots(team) {
  const columns = [48, 104, 160, 216, 272];
  const stations = {
    cell: [128, [4, 3, 2]],
    fold: [138, [2, 3, 1]],
    sequence: [122, [0, 1, 2]],
    search: [116, [0, 1, 2]],
    test: [116, [4, 3, 2]],
    write: [158, [2, 1, 3]],
    think: [126, [2, 1, 3]],
    goal: [99, [2, 1, 3]],
    finding: [96, [2, 3, 1]],
    assign: [132, [2, 1, 3]],
    done: [136, [2, 1, 3]],
    idle: [136, [1, 3, 2]],
  };
  const spots = new Map(),
    taken = new Set();
  for (let rank = 0; rank < 3; rank++) {
    for (const [agent, state] of team) {
      const [y, choices] = stations[state];
      const x = columns[choices[rank]];
      if (!spots.has(agent) && !taken.has(x)) {
        // Step away from a busy bench before opening another kit.
        const depth = state === 'search' || state === 'test' ? rank * 12 : 0;
        spots.set(agent, [x, y + depth]);
        taken.add(x);
      }
    }
  }
  return spots;
}

// Reconstruct the team on seek as well as on incoming events. Re-inserting
// a robot only on a state change preserves arrival order at shared desks.
function castFor(history, occupants, inactive = false) {
  const team = new Map(occupants.map((a) => [a, 'idle']));
  const models = new Map();
  function set(a, state, model) {
    models.set(a, model);
    if (!team.has(a) || team.get(a) === state) return;
    team.delete(a);
    team.set(a, state);
  }
  if (!inactive) {
    for (const e of history) {
      const { action, model } = activity(e);
      set(e.agent, action, model);
      if (e.to) set(e.to, 'think');
    }
    if (team.get('miso') === 'done') {
      models.clear();
      for (const a of occupants) if (team.get(a) !== 'idle') team.set(a, 'done');
    }
  }
  const spots = workSpots(team);
  return occupants.map((agent) => {
    const [x, y] = spots.get(agent);
    return { agent, kind: robotId(agent), action: team.get(agent), model: models.get(agent), x, y };
  });
}
function draw(dt) {
  for (const [i, p] of bots.entries()) {
    const dx = p.tx - p.x,
      dy = p.ty - p.y,
      d = Math.hypot(dx, dy);
    const step = Math.min(d, dt * 82);
    if (d) {
      p.x = Math.round(p.x + (dx / d) * step);
      p.y = Math.round(p.y + (dy / d) * step);
    }
    const walking = p.x !== p.tx || p.y !== p.ty;
    p.action = walking ? 'walk' : p.pose;
    p.flip = walking && dx < 0;
    const tag = tags[i];
    if (tag.lastElementChild) tag.lastElementChild.hidden = walking;
    tag.style.left = p.x / 3.2 + '%';
    tag.style.top = (p.y + 5) / 1.92 + '%';
  }
  let mail;
  const recipient = current.to || (current.action === 'finding' && current.agent !== 'miso' ? 'miso' : null);
  if (!solo() && recipient && playing && !reduced && elapsed < 2) {
    const from = bots[agents.indexOf(current.agent)],
      to = bots[agents.indexOf(recipient)],
      f = elapsed / 2;
    mail = {
      x: Math.round(from.x + (to.x - from.x) * f),
      y: Math.round(from.y + (to.y - from.y) * f - 17 - 44 * Math.sin(f * Math.PI)),
    };
  }
  paint(clock, bots, mail);
}
function seek(index) {
  playing = false;
  render(index, false);
  chirp([392]);
}
$('prev').onclick = () => seek(pos - 1);
$('next').onclick = () => seek(pos + 1);
$('progress').oninput = (e) => seek(Number(e.target.value));
$('play').onclick = () => {
  if (playing) return togglePlay(false);
  if (live) {
    playing = true;
    render(events.length - 1, false);
  } else if (pos === events.length - 1) render(0, false);
  togglePlay(live || events.length > 1);
};

$('speed').onclick = () => {
  speed = { 1: 2, 2: 4, 4: 0.5, 0.5: 1 }[speed];
  $('speed').textContent = speed + '×';
};
$('sound').onclick = () => {
  sound ||= new AudioContext();
  sound.resume();
  audible = !audible;
  $('sound').innerHTML = icon(audible ? 'sound' : 'mute');
  $('sound').title = audible ? 'Mute sound' : 'Turn sound on';
  $('sound').setAttribute('aria-label', $('sound').title);
  chirp();
};
$('expand').onclick = async () => {
  if (document.fullscreenElement) return document.exitFullscreen();
  try {
    await $('player').requestFullscreen();
  } catch {
    $('player').classList.toggle('large');
  }
};
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') $('player').classList.remove('large');
});
function openDialog(title) {
  $('detail').replaceChildren();
  $('modalTitle').textContent = title;
  $('back').hidden = title === 'Pocket Lab';
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  $('modalTitle').focus({ preventScroll: true });
}
// The preview is independent of the feed, clock, and paused timeline.
let previewTime = 0;
function previewModels() {
  const drawActor = sketch ? drawSketchRobot : drawRobot;
  document.querySelectorAll('.modelPreview canvas').forEach((canvas, kind) => {
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, 64, 60);
    drawActor(ctx, kind, 32, 55, previewTime, canvas.dataset.station);
  });
}
function refreshPicker() {
  for (const button of document.querySelectorAll('[data-theme]')) {
    button.setAttribute('aria-pressed', String((button.dataset.theme === 'sketch') === sketch));
  }
  for (const canvas of document.querySelectorAll('.modelPreview canvas')) {
    const scale = sketch ? 4 : 1;
    canvas.width = 64 * scale;
    canvas.height = 60 * scale;
    canvas.getContext('2d').scale(scale, scale);
  }
  previewModels();
}
function chooseTheme(next) {
  if (sketch === next) return;
  sketch = next;
  document.documentElement.classList.toggle('sketch', sketch);
  try {
    localStorage.setItem('pocketlab.theme', sketch ? 'sketch' : 'pixel');
  } catch {}
  paint = renderer($('scene'), solo()?.[2]);
  for (const [id, tile] of tiles) tile.paintTile = renderer(tile.frame, jobs[id]?.[2], 2);
  members.forEach((row, i) => portrait(row.firstChild, i));
  portrait($('portrait'), robotId(current.agent), current.action === 'done' ? 'done' : 'idle');
  if (overview) drawTiles(overviewTick / 10);
  else draw(0);
  refreshPicker();
}
function showMenu() {
  openDialog('Pocket Lab');
  $('detail').append($('menu').content.cloneNode(true));
  for (const button of document.querySelectorAll('[data-theme]')) {
    button.onclick = () => chooseTheme(button.dataset.theme === 'sketch');
  }
  refreshPicker();
  $('previewButton').onclick = showPreviews;
  $('boardButton').hidden = $('logButton').hidden = overview;
  $('boardButton').onclick = showBoard;
  $('logButton').onclick = () => showLog();
  $('roomList').hidden = overview || !compact;
  $('roomList').onclick = () => {
    dialog.close();
    showRooms();
  };
  const count = roomOrder.filter((id) => closedRooms.has(id) && rooms[id]).length;
  $('reopenRooms').querySelector('small').textContent = count;
  $('reopenRooms').disabled = !count;
  $('reopenRooms').onclick = showClosedRooms;
  $('connect').onclick = showAgentSetup;
  $('computer').hidden = $('pin').hidden = !window.pocketDesktop;
  if (window.pocketDesktop) {
    $('computer').querySelector('small').textContent = window.pocketRemote || 'This Mac';
    $('computer').onclick = showComputer;
    $('pin').onclick = () => window.webkit.messageHandlers.lab.postMessage({ action: 'pin' });
    updatePin(window.pocketPinned);
  }
}
function updatePin(pinned) {
  window.pocketPinned = pinned;
  if (!$('pin')) return;
  $('pin').setAttribute('aria-pressed', String(pinned));
  $('pin').querySelector('small').textContent = pinned ? 'On' : 'Off';
}
function showComputer() {
  openDialog('Computer');
  $('detail').append($('computerSetup').content.cloneNode(true));
  $('host').value = window.pocketRemote;
  const connect = (host) => window.webkit.messageHandlers.lab.postMessage({ action: 'computer', host });
  $('computerForm').onsubmit = (e) => {
    e.preventDefault();
    if ($('host').value.trim()) connect($('host').value.trim());
  };
  $('local').onclick = () => connect('');
  $('host').focus();
}
$('modalTitle').tabIndex = -1;
$('back').onclick = $('menuButton').onclick = showMenu;
function showPreviews() {
  openDialog('Model previews');
  $('detail').innerHTML = '<div class="modelPreview"></div>';
  for (const [id, station] of Object.entries(modelStations)) {
    const card = document.createElement('div');
    card.innerHTML =
      '<canvas aria-hidden="true" data-station="' +
      id +
      '"></canvas><strong>' +
      station.name +
      '</strong><span>' +
      station.title +
      '</span>';
    document.querySelector('.modelPreview').append(card);
  }
  refreshPicker();
}
function showLog(agent) {
  openDialog(
    solo()
      ? solo()[0] + ' log'
      : agent
        ? names[agent] + ' · ' + (agent === 'miso' ? 'Lead agent' : 'Subagent')
        : 'Activity log',
  );
  for (let i = pos; i >= 0 && events.length; i--) {
    const e = events[i];
    if (agent && agent !== e.agent && agent !== e.to) continue;
    const button = document.createElement('button');
    button.className = 'event ' + e.agent + (i === pos ? ' current' : '');
    const label = document.createElement('strong');
    label.textContent = i + 1 + '. ' + names[e.agent] + ' · ' + describe(e);
    button.append(label, document.createTextNode(e.text));
    if (e.why) {
      const why = document.createElement('small');
      why.textContent = e.why;
      button.append(why);
    }
    button.onclick = () => {
      dialog.close();
      seek(i);
    };
    $('detail').append(button);
  }
  if (!$('detail').children.length) $('detail').textContent = 'No activity yet.';
}
$('history').onclick = () => showLog();
function showAgentSetup() {
  openDialog('Connect your agent');
  $('detail').append($('setup').content.cloneNode(true));
  if (compact) $('detail').append(document.querySelector('header a.join').cloneNode(true));
  if (location.protocol === 'file:') $('demoLink').remove();
  if (remote) {
    $('detail').querySelector('p').textContent =
      'This viewer follows ' +
      (window.pocketRemote || location.host) +
      '. Run the CLI commands on that computer.';
    $('detail').querySelector('pre').remove();
  } else if (window.pocketDesktop) {
    $('detail').querySelector('p').textContent =
      'The app watches your local CLI log. Run commands from the pocketlab folder.';
    $('detail').querySelector('pre').remove();
  }
  $('copy').onclick = async () => {
    try {
      await navigator.clipboard.writeText($('prompt').textContent);
      $('copy').textContent = 'Copied!';
    } catch {
      const selection = getSelection();
      selection.selectAllChildren($('prompt'));
      $('copy').textContent = 'Selected — copy the text';
    }
  };
}
$('close').onclick = () => dialog.close();
dialog.onclick = (e) => {
  if (e.target === dialog) dialog.close();
};

function tick() {
  if (document.hidden) return;
  if (dialog.open) {
    if (!reduced && document.querySelector('.modelPreview')) {
      previewTime += 0.1;
      previewModels();
    }
    return;
  }
  if (!$('connection').hidden) return;
  if (overview) {
    if (!reduced && ++overviewTick % 2 === 0) drawTiles(overviewTick / 10);
    return;
  }
  if (!playing) return;
  const dt = 0.1 * speed;
  elapsed += dt;
  if (!reduced) clock += dt;
  if (!live && elapsed >= 7) {
    if (pos === events.length - 1) return togglePlay(false);
    render(pos + 1);
    chirp(current.action === 'done' ? [523, 659, 784, 1046] : [523, 659]);
  } else if (!reduced) draw(dt);
}
let tag;
async function sync() {
  try {
    if (document.hidden) return;
    const response = await fetch('/events', { headers: tag ? { 'If-None-Match': tag } : {} });
    if (response.status !== 304) {
      if (!response.ok) throw Error();
      const data = await response.json();
      updateHome(data);
      tag = response.headers.get('ETag');
    }
    $('mode').textContent = playing ? 'Live' : 'Paused';
  } catch {
    $('mode').textContent = 'Reconnecting';
  } finally {
    setTimeout(sync, 1200);
  }
}
// Both the browser and the Mac host supply the same read-only snapshot.
// Diff by room so a neighbour's activity never moves a paused timeline.
let lastFeed;
window.receiveFeed = (snapshot) => {
  const { rooms: incoming, events: cli } = snapshot;
  if (!incoming || !Array.isArray(cli)) throw new Error('Invalid Pocket Lab feed');
  const changes = {};
  for (const id of Object.keys(jobs)) {
    const current = incoming[id],
      previous = lastFeed?.rooms[id];
    if (current && typeof current.log === 'string' && typeof current.phase === 'string') {
      if (current.log !== previous?.log || current.phase !== previous?.phase) changes[id] = current;
    } else if (previous) {
      changes[id] = { phase: 'offline', log: previous.log };
    }
  }
  if (JSON.stringify(cli) !== JSON.stringify(lastFeed?.events)) {
    if (cli.length || !Object.keys(incoming).length || lastFeed?.events.length) updateHome(cli);
  }
  if (Object.keys(changes).length) window.loadRooms(changes);
  lastFeed = snapshot;
};
window.connectionStatus = (status) => {
  $('connection').textContent = status;
  $('connection').hidden = !status;
  document.documentElement.classList.toggle('disconnected', !!status);
};
async function syncRooms() {
  try {
    if (document.hidden) return;
    const response = await fetch('/feed', {
      headers: tag ? { 'If-None-Match': tag } : {},
      signal: AbortSignal.timeout(6000),
    });
    if (response.status !== 304) {
      if (!response.ok) throw new Error();
      window.receiveFeed(await response.json());
      tag = response.headers.get('ETag');
    }
    window.connectionStatus('');
  } catch {
    window.connectionStatus('Reconnecting to ' + location.host + '…');
  } finally {
    setTimeout(syncRooms, 2500);
  }
}

const tiles = new Map();
let overviewTick = 0;
function drawTiles(t) {
  for (const { paintTile, frame, button, cast } of tiles.values()) {
    paintTile(t, cast, null);
    const canvas = button.firstChild;
    const context = canvas.getContext('2d');
    const scale = frame.width / 320;
    const team = cast.length > 1;
    // Match the crop to the tile so the robot keeps its proportions.
    const aspect = canvas.clientWidth / canvas.clientHeight || 176 / 82;
    let w = team ? 320 : 176,
      h = Math.round(w / aspect);
    if (team) h = Math.max(130, Math.min(192, h));
    else if (h < 64) w = Math.min(320, Math.round((h = 64) * aspect));
    h = Math.min(192, h);
    // Keep side stations visible in portrait mosaics.
    const left = team ? 0 : Math.max(0, Math.min(cast[0].x - w / 2, 320 - w));
    const top = team ? Math.min(40, 192 - h) : Math.max(0, Math.min(cast[0].y - 21 - h / 2, 192 - h));
    if (canvas.width !== w * scale || canvas.height !== h * scale) {
      canvas.width = w * scale;
      canvas.height = h * scale;
    }
    context.drawImage(
      frame,
      left * scale,
      top * scale,
      w * scale,
      h * scale,
      0,
      0,
      canvas.width,
      canvas.height,
    );
  }
}
const roomOrder = [...Object.keys(jobs), 'home', 'demo', 'recording'];
function closeRoom(id) {
  closedRooms.add(id);
  if (id === 'demo') showDemoAlongsideCLI = false;
  saveClosedRooms();
  $('player').classList.remove('large');
  if (document.fullscreenElement) document.exitFullscreen();
  showRooms();
}
function showClosedRooms() {
  openDialog('Reopen rooms');
  for (const id of roomOrder) {
    if (!closedRooms.has(id) || !rooms[id]) continue;
    const button = document.createElement('button');
    button.className = 'restoreRoom';
    button.textContent = rooms[id].title;
    button.setAttribute('aria-label', 'Reopen ' + rooms[id].title);
    button.onclick = () => {
      closedRooms.delete(id);
      if (id === 'demo') showDemoAlongsideCLI = true;
      saveClosedRooms();
      dialog.close();
      if (compact) showRooms();
      else selectRoom(id);
    };
    $('detail').append(button);
  }
  if (!$('detail').childElementCount) $('detail').textContent = 'No closed rooms.';
}
$('closeRoom').onclick = () => closeRoom(activeRoom);
$('restoreRooms').onclick = showClosedRooms;

function showRooms() {
  overview = true;
  document.documentElement.classList.add('overview');
  const available = roomOrder.filter((id) => rooms[id]);
  const open = available.filter((id) => !closedRooms.has(id));
  $('mosaic').hidden = !open.length;
  $('noRooms').hidden = !!open.length;
  $('roomTitle').textContent = 'Research rooms';
  $('mosaic').classList.toggle('fewRooms', open.length < 5);
  for (const [id, tile] of tiles) {
    if (!open.includes(id)) {
      tile.card.remove();
      tiles.delete(id);
    }
  }
  for (const [index, id] of open.entries()) {
    const room = rooms[id];
    if (!tiles.has(id)) {
      const button = document.createElement('button');
      button.className = 'tile';
      button.innerHTML = '<canvas width="176" height="82"></canvas><b></b><small><i></i><em></em></small><span></span>';
      button.onclick = () => selectRoom(id);
      const card = document.createElement('div');
      card.className = 'roomCard';
      const close = document.createElement('button');
      close.className = 'closeRoom';
      close.textContent = '×';
      close.title = 'Close ' + room.title;
      close.setAttribute('aria-label', close.title);
      close.onclick = () => closeRoom(id);
      card.append(button, close);
      $('mosaic').insertBefore(card, $('mosaic').children[index] || null);
      const frame = document.createElement('canvas');
      tiles.set(id, { card, button, frame, paintTile: renderer(frame, jobs[id]?.[2], 2) });
    }
    const tile = tiles.get(id);
    const { button } = tile;
    const team = !jobs[id];
    const sample = room.phase === 'demo';
    const history = sample ? demo.slice(0, 9) : room.events;
    tile.cast = castFor(history, team ? agents : [room.events[0].agent], !team && !running(room));
    button.classList.toggle('active', running(room));
    button.classList.toggle('teamTile', team);
    const x = tile.cast[0].x;
    button.firstChild.style.objectPosition = team ? 'center' : x < 80 ? 'left' : x > 240 ? 'right' : 'center';
    button.querySelector('b').textContent = room.title;
    const latest = room.phase === 'demo' ? demo[8] : room.events.at(-1);
    const cue = latest && activity(latest);
    const label = running(room)
      ? cue?.model ||
        modelStations[cue?.action]?.title ||
        {
          test: 'Testing',
          search: 'Research',
          think: 'Analysis',
          write: 'Writing',
          finding: 'Finding',
          goal: 'Planning',
          assign: 'Delegating',
          done: 'Finished',
        }[latest?.action]
      : null;
    const brief = [sample ? 'Sample replay' : label || room.phase, timestamp(latest || {})]
      .filter(Boolean)
      .join(' · ');
    button.querySelector('small em').textContent = brief;
    button.querySelector('small i').innerHTML = latest ? icon(cue.action) : '';
    button.querySelector('small i').hidden = !latest;
    button.title = room.phase + ' · ' + (latest?.text || room.title);
    button.querySelector('span').textContent = latest?.text || room.title;
  }
  drawTiles(0);
}
function selectRoom(id) {
  overview = false;
  document.documentElement.classList.remove('overview');
  $('mosaic').hidden = true;
  $('noRooms').hidden = true;
  activeRoom = id;
  paint = renderer($('scene'), solo()?.[2]);
  const room = rooms[id];
  $('roomTitle').textContent = room.title;

  events = room.events;
  live = room.phase !== 'demo' && room.phase !== 'replay';
  playing = live || !reduced;
  speed = 1;
  $('speed').textContent = '1×';
  render(live ? events.length - 1 : saved ? 0 : 8, false);
}
function updateHome(data) {
  const reset = rooms.home?.events[0]?.at !== data[0]?.at;
  const firstRun = !rooms.home;
  rooms.home = { title: 'Pocket Lab', events: data, phase: 'live' };
  // Replace the sample on first connection. It remains recoverable from Reopen.
  if (firstRun && rooms.demo && !showDemoAlongsideCLI) closedRooms.add('demo');
  if (overview) return showRooms();
  if (firstRun && activeRoom === 'demo') {
    if (closedRooms.has('home')) return showRooms();
    return selectRoom('home');
  }
  if (activeRoom !== 'home') return;
  events = data;
  render(playing || reset ? events.length - 1 : pos, !reset && playing);
  if (playing && events.length) chirp();
}
window.loadSession = (text) =>
  updateHome(
    text
      .trim()
      .split('\n')
      .map((line) => JSON.parse(line)),
  );
window.loadRooms = (changes) => {
  for (const [id, { phase, log }] of Object.entries(changes)) {
    if (!jobs[id]) continue;
    rooms[id] = { title: jobs[id][0], phase, events: roomEvents(id, log) };
  }
  $('allRooms').hidden = false;
  if (!started || overview) showRooms();
  else if (changes[activeRoom]) {
    events = rooms[activeRoom].events;
    render(playing ? events.length - 1 : pos, playing);
    if (playing) chirp();
  }
  started = true;
};
if (compact) {
  document.documentElement.classList.add('compact');
  $('switcher').hidden = false;
  $('roomTitle').textContent = rooms[activeRoom].title;
  $('allRooms').onclick = showRooms;
  $('allRooms').hidden = !window.pocketDesktop && !remote;
  $('switcher').append($('menuButton'), $('closeRoom'));
  document.querySelector('aside').append(document.querySelector('.updates'));
} else {
  document.querySelector('header').after($('noRooms'));
}
function showBoard() {
  openDialog('Research board');
  const board = document.querySelector('aside .board').cloneNode(true);
  board.querySelector('h2').remove();
  board.querySelectorAll('[id]').forEach((el) => el.removeAttribute('id'));
  $('detail').append(board);
  if (!solo()) {
    for (const row of members) {
      const copy = row.cloneNode(true);
      copy.querySelector('canvas').getContext('2d').drawImage(row.firstChild, 0, 0);
      copy.onclick = () => showLog(agents[members.indexOf(row)]);
      $('detail').append(copy);
    }
  }
}

render(pos, false);
if (closedRooms.has(activeRoom)) showRooms();
if (saved) $('credit').textContent = 'Recorded session · ' + events.length + ' events';
if (remote) {
  window.connectionStatus('Connecting to ' + (window.pocketRemote || location.host) + '…');
  if (!window.pocketDesktop) syncRooms();
} else if (followCLI) {
  $('mode').classList.add('live');
  $('credit').textContent = 'Local session · Updates from your CLI agent';
  sync();
}
setInterval(tick, 100);
