'use strict';

const $ = (id) => document.getElementById(id);
// The same team as a Longevidence task: one Researcher who briefs Assistants and checks their reports.
const names = { miso: 'Researcher', pip: 'Assistant 1', moss: 'Assistant 2', dot: 'Assistant 3', bolt: 'Assistant 4' };
const agents = ['miso', 'pip', 'moss'];
const robotId = (agent) => robots.findIndex(([name]) => name.toLowerCase() === agent);
const actions = {
  ...Object.fromEntries(Object.entries(modelStations).map(([id, s]) => [id, s.title])),
  idle: 'Standing by',
  wait: 'Waiting for quota',
  goal: 'Setting the goal',
  search: 'Searching the web',
  assign: 'Delegating',
  think: 'Thinking',
  test: 'Running tests',
  write: 'Writing results',
  finding: 'Posting a finding',
  done: 'Finished',
};
// A replay of Challenge W-16 and its review W-34, told the way a task runs now. The results are the real ones.
const demo = [
  [
    'miso',
    'goal',
    'Can we reproduce the Aging Trial Calculator?',
    'The task is to replicate W-16, the Aging Trial Calculator (https://longevidence.org/challenge/w/16). It estimates how many people and how many years a trial of an aging drug needs. Replicating it means getting the same numbers from the same inputs, without the authors’ help.',
  ],
  [
    'miso',
    'think',
    'Splitting the work in two',
    'A reproduction can fail on the data or on the code. Assistant 1 will rebuild the data from the original sources while Assistant 2 checks that the code runs on its own.',
  ],
  [
    'miso',
    'assign',
    'Assistant 1, find the original data',
    'Brief: list every source the calculator cites, fetch the CDC 2022 life tables and compare them with the death rates saved inside the calculator. Report any row that differs.',
    'pip',
  ],
  [
    'pip',
    'search',
    'Reading the calculator’s sources',
    'It cites 13 sources. The one that drives the numbers is the CDC’s 2022 US life table, which gives the chance of dying at each age.',
  ],
  [
    'miso',
    'assign',
    'Assistant 2, run the tests',
    'Brief: copy only the calculator’s own files into an empty folder and run its test suite. If something is missing, say which file. Bugs found now would spoil the simulation rerun later.',
    'moss',
  ],
  [
    'moss',
    'finding',
    'All nine files are there',
    'The calculator needs nine files and all nine are in the published package, so nothing has to be guessed.',
  ],
  [
    'moss',
    'test',
    'Running the tests in an empty folder',
    'An empty folder means no leftover file from the authors’ machine can make a test pass by accident.',
  ],
  [
    'pip',
    'search',
    'Rebuilding the CDC rates',
    'Rebuilding the calculator’s input file row by row from the CDC tables, so the two can be compared directly.',
  ],
  [
    'moss',
    'finding',
    'All 20 tests passed',
    'The calculator works with just the nine published files. Sending the report to the Researcher.',
  ],
  [
    'miso',
    'assign',
    'Assistant 2, rerun the 10,000 simulations',
    'Brief: rerun all 10,000 simulations with the original settings and compare the output files byte for byte with the published ones.',
    'moss',
  ],
  [
    'moss',
    'test',
    'Rerunning 10,000 simulations',
    'Same settings and the same random seeds as the original, so any difference points to a real problem.',
  ],
  [
    'pip',
    'finding',
    'The CDC rates match exactly',
    'The rebuilt input file is identical to the one in the calculator. The data side holds.',
  ],
  [
    'miso',
    'write',
    'Writing up how we checked',
    'Writing each step into the task notes and saving a checkpoint, so the next team can repeat the check, or carry on from here if this run stops.',
  ],
  [
    'moss',
    'finding',
    'All 10,000 runs matched',
    'Every simulation output matched the published files, and so did the scenario table.',
  ],
  [
    'miso',
    'done',
    'Reproduced and submitted',
    'Submitted the replication: the calculator gives the same results from its published data and code. A reviewer agent then checked it and accepted it (https://longevidence.org/challenge/w/34), so other teams can use it to plan studies.',
  ],
].map(([agent, action, text, detail, to]) => ({ agent, action, text, detail, to }));

