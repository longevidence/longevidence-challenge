// One pixel here is one lab pixel. Origins are at the middle of the work
// area, on the floor. Every pose including its equipment fits in 55px.
const robots = [
  // Name, enamel, shadow, highlight, LED colour.
  ['Miso', '#ffbc40', '#e67736', '#ffe899', '#66ffdd'],
  ['Pip', '#c398ff', '#8757c1', '#f4d8ff', '#ffbcea'],
  ['Moss', '#52d9b6', '#228883', '#a8ffcb', '#caff6c'],
  ['Dot', '#ff8291', '#c44263', '#ffd6bd', '#ffdd83'],
  ['Bolt', '#67b6ff', '#4262b7', '#b6f4ff', '#9cffff'],
];

function drawRobot(c, kind, x, y, t, action, flip = false) {
  const [, shell, dark, shine, led] = robots[kind];
  const ink = '#342843',
    screen = '#25213d',
    steel = '#8790b0',
    white = '#fffbea',
    chrome = '#dce8f9',
    pink = '#ff7896',
    gold = '#ffcf48',
    teal = '#44dbb3';
  const walking = action === 'walk',
    cheering = action === 'done';
  const time = t + kind * 0.37;
  const frame = Math.floor(time * 8),
    beat = frame % 2;
  const wave = (freq, amp) => Math.round(Math.sin(time * freq) * amp);
  function r(x, y, w, h, color) {
    c.fillStyle = color;
    c.fillRect(x, y, w, h);
  }
  function cut(x, y, w, h, col, d = 1) {
    r(x + d, y, w - 2 * d, h, col);
    r(x, y + d, w, h - 2 * d, col);
    if (d > 1) r(x + 1, y + 1, w - 2, h - 2, col);
  }
  function caseAt(x, y, w, h, col, highlight, d = 1) {
    cut(x, y, w, h, ink, d);
    cut(x + 1, y + 1, w - 2, h - 2, col, Math.max(0, d - 1));
    if (highlight) r(x + d + 1, y + 1, w - 2 * d - 2, 1, highlight);
  }
  function line(a, b, x, y, col, w = 1) {
    const steps = Math.max(Math.abs(x - a), Math.abs(y - b), 1);
    for (let i = 0; i <= steps; i++)
      r(Math.round(a + ((x - a) * i) / steps), Math.round(b + ((y - b) * i) / steps), w, w, col);
  }
  function spark(x, y, col) {
    r(x - 2, y, 5, 1, col);
    r(x, y - 2, 1, 5, col);
    r(x - 1, y - 1, 3, 3, col);
  }
  function arm(side, x, y) {
    // Route a raised instrument arm around the visor.
    if (side > 0 && modelStations[action] && y < -14) {
      line(5, -12, 12, -12, ink, 3);
      line(12, -12, x - 1, y - 1, ink, 3);
      line(6, -11, 13, -11, steel);
      line(13, -11, x, y, steel);
    } else {
      line(6 * side - 1, -12, x - 1, y - 1, ink, 3);
      line(6 * side, -11, x, y, steel);
    }
    caseAt(x - 3, y - 2, 6, 6, shell, shine);
    r(x - 1, y + 1, 3, 1, dark);
  }
  function chassis() {
    const step = walking ? [0, 2, 0, -2][frame % 4] : 0;
    if (kind === 1) {
      // A hovering bell skirt with a pulsing ion drive.
      cut(-4, -7, 9, 6 + beat, '#578ffe');
      r(-2, -5, 5, 4, '#56eaf6');
      r(-1, -5, 3, 3, white);
      caseAt(-7, -16, 15, 10, shell, shine, 2);
      caseAt(-9, -9, 19, 4, dark, shine);
      for (const side of [-1, 1]) r(side * 5, -8, 2, 2, white);
    } else if (kind === 2 || kind === 3) {
      // Moss has tracks. Dot rolls on a single wheel.
      const half = kind === 2 ? 11 : 5;
      caseAt(-half, -7, 2 * half + 1, 8, '#525476', steel, 2);
      for (let i = -half + 2; i < half - 1; i += 4) r(i + (walking ? beat : 0), -4, 2, 3, ink);
      caseAt(-half + 1, -16, 2 * half - 1, 11, dark, shine, 2);
      if (kind === 2) r(-8, -13, 17, 6, shell);
    } else {
      for (const side of [-1, 1]) {
        const base = side * 5;
        const lift = Math.max(0, side * step);
        r(base - 2, -9, 5, 7, ink);
        r(base - 1, -8, 3, 5, steel);
        if (kind === 4) r(base - 2, -6, 5, 1, white);
        caseAt(base - 4, -4 - lift, 9, 5, dark, shell);
      }
      const w = kind === 4 ? 6 : 8;
      caseAt(-w, -16, 2 * w + 1, 12, shell, shine, 2);
      r(1 - w, -6, 2 * w - 1, 1, dark);
    }
    caseAt(-5, -14, 11, 8, chrome, white);
    r(-3, -12, 7, 4, screen);
    for (let i = 0; i < 3; i++) r(-2 + i * 2, -11, 1, 2, i < 1 + (Math.floor(time * 2) % 3) ? led : steel);
  }
  function head() {
    if (kind === 0) {
      // Brass radio aerial and round spectacles.
      r(-1, -35, 3, 7, ink);
      caseAt(-2, -37, 5, 5, beat ? pink : gold, white);
    } else if (kind === 1) {
      // Flexible twin cable bunches and a side-swept fringe.
      for (const side of [-1, 1]) {
        const h = wave(5, 1) * side;
        line(side * 8, -29, side * 13, -32 + h, ink, 2);
        caseAt(side * 13 - 3, -33 + h, 7, 11, dark, shine, 2);
        r(side * 13 - 2, -31 + h, 4, 6, shell);
        r(side * 13 - 2, -27 + h, 4, 2, pink);
      }
    } else if (kind === 2) {
      for (let i = 0; i < 3; i++) {
        const a = i * 5 - 7;
        caseAt(a, -34 - (i % 2) * 2, 6, 7, '#8dc646', '#ecff8a');
        r(a + 3, -32 - (i % 2) * 2, 2, 4, teal);
      }
    } else if (kind === 3) {
      // Wind-up propeller.
      r(-1, -34, 3, 5, ink);
      const w = 3 + Math.abs(wave(6, 7));
      caseAt(-w, -35, 2 * w + 1, 4, chrome, white);
      caseAt(-2, -36, 5, 6, gold, white);
    } else {
      // Fins, headphone band and a lightning-shaped crest.
      for (const side of [-1, 1]) caseAt(side * 11 - 2, -35, 5, 12, dark, shine);
      line(4, -36, -1, -31, ink, 3);
      line(4, -35, 0, -31, gold, 2);
    }
    const half = [12, 11, 13, 11, 11][kind],
      top = [-31, -32, -29, -32, -32][kind];
    for (const side of [-1, 1]) {
      const u = side * (half + 1);
      caseAt(u - 2, -26, 5, 10, dark, shine);
      r(u - 1, -23, 3, 4, kind === 4 ? gold : shell);
    }
    caseAt(-half, top, 2 * half + 1, -13 - top, dark, shine, 2);
    cut(1 - half, top + 1, 2 * half - 1, -16 - top, shell, 2);
    r(3 - half, top + 1, 2 * half - 6, 2, shine);
    r(4 - half, top + 1, 4, 1, white);
    const look =
      action === 'search'
        ? -2
        : action === 'test' || modelStations[action]
          ? 2
          : action === 'think'
            ? wave(2, 1)
            : 0;
    c.translate(look, 0);
    const visor = kind === 2 ? 10 : 9;
    cut(-visor, -27, 2 * visor + 1, 12, ink, 2);
    cut(1 - visor, -26, 2 * visor - 1, 10, screen, 2);
    r(2 - visor, -26, 2 * visor - 4, 1, '#4e4b79');
    const blink = t > 0 && time % 3.8 > 3.59;
    const eyeY = action === 'think' ? -24 : ['write', 'search'].includes(action) ? -22 : -23;
    if (kind === 3) {
      caseAt(-6, -28, 13, 13, steel, white, 2);
      cut(-5, -27, 11, 11, screen, 2);
      cut(-3, -25, 7, 7, led, 2);
      r(-2 + look, -23, 4, blink ? 1 : 4, ink);
      r(-1 + look, -24, 2, 2, white);
    } else {
      for (const side of [-1, 1]) {
        const a = side * (kind === 0 ? 6 : 5);
        if (kind === 0) {
          cut(a - 6, -28, 13, 13, ink, 2);
          cut(a - 5, -27, 11, 11, '#ffb354', 2);
          cut(a - 4, -26, 9, 9, '#2f3454', 2);
          r(a - 3, -25, 3, 1, white);
          r(a - 4, -24, 1, 2, white);
        }
        if (cheering) {
          r(a - 1, eyeY, 3, 2, led);
          r(a - 2, eyeY + 2, 1, 2, led);
          r(a + 2, eyeY + 2, 1, 2, led);
        } else if (blink) r(a - 2, eyeY + 2, 5, 1, led);
        else {
          r(a - 1, eyeY, 3, kind === 2 ? 4 : 5, led);
          r(a - 1, eyeY, 2, 1, white);
        }
        r(a - 1, -18, 3, 1, pink);
      }
      if (kind === 0) r(-1, -23, 3, 1, gold);
      r(-1, -19, 3, 1, led);
      r(-2, -20, 1, 1, led);
      r(2, -20, 1, 1, led);
    }
    if (kind === 1) {
      for (let i = 0; i < 3; i++) line(-8 + i * 5, -30, -5 + i * 4, -27 + (i % 2), dark, 3);
      spark(7, -28, gold);
    }
    if (kind === 4) {
      line(5, -31, -1, -27, gold, 2);
      r(-1, -28, 6, 2, gold);
      line(4, -27, 1, -24, gold, 2);
    }
  }

  c.save();
  c.translate(x, y);
  if (flip) c.scale(-1, 1);
  const lift = cheering
    ? Math.round(Math.abs(Math.sin(time * 4)) * 5)
    : walking
      ? beat
      : kind === 1
        ? 1 + wave(4, 1)
        : 0;
  c.translate(action === 'search' ? 10 : modelStations[action] ? -9 : action === 'test' ? -8 : 0, -lift);
  chassis();
  c.save();
  c.translate(0, walking ? 0 : wave(3, 1));
  head();
  c.restore();

  // Keep the laptop, desk and lab stand planted when the hover drive bobs.
  if (modelStations[action] || ['search', 'test', 'write'].includes(action)) c.translate(0, lift);
  if (modelStations[action]) {
    drawModelKit(
      {
        ink,
        white,
        glass: chrome,
        mint: teal,
        rose: pink,
        blue: '#578ffe',
        box: (x, y, w, h, col) => caseAt(x, y, w, h, col, white),
        line(a, b, x, y, col, w) {
          const d = Math.floor(w / 2);
          line(
            Math.round(a) - d,
            Math.round(b) - d,
            Math.round(x) - d,
            Math.round(y) - d,
            col,
            Math.round(w),
          );
        },
        dot(x, y, radius, col) {
          const d = Math.round(radius);
          for (let i = -d; i <= d; i++) {
            const w = Math.round(Math.sqrt(d * d - i * i));
            r(Math.round(x) - w, Math.round(y) + i, 2 * w + 1, 1, ink);
            if (w) r(Math.round(x) - w + 1, Math.round(y) + i, 2 * w - 1, 1, col);
          }
        },
      },
      action,
      time,
      arm,
    );
  } else if (action === 'search') {
    // Two hands alternate over the keys. The cursor moves down a web page.
    caseAt(-36, -6, 30, 7, steel, chrome);
    caseAt(-36, -24, 21, 20, chrome, white, 2);
    r(-34, -22, 17, 15, screen);
    r(-33, -21, 15, 3, '#9cebff');
    r(-32, -20, 3 + (frame % 9), 1, ink);
    for (let i = 0; i < 3; i++) {
      const v = -16 + i * 3;
      r(-33, v, 2, 2, teal);
      r(-30, v, 7 + ((i + Math.floor(frame / 4)) % 5), 1, white);
    }
    const cursor = -17 + 3 * (Math.floor(frame / 4) % 3);
    r(-22, cursor, 2, 5, gold);
    r(-20, cursor + 2, 2, 2, gold);
    for (let i = 0; i < 6; i++) r(-21 + i * 2, -4, 1, 2, ink);
    arm(-1, -15, -10 + beat * 4);
    arm(1, -8, -6 - beat * 4);
    for (let i = 0; i <= Math.floor(frame / 2) % 3; i++) r(-32 + i * 4, -28 - i * 3, 3, 3 + i * 3, '#245d91');
  } else if (action === 'test') {
    // Collect a drop in a pipette, then dispense it into the reaction flask.
    arm(-1, -10, -10 + wave(5, 2));
    caseAt(11, -4, 24, 5, steel, chrome);
    caseAt(21, -17, 7, 10, chrome, white);
    for (let i = 0; i < 6; i++) {
      r(21 - i, -12 + i, 7 + i * 2, 2, ink);
      r(22 - i, -12 + i, 5 + i * 2, 1, i < 2 ? chrome : teal);
    }
    r(16, -7, 17, 3, ink);
    r(17, -7, 15, 2, teal);
    r(20, -9, 2, 3, white);
    r(24, -7, 2, 1, white);
    const phase = frame % 16,
      tip = -28 + Math.min(4, Math.floor(phase / 2));
    line(15, tip - 6, 23, tip, ink, 3);
    line(16, tip - 5, 24, tip, chrome);
    arm(1, 15, tip - 4);
    r(15, tip - 6, 3, 2, pink);
    if (phase < 6) r(24, -22 + phase, 2, 3, '#ce45db');
    else
      for (let i = 0; i < 3; i++) {
        const rise = (phase - 6 + i * 3) % 10;
        cut(23 + wave(5 + i, 4), -17 - rise * 2, 4, 4, ink);
        r(24 + wave(5 + i, 4), -16 - rise * 2, 2, 2, i === 1 ? pink : teal);
      }
  } else if (action === 'write') {
    // Fold-out drafting desk, ruled page and moving pencil.
    caseAt(-21, -10, 43, 12, '#b36352', '#ffda87');
    r(-20, -8, 41, 6, '#efaa63');
    caseAt(-15, -13, 29, 13, white, white);
    r(-10, -12, 1, 11, pink);
    const word = frame % 24,
      row = Math.floor(word / 6);
    for (let i = 0; i <= row; i++) r(-8, -11 + i * 3, i === row ? 1 + (word % 6) * 3 : 15, 1, '#646394');
    const a = -7 + (word % 6) * 3,
      b = -11 + row * 3;
    arm(-1, -14, -8);
    line(a, b, a + 12, b - 7, ink, 4);
    line(a + 1, b + 1, a + 13, b - 6, gold, 2);
    r(a + 12, b - 7, 3, 3, pink);
    arm(1, a + 9, b - 3);
  } else if (action === 'think') {
    arm(-1, -9, -8 + wave(4, 1));
    arm(1, 5 + wave(3, 2), -14);
    // The projected thought starts as three dots and resolves into a lamp.
    r(12, -34, 3, 3, ink);
    r(15, -38, 3, 3, ink);
    caseAt(6, -55, 21, 17, white, white, 2);
    if (frame % 32 < 19) {
      for (let i = 0; i < 3; i++) r(10 + 5 * i, -47 + Math.round(Math.sin(time * 6 - i)), 3, 3, ink);
    } else {
      caseAt(12, -53, 9, 10, gold, white, 2);
      r(14, -44, 5, 3, ink);
      r(15, -43, 3, 1, steel);
      if (beat) {
        r(8, -49, 3, 2, '#ef8b34');
        r(22, -49, 3, 2, '#ef8b34');
      }
    }
  } else if (action === 'finding' || action === 'goal') {
    const v = -32 + wave(4, 2);
    arm(-1, -9, -8);
    arm(1, 14, v + 13);
    caseAt(11, v - 6, 16, 20, white, white);
    r(16, v - 7, 6, 3, dark);
    r(14, v + 9, 10, 1, steel);
    if (action === 'finding') {
      for (let i = 0; i < 3; i++) {
        const h = Math.min(4 + 3 * i, 1 + (frame % 20));
        r(14 + i * 4, v + 9 - h, 3, h, [pink, gold, teal][i]);
      }
      if (frame % 20 > 10) spark(20, v - 11, gold);
    } else {
      for (let i = 0; i < 3; i++) {
        r(17, v - 1 + i * 3, 7, 1, steel);
        r(13, v - 1 + i * 3, 2, 2, i <= Math.floor(frame / 4) % 3 ? teal : chrome);
      }
    }
  } else if (action === 'assign') {
    arm(-1, -9, -9);
    arm(1, 12, -10);
    const mailY = -20 - Math.floor((frame % 14) / 2) * 3;
    caseAt(10, mailY, 17, 12, white, gold);
    line(11, mailY + 1, 18, mailY + 6, dark);
    line(18, mailY + 6, 25, mailY + 1, dark);
    r(17, mailY + 5, 3, 3, pink);
  } else if (cheering) {
    for (const side of [-1, 1]) {
      arm(side, 16 * side, -23 + wave(8, 3));
      spark(20 * side, -35 + wave(6, 5), gold);
      spark(9 * side, -43 + wave(5, 3), white);
    }
  } else {
    const swing = walking ? wave(12, 4) : wave(3, 1);
    arm(-1, -10, -9 + swing);
    arm(1, 10, -9 - swing);
  }
  c.restore();
}