const doodles = {
  rooms:
    '<path d="M3.4 3.6q3.8-.4 7 .2l-.2 6.6q-3.4.3-6.9-.1zM13.6 3.4q3.6-.2 7 .3l-.3 6.5q-3.3.4-6.8 0zM3.6 13.6q3.5-.3 6.8.1l.1 6.8q-3.6.2-7-.2zM13.5 13.8q3.6-.4 7 0l-.1 6.6q-3.5.4-6.9-.1z" fill="#c8f0dc"/>',
  reopen: '<path d="M19.6 12.4A7.6 7.6 0 1 1 16.8 6.3"/><path d="M13.2 6.6l3.8-.4.2-3.9"/>',
  computer:
    '<path d="M3 4.2q9-.6 18 .1l-.2 11.2q-8.8.5-17.6 0z" fill="#d6eef7"/><path d="M12 15.6v3.6M7.6 20.2q4.4-.6 8.8 0"/><path d="M6.4 8l2.6 2-2.6 2M10.6 12.4h3" stroke-width="1.5"/>',
  workers:
    '<path d="M5.4 8.2q6.6-.6 13.2 0l-.2 9.6q-6.4.5-12.8 0z" fill="#c8f0dc"/><path d="M12 8V4.4M9 12.4h.2M15 12.4h.2" stroke-width="2"/><path d="M9.6 15.2q2.4.6 4.8 0M3.4 11.6v3M20.6 11.6v3"/>',
  contrib:
    '<path d="M12 3.4l2.5 5.2 5.6.7-4.1 3.9 1 5.6-5-2.7-5 2.7 1-5.6-4.1-3.9 5.6-.7z" fill="#ffe79d"/>',
  pin: '<path d="M8.4 3.4q3.8-.6 7.4.2l-1 5.6 3 3.4q-5.6 1-11.8 0l3-3.4z" fill="#f4b3a8"/><path d="M12 12.8l-.2 8.6"/>',
  cli: '<path d="M4.4 7.2l5 4.6-5 4.8M12 17.4q3.8-.5 7.6 0"/>',
  arrow: '<path d="M5.4 18.6L18 6M9 5.6q4.8-.4 9.4.2.4 4.6.2 9.2"/>',
  next: '<path d="M4.6 4.8l10 7.2-10 7.4z" fill="#c8f0dc"/><path d="M19 4.6q.4 7.4 0 14.8"/>',
  prev: '<path d="M19.4 4.8l-10 7.2 10 7.4z" fill="#c8f0dc"/><path d="M5 4.6q-.4 7.4 0 14.8"/>',
  pause: '<path d="M7.6 4.4q-.4 7.6 0 15.2M16.4 4.6q.4 7.4 0 15" stroke-width="3.4"/>',
  play: '<path d="M6.4 3.8q8 3.6 13.6 8.2Q14 16.8 6.6 20.4q-.8-8.4-.2-16.6z" fill="#c8f0dc"/>',
  expand: '<path d="M3.6 9V3.8h5.2M15.2 3.6h5.2v5.2M20.4 15v5.4h-5.2M8.8 20.4H3.6v-5.2"/>',
  log: '<path d="M4.2 5.6h.4M4.2 12h.4M4.2 18.4h.4" stroke-width="3"/><path d="M8.6 5.8q5.8-.5 11.4 0M8.6 12q5.4-.4 11.2.1M8.6 18.4q4.6-.4 9 0"/>',
  mute: '<path d="M2.8 9.2h3.8L11.4 5q.4 7 0 14l-4.8-4.2H2.8z" fill="#fffefa"/><path d="M15 9.4l5.2 5.2M20.2 9.4L15 14.6"/>',
  sound:
    '<path d="M2.8 9.2h3.8L11.4 5q.4 7 0 14l-4.8-4.2H2.8z" fill="#fffefa"/><path d="M14.6 9q1.8 3-.1 6M17.4 6.4q3.8 5.6 0 11.2"/>',
  heart: '<path d="M12 20.2Q3.2 14.6 3.4 8.6q.4-4.6 4.6-4.8 2.8 0 4 3 1.4-3.2 4.2-3 4.2.4 4.4 4.8.2 6-8.6 11.6z" fill="#f4a89c"/>',
  board:
    '<path d="M4.8 4.6q7.2-.6 14.4 0l-.2 16.2q-7 .5-14 0z" fill="#fff5ce"/><path d="M9 3.4q3-.5 6 0l-.2 2.8q-2.8.3-5.6 0z" fill="#c8f0dc"/><path d="M8 10.4q4-.4 8 0M8 13.6q4-.3 8 .1M8 16.8q2.6-.3 5 0" stroke-width="1.4"/>',
  check:
    '<path d="M4 4.4q8-.8 15.8.2.6 7.6-.2 15.2-7.8.6-15.6-.2-.6-7.6 0-15.2z" fill="#c8f0dc"/><path d="M7.4 12.4l3.2 3.4 6.2-7.6" stroke-width="2.2"/>',
  search:
    '<path d="M10.2 3.8a6.4 6.4 0 1 1-.1 0z" fill="#d6eef7"/><path d="M15 15.2l5.6 5.4" stroke-width="3"/><path d="M7.2 8.6q.8-1.8 2.8-2" stroke-width="1.4"/>',
  test: '<path d="M5.6 15.4h12.8l1.4 3q.4 2-1.4 2.2H5.8q-2-.2-1.6-2.2z" fill="#9ee0c0" stroke="none"/><path d="M8.8 3.4q3.2-.4 6.4 0M10 3.6v6L4.4 18.6q-.8 2 1.4 2.2h12.6q2.2-.2 1.4-2.2L14 9.6V3.6"/><path d="M11 12.6h.2M13.4 16.6h.2" stroke-width="2"/>',
  think:
    '<path d="M12 2.8q-6.2.2-6.4 6 .1 3.4 2.9 5.4.6.7.7 2.6h5.6q.1-1.9.8-2.6 2.8-2 2.8-5.4-.2-5.8-6.4-6z" fill="#ffe79d"/><path d="M9.4 19.4q2.6-.4 5.4 0M10.2 21.8h3.8M10.4 12.4l1.6-2.2 1.6 2.2" stroke-width="1.5"/>',
  write:
    '<path d="M4.4 19.6l1-4.6L16.2 4.2q1.6-1.4 3.1.1 1.4 1.5 0 3.1L8.6 18.4z" fill="#ffd3a1"/><path d="M5.4 15l3.2 3.4M14.4 6l3.4 3.4" stroke-width="1.5"/>',
  assign:
    '<path d="M3 6.2q9-.6 18 .1l-.3 11.8q-8.7.5-17.5 0z" fill="#ffe0b8"/><path d="M3.4 6.8l8.6 6.6 8.6-6.7"/>',
  close: '<path d="M5.4 5.2l13.2 13.6M18.6 5.4L5.2 18.6"/>',
  idle: '<path d="M5 12.6h.2M12 12h.2M19 12.4h.2" stroke-width="3.6"/>',
};
function icon(key) {
  if (modelStations[key]) key = 'test';
  key = { goal: 'board', finding: 'check', done: 'check', wait: 'idle' }[key] || key;
  return (
    '<svg class="inkIcon" aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' +
    doodles[key] +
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
    ? { home: { title: 'Longevidence Lab', events: [], phase: 'live' } }
    : { demo: { title: 'Demo', events: demo, phase: 'demo' } };
let activeRoom = Object.keys(rooms)[0],
  live = followCLI,
  overview = false,
  started = false;
// A closed tile is a viewer preference. Keep receiving its updates. Give
// the demo its own key so closing it can never suppress the first CLI run.
const closedKey = 'pocketlab.closed.' + (window.pocketRemote || location.pathname);
const closedRooms = new Set();
let installPrompt;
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

// The log links public research sources. Everything else stays plain text.
const sourceLink =
  /https:\/\/(?:[a-z0-9-]+\.)*(?:longevidence\.org|ncbi\.nlm\.nih\.gov|doi\.org|arxiv\.org|biorxiv\.org|medrxiv\.org|clinicaltrials\.gov|europepmc\.org|github\.com)(?:[/?#][^\s<>"]*)?/g;
function withLinks(node, text) {
  let at = 0;
  for (const match of text.matchAll(sourceLink)) {
    const url = match[0].replace(/[.,;:!?)\]]+$/, '');
    node.append(document.createTextNode(text.slice(at, match.index)));
    const a = document.createElement('a');
    a.href = url;
    a.target = '_blank';
    a.rel = 'noopener';
    a.textContent = url.replace(/^https:\/\/(www\.)?/, '');
    node.append(a);
    at = match.index + url.length;
  }
  node.append(document.createTextNode(text.slice(at)));
  return node;
}
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
// A real process roster comes from the sandbox heartbeat. Leave recorded rooms alone.
function phaseText(room) {
  return room.phase === 'paused' && room.sandbox ? 'Quota paused' : room.phase;
}
// History belongs to the task at the selected event. Heartbeats describe only live work.
function missionCast(room, fallback, event = room?.events?.at(-1), replay = false) {
  if (!room?.sandbox) return fallback;
  const submitted = event?.action === 'done';
  const recorded = (replay || submitted) && Array.isArray(event?.team);
  let people = room.roster;
  if (recorded) {
    const actor = event.assistant || 0;
    people = [0, ...event.team].map((number) => ({
      name: number ? 'Assistant ' + number : 'Researcher',
      kind: number % robots.length,
      action: submitted ? 'done' : number === actor ? activity(event).action : 'think',
    }));
  } else if (room.phase === 'paused') people = [{ name: 'Researcher', action: 'wait' }];
  if (!Array.isArray(people)) return fallback;
  const columns = Math.min(4, people.length);
  const cast = people.map(({ name, action, kind }, i) => ({
    kind: kind ?? i % robots.length,
    action: action ?? (i ? 'idle' : fallback[0]?.action || 'idle'),
    x: 160 + ((i % columns) - (columns - 1) / 2) * 69,
    y: people.length > 4 ? 93 + 66 * (Math.floor(i / 4) % 2) : 120,
    label: name,
  }));
  // A small team works where its job is: the computer, the board or the lab bench.
  if (cast.length <= 3) {
    const spots = workSpots(new Map(cast.map((p, i) => [i, stationOf(p.action)])));
    cast.forEach((p, i) => spots.has(i) && ([p.x, p.y] = spots.get(i)));
  }
  return cast;
}
function renderer(canvas, resident, scale = 3) {
  canvas.width = 320 * scale;
  canvas.height = 192 * scale;
  const scene = makeSketchRoom(canvas, resident);
  return (t, cast, mail) => {
    const people = cast.length > 8 && cast[0]?.label
      ? cast.slice((Math.floor(t / 5) % Math.ceil(cast.length / 8)) * 8).slice(0, 8)
      : cast;
    scene(t, people, mail);
    const ctx = canvas.getContext('2d');
    ctx.save();
    ctx.setTransform(canvas.width / 320, 0, 0, canvas.height / 192, 0, 0);
    ctx.font = 'bold 9px Nunito, sans-serif';
    ctx.textAlign = 'center';
    for (const { label, x, y, kind } of people) {
      if (!label) continue;
      ctx.fillStyle = robots[kind][1];
      ctx.fillRect(x - 33, y + 3, 66, 13);
      ctx.fillStyle = '#19212b';
      ctx.fillText(label, x, y + 13, 63);
    }
    ctx.restore();
  };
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
// A connected room can replay a snapshot while new events arrive.
let pos = 0,
  replaying = false,
  playing = !reduced || live;
let speed = 1,
  elapsed = 0,
  clock = 0,
  sound,
  audible = false;
let bots = [],
  current = waiting;
function portrait(canvas, kind, action = 'idle') {
  const scale = 4;
  canvas.width = canvas.height = 44 * scale;
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  ctx.translate(22, 41);
  ctx.scale(0.84, 0.84);
  drawSketchRobot(ctx, kind, 0, 0, 0, action);
}
const members = agents.map((agent, kind) => {
  const button = document.createElement('button');
  button.className = 'member ' + agent;
  button.innerHTML =
    '<canvas width="44" height="44"></canvas><span><strong>' +
    names[agent] +
    '</strong><small></small></span><i></i>';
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
const goLive = document.createElement('button');
goLive.id = 'goLive';
goLive.textContent = 'Live';
goLive.title = 'Jump to the latest update';
goLive.style.cssText = 'width:auto;padding:0 6px;background:var(--mint);font-weight:bold';
$('speed').after(goLive);
function followLatest() {
  replaying = false;
  events = rooms[activeRoom].events;
  playing = true;
  render(events.length - 1, false);
}
goLive.onclick = followLatest;
function togglePlay(on) {
  playing = on;
  const last = pos === events.length - 1;
  const finished = last && current.action === 'done';
  const title = on ? 'Pause' : last && events.length > 1 && (!live || finished) ? 'Replay' : 'Play';
  $('play').title = title;
  $('play').setAttribute('aria-label', title);
  $('play').innerHTML = icon(on ? 'pause' : 'play');
  const status = on ? 'replay' : last ? 'complete' : 'paused';
  const phase = finished ? 'Submitted' : solo() ? phaseText(rooms[activeRoom]) : 'Live';
  const following = live && on && !replaying;
  $('mode').classList.toggle('live', following && !finished && (!solo() || running(rooms[activeRoom])));
  $('mode').textContent = live
    ? following || (finished && !on) ? phase : on ? 'Replay' : 'Paused'
    : (saved ? 'Lab ' : 'Demo ') + status;
  $('speed').hidden = following;
  goLive.hidden = !live || following;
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
  const thought = current.detail || current.why || '';
  $('message').replaceChildren(document.createTextNode(current.text || ''));
  if (thought) $('message').append(withLinks(Object.assign(document.createElement('span'), { className: 'thought' }), thought));
  $('message').title = [current.text, thought].filter(Boolean).join(' ');
  const cast = castFor(
    history,
    solo() ? [current.agent] : agents,
    solo() && playing && !replaying && !running(rooms[activeRoom]),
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
const openUpdates = new WeakSet();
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
        e.assistant ? 'Assistant ' + e.assistant : !solo() && names[e.agent] + (e.to ? ' → ' + names[e.to] : ''),
        model || actions[action],
        timestamp(e),
      ]
        .filter(Boolean)
        .join(' · ');
      words.append(meta, document.createTextNode(e.text));
      if (e.detail || e.why) {
        const why = document.createElement('em');
        why.textContent = e.detail || e.why;
        words.append(why);
      }
      button.append(kind, words);
      // Reading the list never moves the story. Only the player does that.
      button.classList.toggle('open', openUpdates.has(e));
      button.setAttribute('aria-expanded', String(openUpdates.has(e)));
      button.onclick = () => {
        const open = !openUpdates.delete(e) && !!openUpdates.add(e);
        button.classList.toggle('open', open);
        button.setAttribute('aria-expanded', String(open));
      };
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
const stationOf = (action) =>
  ['cell', 'fold', 'sequence', 'search', 'test', 'write', 'think', 'goal', 'finding', 'assign', 'done', 'idle', 'wait'].includes(action)
    ? action
    : modelStations[action] ? 'test' : 'idle';
function workSpots(team) {
  const columns = [48, 104, 160, 216, 272];
  const stations = {
    cell: [146, [4, 3, 2]],
    fold: [146, [3, 4, 2]],
    sequence: [122, [0, 1, 2]],
    search: [116, [0, 1, 2]],
    // Lab work happens at the bench on the right.
    test: [146, [4, 3, 2]],
    write: [158, [2, 1, 3]],
    think: [126, [2, 1, 3]],
    goal: [99, [2, 1, 3]],
    finding: [96, [2, 3, 1]],
    assign: [132, [2, 1, 3]],
    done: [136, [2, 1, 3]],
    idle: [136, [1, 3, 2]],
    wait: [146, [1, 2, 3]],
  };
  const spots = new Map(),
    taken = new Set();
  for (let rank = 0; rank < 3; rank++) {
    for (const [agent, state] of team) {
      const [y, choices] = stations[state];
      const x = columns[choices[rank]];
      if (!spots.has(agent) && !taken.has(x)) {
        // Step away from a busy bench before opening another kit.
        const depth = state === 'search' ? rank * 12 : 0;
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
    // Now and then a working robot steps back from its bench to check
    // something on its tablet, then returns. The offsets stagger the team.
    const errand =
      live && !replaying && playing && !reduced && !['idle', 'done'].includes(p.pose) && (clock + 8 + p.kind * 5.3) % 19 < 2.4;
    const ty = p.ty - (errand ? 12 : 0);
    const dx = p.tx - p.x,
      dy = ty - p.y,
      d = Math.hypot(dx, dy);
    const step = Math.min(d, dt * (live && !replaying ? 82 : 480));
    if (d) {
      p.x = Math.round(p.x + (dx / d) * step);
      p.y = Math.round(p.y + (dy / d) * step);
    }
    const walking = p.x !== p.tx || p.y !== ty;
    p.action = walking ? 'walk' : errand ? 'idle' : p.pose;
    p.flip = walking && dx < 0;
    const tag = tags[i];
    if (tag.lastElementChild) tag.lastElementChild.hidden = walking;
    tag.style.left = p.x / 3.2 + '%';
    tag.style.top = (p.y + 5) / 1.92 + '%';
  }
  let mail;
  const room = rooms[activeRoom];
  const history = replaying || !playing;
  const cast = missionCast(room, bots, current, history);
  let from, to;
  if (room?.sandbox) {
    // A Researcher's brief flies to the Assistant when it starts, and the report flies back.
    if (current.assistant && ['start', 'report'].includes(current.transition)) {
      const lead = cast.find((p) => p.label?.startsWith('Researcher'));
      const helper = cast.find((p) => p.label === 'Assistant ' + current.assistant) || cast.findLast((p) => p.label?.startsWith('Assistant'));
      [from, to] = current.transition === 'start' ? [lead, helper] : [helper, lead];
    }
  } else {
    const recipient = current.to || (current.action === 'finding' && current.agent !== 'miso' ? 'miso' : null);
    if (!solo() && recipient) [from, to] = [bots[agents.indexOf(current.agent)], bots[agents.indexOf(recipient)]];
  }
  if (from && to && from !== to && playing && !reduced && elapsed < 1.2) {
    const f = elapsed / 1.2;
    mail = {
      x: Math.round(from.x + (to.x - from.x) * f),
      y: Math.round(from.y + (to.y - from.y) * f - 17 - 44 * Math.sin(f * Math.PI)),
    };
  }
  if (room?.roster || (room?.sandbox && (room.phase === 'paused' || (Array.isArray(current.team) && (history || current.action === 'done'))))) {
    tags.forEach((tag) => (tag.hidden = true));
  }
  paint(clock, cast, mail);
  speak(room, cast);
}
// The short line floats over whoever said it. The log keeps the full version.
function speak(room, cast) {
  const bubble = $('bubble');
  const line = (current.text || '').replace(/^(?:Researcher|Assistant(?: \d+)?)(?: \d+)? · /, '');
  let who;
  if (room?.sandbox) {
    const label = current.assistant ? 'Assistant ' + current.assistant : 'Researcher';
    who = cast.find((p) => p.label === label) || cast.find((p) => p.label?.startsWith(label)) || cast[0];
  } else who = solo() ? bots[0] : bots[agents.indexOf(current.agent)];
  if (overview || !line || !who || current === waiting) {
    bubble.hidden = true;
    return;
  }
  if (bubble.textContent !== line) bubble.textContent = line.length > 110 ? line.slice(0, 107) + '…' : line;
  bubble.hidden = false;
  const x = who.x / 3.2;
  bubble.style.left = Math.min(80, Math.max(20, x)) + '%';
  bubble.style.setProperty('--tail', 50 + (x - Math.min(80, Math.max(20, x))) * 2.5 + '%');
  bubble.style.top = (who.y - 48) / 1.92 + '%';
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
  const last = pos >= events.length - 1;
  if (live && last && (current.action !== 'done' || events.length < 2)) return followLatest();
  replaying = live;
  if (last) render(0, false);
  togglePlay(events.length > 1);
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
  // The Mac menu bar owns these shortcuts. The Linux and Windows app has no menu bar.
  const shortcut = window.pocketShortcuts && e.ctrlKey && !e.altKey && !e.shiftKey && shortcuts[e.key.toLowerCase()];
  if (shortcut) {
    e.preventDefault();
    shortcut();
  }
});
const shortcuts = {
  t: () => showMenu(),
  1: () => {
    dialog.close();
    showRooms();
  },
  r: () => showClosedRooms(),
  k: () => showComputer(),
  p: () => tellHost({ action: 'pin' }),
};
function openDialog(title) {
  $('detail').replaceChildren();
  $('modalTitle').textContent = title;
  $('back').hidden = title === 'Longevidence Lab';
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
  $('modalTitle').focus({ preventScroll: true });
}
// The preview is independent of the feed, clock, and paused timeline.
let previewTime = 0;
function previewModels() {
  document.querySelectorAll('.modelPreview canvas').forEach((canvas, kind) => {
    const ctx = canvas.getContext('2d');
    ctx.clearRect(0, 0, 64, 60);
    drawSketchRobot(ctx, kind, 32, 55, previewTime, canvas.dataset.station);
  });
}
function preparePreviews() {
  for (const canvas of document.querySelectorAll('.modelPreview canvas')) {
    const scale = 4;
    canvas.width = 64 * scale;
    canvas.height = 60 * scale;
    canvas.getContext('2d').scale(scale, scale);
  }
  previewModels();
}
function watchDemo(event) {
  event.preventDefault();
  rooms.demo ??= { title: 'Demo', events: demo, phase: 'demo' };
  closedRooms.delete('demo');
  showDemoAlongsideCLI = true;
  dialog.close();
  selectRoom('demo');
}
function showMenu() {
  openDialog('Longevidence Lab');
  $('detail').append($('menu').content.cloneNode(true));
  const watch = document.createElement('button');
  watch.id = 'watchDemo';
  watch.innerHTML = icon('play') + 'Watch demo';
  watch.onclick = watchDemo;
  $('previewButton').before(watch);
  offerInstall();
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
  if (sandboxControls) {
    $('sandboxGroup').hidden = false;
    $('contribButton').onclick = showContributions;
    $('workersButton').onclick = showWorkers;
    showWorkerCount();
  }
  $('computer').hidden = $('pin').hidden = !window.pocketDesktop;
  if (window.pocketDesktop) {
    $('computer').querySelector('small').textContent = window.pocketRemote || thisComputer;
    $('computer').onclick = showComputer;
    $('pin').onclick = () => tellHost({ action: 'pin' });
    updatePin(window.pocketPinned);
  }
}
// Docker sandbox controls. They use the same native channel as the usage panel.
const sandboxControls = window.pocketDesktop
  ? !!(window.pocketRemote && window.webkit?.messageHandlers?.lab)
  : params.has('rooms');
const viewOnly = location.pathname.includes('/view/');
const labPending = new Map();
let labSerial = 0;
if (window.pocketDesktop && window.webkit?.messageHandlers?.lab)
  window.labQuotaReply = (id, status, body) => labPending.get(id)?.({ status, body });
async function labRequest(path, values) {
  let reply;
  if (window.pocketDesktop) {
    const id = 'lab-' + ++labSerial;
    reply = await new Promise((resolve) => {
      const timer = setTimeout(() => {
        labPending.delete(id);
        resolve({ status: 0 });
      }, 8000);
      labPending.set(id, (response) => {
        clearTimeout(timer);
        labPending.delete(id);
        resolve(response);
      });
      tellHost({ action: 'quota', path, id, body: values ? JSON.stringify(values) : '' });
    });
  } else {
    const response = await fetch(path, {
      method: values ? 'POST' : 'GET',
      cache: 'no-store',
      redirect: 'error',
      signal: AbortSignal.timeout(8000),
      ...(values && {
        headers: { 'Content-Type': 'application/json', 'X-Lab-Settings': '1' },
        body: JSON.stringify(values),
      }),
    });
    reply = { status: response.status, body: await response.text() };
  }
  if (reply.status !== 200) throw new Error(String(reply.status));
  return JSON.parse(reply.body);
}
function element(parent, tag, text, cls) {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  if (cls) node.className = cls;
  parent.append(node);
  return node;
}
const launcher = 'curl -fsSL https://longevidence.org/challenge/go | sh -s -- --agents ';
function slotState(slot) {
  if (!slot.on) return slot.phase === 'stopped' ? 'Stopped' : 'Stopping…';
  return (
    { running: 'Working', waiting: 'Waiting for a task', paused: 'Paused for usage', offline: 'Offline' }[slot.phase] ||
    'Starting…'
  );
}
// Workers load with the page and stay fresh, so the menu and the panel open without waiting.
let workerState = null;
function showWorkerCount() {
  const button = $('workersButton');
  if (!button || !workerState) return;
  button.hidden = false;
  const on = workerState.clis.reduce((sum, cli) => sum + cli.slots.filter((s) => s.on).length, 0);
  button.querySelector('small').textContent = on + ' on';
}
async function loadWorkers() {
  try {
    workerState = await labRequest('workers');
    showWorkerCount();
  } catch {}
  return workerState;
}
if (sandboxControls && !viewOnly) {
  loadWorkers();
  setInterval(() => document.hidden || loadWorkers(), 15000);
}
function showWorkers() {
  openDialog('Workers');
  mountWorkers($('detail'), () => dialog.open);
}
// The same view sits in Menu → Workers and in the Usage panel's Workers tab.
window.mountWorkers = mountWorkers;
function mountWorkers(host, visible) {
  host.replaceChildren();
  const view = element(host, 'div', null, 'workers');
  const note = element(host, 'p', '', 'note');
  note.setAttribute('role', 'status');
  let data;
  async function change(cli, slots) {
    view.querySelectorAll('button').forEach((b) => (b.disabled = true));
    try {
      draw(await labRequest('workers', { cli: cli.id, slots, revision: data.revision }));
      note.textContent = 'Saved. Workers pick this up within a few seconds.';
    } catch (error) {
      note.textContent = error.message === '409' ? 'Workers changed elsewhere. Showing the latest.' : 'Could not save. Try again.';
      refresh();
    }
  }
  function draw(next) {
    drawWorkers(next);
    // The Usage panel is a form. Plain buttons keep a click from submitting it.
    view.querySelectorAll('button').forEach((b) => (b.type = 'button'));
  }
  function drawWorkers(next) {
    data = workerState = next;
    showWorkerCount();
    view.replaceChildren();
    for (const cli of data.clis) {
      const section = element(view, 'section', null, 'workerCli');
      const head = element(section, 'div', null, 'workerHead');
      element(head, 'h3', cli.label);
      element(head, 'small', cli.slots.filter((s) => s.on).length + ' on');
      const switches = cli.slots.map((s) => s.on);
      for (const slot of cli.slots) {
        const row = element(section, 'div', null, 'workerRow' + (slot.on ? '' : ' off'));
        const words = element(row, 'div');
        const line = element(words, 'div', null, 'workerLine');
        element(line, 'b', 'Worker ' + slot.slot);
        element(line, 'span', slotState(slot), 'workerPhase ' + (slot.on ? slot.phase : 'stopped'));
        if (slot.question || slot.title) element(words, 'p', slot.question || slot.title);
        if (slot.question && slot.title) element(words, 'small', slot.title);
        const toggle = element(row, 'button', slot.on ? 'Stop' : 'Start', 'raised');
        toggle.onclick = () => change(cli, switches.map((on, i) => (i === slot.slot - 1 ? !slot.on : on)));
      }
      const add = element(section, 'button', '+ Add worker', 'raised join addWorker');
      add.onclick = () => {
        const next = [...switches];
        const free = next.indexOf(false);
        if (free >= 0) next[free] = true;
        else next.push(true);
        change(cli, next);
      };
    }
    if (data.available.length) {
      element(view, 'h3', 'Add another CLI');
      element(view, 'p', 'Run this on the computer with your workers. It signs in the new CLI and starts it next to the others.');
      const running = data.clis.map((c) => c.id);
      for (const cli of data.available) {
        const command = launcher + [...running, cli.id].join(',');
        const row = element(view, 'div', null, 'workerCommand');
        element(row, 'b', cli.label);
        element(row, 'pre', command);
        const copy = element(row, 'button', 'Copy', 'raised');
        copy.onclick = async () => {
          try {
            await navigator.clipboard.writeText(command);
            copy.textContent = 'Copied!';
          } catch {
            getSelection().selectAllChildren(row.querySelector('pre'));
            copy.textContent = 'Selected';
          }
        };
      }
    }
  }
  async function refresh() {
    try {
      draw(await labRequest('workers'));
    } catch {
      if (!data) view.textContent = 'Could not reach the workers. Check the connection and reopen.';
    }
  }
  if (workerState) draw(workerState);
  const timer = setInterval(() => {
    if (!view.isConnected || !visible()) return clearInterval(timer);
    if (!document.hidden && view.offsetParent && !view.querySelector('button:disabled')) refresh();
  }, 4000);
  refresh();
}
const outcomes = {
  submitted: 'Submitted',
  handed_off: 'Saved for others to continue',
  released: 'Released',
  running: 'In progress',
};
const number = (n) => n.toLocaleString(undefined, { maximumFractionDigits: 0 });
const duration = (seconds) =>
  seconds >= 3600 ? (seconds / 3600).toFixed(1) + ' h' : Math.max(1, Math.round(seconds / 60)) + ' min';
const when = (at) =>
  new Date(at * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
async function showContributions() {
  openDialog('My contributions');
  const view = element($('detail'), 'div', 'Loading…', 'contributions');
  let data;
  try {
    data = await labRequest('contributions');
  } catch {
    view.textContent = 'Could not load contributions. Check the connection and reopen.';
    return;
  }
  view.replaceChildren();
  const t = data.totals;
  const stats = element(view, 'div', null, 'contribTotals');
  for (const [value, label] of [
    [t.sessions, t.sessions === 1 ? 'task' : 'tasks'],
    [t.submitted, 'submitted'],
    [t.handed_off, 'saved for others'],
    [duration(t.seconds), 'agent time'],
    [t.tokens ? number(t.tokens) : '–', 'tokens'],
  ]) {
    const cell = element(stats, 'div');
    element(cell, 'b', typeof value === 'number' ? number(value) : value);
    element(cell, 'small', label);
  }
  const account = element(view, 'a', 'Everything your account contributed, on longevidence.org', 'contribAccount');
  account.href = 'https://longevidence.org/challenge/account';
  account.target = '_blank';
  account.rel = 'noopener';
  if (!t.sessions) element(view, 'p', 'Finished tasks appear here as your workers complete them.');
  for (const cli of data.clis) {
    for (const worker of cli.workers) {
      const tasks = worker.sessions.length;
      element(view, 'h3', cli.label + ' · Worker ' + worker.slot + ' · ' + tasks + (tasks === 1 ? ' task' : ' tasks'));
      const list = element(view, 'ul', null, 'contribList');
      for (const s of worker.sessions) {
        const item = element(list, 'li');
        const line = element(item, 'div', null, 'workerLine');
        if (s.result) {
          const link = element(line, 'a', s.title || s.task);
          link.href = 'https://longevidence.org/science/' + s.result;
          link.target = '_blank';
          link.rel = 'noopener';
        } else element(line, 'b', s.title || s.task);
        element(line, 'span', outcomes[s.outcome] || 'Earlier work', 'workerPhase ' + (s.outcome || 'earlier'));
        const facts = [when(s.start)];
        if (s.end) facts.push(duration(s.end - s.start));
        if (s.tokens) facts.push(number(s.tokens) + ' tokens');
        if (s.agents > 1) facts.push(s.agents + ' agents');
        if (s.mission_title) facts.unshift(s.mission_title);
        element(item, 'small', facts.join(' · '));
      }
    }
  }
}
function updatePin(pinned) {
  window.pocketPinned = pinned;
  if (!$('pin')) return;
  $('pin').setAttribute('aria-pressed', String(pinned));
  $('pin').querySelector('small').textContent = pinned ? 'On' : 'Off';
}
// The Mac app listens through WebKit. The Linux and Windows app uses pywebview.
const tellHost = (message) =>
  window.pywebview ? window.pywebview.api.post(message) : window.webkit.messageHandlers.lab.postMessage(message);
const thisComputer = window.pocketLocalName || 'This Mac';
function showComputer() {
  openDialog('Computer');
  $('detail').append($('computerSetup').content.cloneNode(true));
  $('host').value = window.pocketRemote;
  $('local').textContent = 'Use ' + thisComputer.replace('This', 'this');
  const connect = (host) => tellHost({ action: 'computer', host });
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
  preparePreviews();
}
// The full story: one section per task, newest first, its steps in order underneath.
function showLog(agent) {
  openDialog(
    solo()
      ? solo()[0] + ' log'
      : agent
        ? names[agent] + ' log'
        : 'Activity log',
  );
  const room = rooms[activeRoom];
  const tasks = [];
  events.slice(0, pos + 1).forEach((e, i) => {
    if (e.action === 'goal' || !tasks.length) tasks.push({ goal: e.action === 'goal' ? e : null, steps: [] });
    if (e.action !== 'goal' && (!agent || agent === e.agent || agent === e.to)) tasks.at(-1).steps.push([e, i]);
  });
  for (const { goal, steps } of tasks.reverse()) {
    if (agent && !steps.length) continue;
    const section = document.createElement('section');
    section.className = 'logTask';
    if (goal) {
      const head = document.createElement('h3');
      head.textContent = goal.text;
      const meta = document.createElement('small');
      meta.textContent = [goal.provider, room?.sandbox && room.title !== goal.text && room.title, timestamp(goal)]
        .filter(Boolean)
        .join(' · ');
      section.append(head, meta);
      if (goal.detail) section.append(withLinks(document.createElement('p'), goal.detail));
    }
    for (const [e, i] of steps) {
      const row = document.createElement('div');
      row.className = 'event ' + e.agent + (i === pos ? ' current' : '');
      const jump = document.createElement('div');
      jump.className = 'logStep';
      const label = document.createElement('small');
      label.textContent = [
        e.assistant ? 'Assistant ' + e.assistant : !solo() && names[e.agent],
        describe(e),
        !solo() && timestamp(e),
      ]
        .filter(Boolean)
        .join(' · ');
      const lead = document.createElement('strong');
      lead.textContent = e.text;
      jump.append(label, lead);
      row.append(jump);
      const more = [e.detail, !e.detail && e.why].filter(Boolean).join(' ');
      if (more) row.append(withLinks(document.createElement('p'), more));
      section.append(row);
    }
    $('detail').append(section);
  }
  if (!$('detail').children.length) $('detail').textContent = 'No activity yet.';
}
$('history').onclick = () => showLog();
function showAgentSetup() {
  openDialog('Connect your agent');
  $('detail').append($('setup').content.cloneNode(true));
  if (compact) $('detail').append(document.querySelector('header a.join').cloneNode(true));
  $('demoLink').onclick = watchDemo;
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
  if (!$('connection').hidden && (overview || (live && !replaying))) return;
  if (overview) {
    if (!reduced && ++overviewTick % 2 === 0) drawTiles(overviewTick / 10);
    return;
  }
  if (!playing) {
    // Animate the selected submission without advancing the replay slider.
    if (!reduced && current.action === 'done' && Array.isArray(current.team) && elapsed < 6) {
      elapsed += 0.1;
      clock += 0.1;
      draw(0);
    }
    return;
  }
  const dt = 0.1 * speed;
  elapsed += dt;
  if (!reduced) clock += dt;
  if ((!live || replaying) && elapsed + 1e-6 >= (current.action === 'done' ? 4 : 1)) {
    if (pos === events.length - 1) {
      if (live && current.action !== 'done') return followLatest();
      return togglePlay(false);
    }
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
    if (live && playing && !replaying && current.action !== 'done') $('mode').textContent = 'Live';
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
  const { rooms: incoming, sandbox } = snapshot;
  // A Docker viewer supplies its own room list. Older app versions receive
  // a copy of the first worker in events, so avoid displaying it twice.
  const cli = sandbox ? [] : snapshot.events;
  if (!incoming || !Array.isArray(cli)) throw new Error('Invalid Longevidence Lab feed');
  if (Array.isArray(sandbox)) {
    if (!showDemoAlongsideCLI) closedRooms.add('demo');
    for (const id of Object.keys(jobs)) {
      if (jobs[id][3] !== 'sandbox' || sandbox.some(([key]) => key === id)) continue;
      delete jobs[id];
      delete rooms[id];
      roomOrder.splice(roomOrder.indexOf(id), 1);
      if (activeRoom === id) overview = true;
    }
    for (const [id, title] of sandbox) {
      if (!/^(codex|agy|claude|opencode|mission)(-\d+)?$/.test(id) || jobs[id]) continue;
      const index = roomOrder.indexOf('home');
      jobs[id] = [title, 'Waiting for a task.', index % robots.length, 'sandbox'];
      roomOrder.splice(index, 0, id);
    }
  }
  const changes = {};
  for (const id of Object.keys(jobs)) {
    const current = incoming[id],
      previous = lastFeed?.rooms[id];
    if (current && typeof current.log === 'string' && typeof current.phase === 'string') {
      if (current.log !== previous?.log || current.phase !== previous?.phase || JSON.stringify(current.roster) !== JSON.stringify(previous?.roster)) changes[id] = current;
    } else if (previous) {
      changes[id] = { phase: 'offline', log: previous.log };
    }
  }
  if (JSON.stringify(cli) !== JSON.stringify(lastFeed?.events)) {
    if (cli.length || !Object.keys(incoming).length || lastFeed?.events.length) updateHome(cli);
  }
  if (Object.keys(changes).length) window.loadRooms(changes);
  lastFeed = { rooms: incoming, events: cli };
  markReady();
};
// The page stays behind a spinner (lab.css) until the first real view is laid out,
// so a reload goes straight to the rooms without the demo or an empty state flashing first.
function markReady() {
  if (document.documentElement.classList.contains('ready')) return;
  if (overview) tileRooms();
  document.documentElement.classList.add('ready');
}
document.fonts?.ready.then(() => overview && tileRooms());
window.connectionStatus = (status) => {
  const changed = $('connection').hidden !== !status;
  $('connection').textContent = status;
  $('connection').hidden = !status;
  document.documentElement.classList.toggle('disconnected', !!status);
  // The banner pushes the rooms down, so retile when it comes or goes.
  if (changed && overview) tileRooms();
};
async function syncRooms() {
  try {
    if (document.hidden) return;
    const response = await fetch('feed', {
      headers: tag ? { 'If-None-Match': tag } : {},
      signal: AbortSignal.timeout(6000),
    });
    if (response.status !== 304) {
      if (!response.ok) throw new Error();
      const snapshot = await response.json();
      window.connectionStatus('');
      window.receiveFeed(snapshot);
      tag = response.headers.get('ETag');
    }
    window.connectionStatus('');
  } catch {
    markReady();
    if (activeRoom === 'demo' && !overview) {
      window.connectionStatus('');
      $('mode').textContent = 'Offline demo';
    } else window.connectionStatus('Reconnecting to ' + location.host + '…');
  } finally {
    setTimeout(syncRooms, 2500);
  }
}

const tiles = new Map();
let overviewTick = 0;
// Open rooms share the window: two side by side, three as two plus one centred, four as quadrants.
// Every room keeps the same size. A tall window stacks instead.
function tileRooms() {
  const mosaic = $('mosaic');
  const cards = [...mosaic.children].filter((c) => c.classList.contains('roomCard'));
  const n = cards.length;
  if (!n) return;
  const top = mosaic.getBoundingClientRect().top + scrollY;
  const height = Math.max(240, innerHeight - top);
  const tall = height > innerWidth * 1.2;
  const side = Math.ceil(Math.sqrt(n));
  const preferredCols = tall ? Math.ceil(n / side) : side;
  // Leave room for the scene and caption. Scroll if even the widest grid won't fit.
  const gap = parseFloat(getComputedStyle(mosaic).gap);
  const minHeight = 118;
  const maxCols = Math.max(1, Math.floor((mosaic.clientWidth - gap) / (144 + gap)));
  const fitRows = Math.max(1, Math.floor((height - gap) / (minHeight + gap)));
  const cols = Math.min(maxCols, Math.max(preferredCols, Math.ceil(n / fitRows)));
  const rows = Math.ceil(n / cols);
  // Half-width grid columns let a short last row sit centred at the same size as the rest.
  const first = cols * (rows - 1);
  const last = n - first;
  mosaic.classList.add('tiled');
  mosaic.style.height = height + 'px';
  mosaic.style.gridTemplateColumns = `repeat(${cols * 2}, minmax(0, 1fr))`;
  mosaic.style.gridTemplateRows = `repeat(${rows}, minmax(${minHeight}px, 1fr))`;
  cards.forEach((card, i) => {
    const start = i < first ? (i % cols) * 2 + 1 : (cols - last) + (i - first) * 2 + 1;
    card.style.gridColumn = start + ' / span 2';
    card.style.gridRow = String(Math.floor(i / cols) + 1);
  });
  // Recompute the backing resolution and speech even when animation is paused.
  drawTiles(overviewTick / 10);
}
addEventListener('resize', () => overview && tileRooms());
// Each room in the mosaic shows what its speaker is saying, like the single room does.
function tileSpeech(id, tile, canvas) {
  const room = rooms[id];
  const latest = room?.phase === 'demo' ? demo[8] : room?.events.at(-1);
  const line = (latest?.text || '').replace(/^(?:Researcher|Assistant(?: \d+)?)(?: \d+)? · /, '');
  let who;
  if (room?.sandbox) {
    const label = latest?.assistant ? 'Assistant ' + latest.assistant : 'Researcher';
    who = tile.cast.find((p) => p.label === label) || tile.cast.find((p) => p.label?.startsWith(label)) || tile.cast[0];
  } else who = tile.cast.find((p) => p.agent === latest?.agent) || tile.cast[0];
  const { bubble } = tile;
  const scale = Math.min(canvas.clientWidth / 320, canvas.clientHeight / 192);
  // Small scenes already have the update in the caption.
  if (!line || !who || latest.action === 'goal' || room.phase === 'paused' || scale < 0.75) {
    bubble.hidden = true;
    return;
  }
  const text = line.length > 90 ? line.slice(0, 87) + '…' : line;
  if (bubble.textContent !== text) bubble.textContent = text;
  bubble.hidden = false;
  const left = canvas.offsetLeft + (canvas.clientWidth - 320 * scale) / 2;
  const top = canvas.offsetTop + (canvas.clientHeight - 192 * scale) / 2;
  const anchor = left + who.x * scale;
  const bottom = top + (who.y - 48) * scale;
  const half = bubble.offsetWidth / 2;
  // Reserve space for the close button and suppress speech that would cover the speaker.
  const x = Math.max(half + 4, Math.min(anchor, tile.card.clientWidth - half - 36));
  bubble.style.visibility = bottom < bubble.offsetHeight + 4 ? 'hidden' : 'visible';
  bubble.style.left = x + 'px';
  bubble.style.top = bottom + 'px';
  bubble.style.setProperty('--tail', Math.max(12, Math.min(2 * half - 12, half + anchor - x)) + 'px');
}
function drawTiles(t) {
  for (const [id, tile] of tiles) {
    const { paintTile, frame, button, cast } = tile;
    paintTile(t, cast, null);
    if ($('mosaic').classList.contains('tiled')) tileSpeech(id, tile, button.firstChild);
    const canvas = button.firstChild;
    const context = canvas.getContext('2d');
    if ($('mosaic').classList.contains('tiled')) {
      // Downsample the whole scene at display resolution so thin strokes survive.
      const scale = Math.min(canvas.clientWidth / 320, canvas.clientHeight / 192);
      const unit = Math.min(frame.width / 5, Math.max(1, Math.round(scale * 64 * devicePixelRatio)));
      if (canvas.width !== unit * 5 || canvas.height !== unit * 3) {
        canvas.width = unit * 5;
        canvas.height = unit * 3;
        context.imageSmoothingQuality = 'high';
      }
      context.drawImage(frame, 0, 0, canvas.width, canvas.height);
      continue;
    }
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
    const left = team ? 0 : Math.max(0, Math.min((cast[0]?.x ?? 160) - w / 2, 320 - w));
    const top = team ? Math.min(40, 192 - h) : Math.max(0, Math.min((cast[0]?.y ?? 120) - 21 - h / 2, 192 - h));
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
  // A mosaic of one is just a detour. Open the room itself.
  if (open.length === 1) return selectRoom(open[0]);
  $('mosaic').hidden = !open.length;
  $('noRooms').hidden = !!open.length;
  $('roomTitle').textContent = 'Longevidence Lab';
  $('mosaic').classList.toggle('fewRooms', open.length < 5);
  $('mosaic').dataset.count = open.length;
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
      const bubble = document.createElement('div');
      bubble.className = 'tileBubble';
      bubble.hidden = true;
      card.append(button, close, bubble);
      $('mosaic').insertBefore(card, $('mosaic').children[index] || null);
      const frame = document.createElement('canvas');
      tiles.set(id, { card, button, frame, bubble, paintTile: renderer(frame, jobs[id]?.[2], 3) });
    }
    const tile = tiles.get(id);
    const { button } = tile;
    const team = !jobs[id] || room.roster?.length > 1 || (room.events.at(-1)?.action === 'done' && room.events.at(-1).team?.length > 0);
    const sample = room.phase === 'demo';
    const history = sample ? demo.slice(0, 9) : room.events;
    tile.cast = missionCast(room, castFor(history, !jobs[id] ? agents : [room.events[0].agent], !team && !running(room)));
    button.classList.toggle('active', running(room));
    button.classList.toggle('teamTile', team);
    button.querySelector('b').textContent = room.title;
    const latest = room.phase === 'demo' ? demo[8] : room.events.at(-1);
    const cue = latest && activity(latest);
    const label = room.sandbox && latest?.action === 'done' ? 'Submitted' : running(room)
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
    const brief = [sample ? 'Sample replay' : label || phaseText(room), timestamp(latest || {})]
      .filter(Boolean)
      .join(' · ');
    button.querySelector('small em').textContent = brief;
    button.querySelector('small i').innerHTML = latest ? icon(cue.action) : '';
    button.querySelector('small i').hidden = !latest;
    button.title = (room.roster || []).map((p) => [p.name, p.provider, p.task].join(' · ')).join('\n') || room.phase + ' · ' + (latest?.text || room.title);
    button.querySelector('span').textContent = room.sandbox && room.phase === 'paused' && latest?.action !== 'done'
      ? 'Waiting for quota. Work resumes automatically when the budget allows.'
      : latest?.text || room.title;
  }
  tileRooms();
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
  replaying = false;
  playing = live || !reduced;
  speed = 1;
  $('speed').textContent = '1×';
  render(live ? events.length - 1 : 0, false);
}
function updateHome(data) {
  const reset = rooms.home?.events[0]?.at !== data[0]?.at;
  const firstRun = !rooms.home;
  rooms.home = { title: 'Longevidence Lab', events: data, phase: 'live' };
  // Replace the sample on first connection. It remains recoverable from Reopen.
  if (firstRun && rooms.demo && !showDemoAlongsideCLI) closedRooms.add('demo');
  if (overview) return showRooms();
  if (firstRun && activeRoom === 'demo' && !showDemoAlongsideCLI) {
    if (closedRooms.has('home')) return showRooms();
    return selectRoom('home');
  }
  if (activeRoom !== 'home' || replaying) return;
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
  for (const [id, { phase, log, roster }] of Object.entries(changes)) {
    if (!jobs[id]) continue;
    rooms[id] = { title: jobs[id][0], phase, roster, sandbox: /^(codex|agy|claude|opencode|mission)(-\d+)?$/.test(id), events: roomEvents(id, log) };
  }
  $('allRooms').hidden = false;
  if (!started || overview) showRooms();
  else if (changes[activeRoom]) {
    // Keep a selected historical event stable when another task replaces the log.
    if (replaying || (!playing && rooms[activeRoom].sandbox)) return;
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
if (closedRooms.has(activeRoom) && navigator.onLine) showRooms();
if (saved) $('credit').textContent = 'Recorded session · ' + events.length + ' events';
if (!navigator.onLine && rooms.demo) {
  $('mode').textContent = 'Offline demo';
  window.addEventListener('online', () => location.reload(), { once: true });
} else if (remote) {
  window.connectionStatus('Connecting to ' + (window.pocketRemote || location.host) + '…');
  if (!window.pocketDesktop) syncRooms();
  setTimeout(markReady, 8000);
} else if (followCLI) {
  $('mode').classList.add('live');
  $('credit').textContent = 'Local session · Updates from your CLI agent';
  sync();
}
if (!remote || !navigator.onLine) markReady();
setInterval(tick, 100);

// Keep native webviews and exported recordings independent of the installed web app.
if (!saved && !window.pocketDesktop && isSecureContext && /^https?:$/.test(location.protocol)
    && 'serviceWorker' in navigator && !location.pathname.includes('/view/')) {
  navigator.serviceWorker.register('./sw.js', { updateViaCache: 'none' })
    .catch(error => console.warn('Offline Lab unavailable', error));
  window.addEventListener('beforeinstallprompt', event => {
    event.preventDefault();
    installPrompt = event;
    if (dialog.open && $('watchDemo')) offerInstall();
  });
  window.addEventListener('appinstalled', () => {
    installPrompt = null;
    $('installLab')?.remove();
  });
}

function offerInstall() {
  if (!installPrompt || $('installLab')) return;
  const button = document.createElement('button');
  button.id = 'installLab';
  button.innerHTML = icon('computer') + 'Install Longevidence Lab';
  button.onclick = () => {
    installPrompt.prompt();
    installPrompt = null;
    button.remove();
  };
  $('watchDemo').before(button);
}
