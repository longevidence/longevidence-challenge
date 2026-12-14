// Ink on paper. Keep the 320 × 192 stage coordinates, but rasterise strokes
// at display resolution. Three seeded variations give moving parts a soft wobble.
function pen(c, frame = 0) {
  let seed = 227 + (frame % 3) * 157;
  const jitter = () => (seed = (seed * 16807) % 2147483647) / 2147483647 - 0.5;
  const ink = '#202321',
    white = '#fffefa',
    glass = '#e9efed',
    mint = '#62c69c',
    rose = '#ea8778',
    blue = '#5798c3';
  c.lineCap = c.lineJoin = 'round';
  function stroke(col, w, fill) {
    if (fill) {
      c.fillStyle = fill;
      c.fill();
    }
    if (w) {
      c.strokeStyle = col;
      c.lineWidth = w;
      c.stroke();
    }
  }
  function path(points, col = ink, w = 1.15, fill) {
    c.beginPath();
    let [a, b] = points;
    c.moveTo(a, b);
    for (let i = 2; i < points.length; i += 2) {
      const x = points[i],
        y = points[i + 1];
      const bow = Math.min(3, Math.hypot(x - a, y - b) * 0.07);
      c.quadraticCurveTo(
        (a + x) / 2 + jitter() * bow,
        (b + y) / 2 + jitter() * bow,
        x + jitter() * 0.38,
        y + jitter() * 0.38,
      );
      a = x;
      b = y;
    }
    if (fill) c.closePath();
    stroke(col, w, fill);
  }
  function line(a, b, x, y, col, w) {
    path([a, b, x, y], col, w);
  }
  function box(x, y, w, h, fill = white, col = ink, width = 1.1) {
    path([x, y, x + w, y + 0.25, x + w - 0.1, y + h, x, y + h - 0.2], col, width, fill);
  }
  function oval(x, y, rx, ry, fill = white, col = ink, w = 1.1, angle = 0) {
    c.beginPath();
    c.ellipse(x, y, rx * (1 + jitter() * 0.065), ry * (1 + jitter() * 0.055), angle, 0, Math.PI * 2);
    stroke(col, w, fill);
  }
  function dot(x, y, r, fill = ink, col = ink, w = 0.85) {
    oval(x, y, r, r, fill, col, w);
  }
  function curve(x, y, a, b, u, v, col = ink, w = 1.15) {
    c.beginPath();
    c.moveTo(x, y);
    c.quadraticCurveTo(a + jitter() * 0.6, b + jitter() * 0.6, u, v);
    stroke(col, w);
  }
  return { ink, white, glass, mint, rose, blue, line, box, oval, dot, path, curve };
}

function drawSketchRobot(c, kind, x, y, t, action, flip = false) {
  c.save();
  c.translate(x, y);
  if (flip) c.scale(-1, 1);
  const time = t + kind * 0.37,
    step = Math.floor(time * 6),
    walk = action === 'walk',
    cheer = action === 'done';
  const p = pen(c, Math.floor(time * 3));
  const { ink, white, glass, mint, rose, blue, line, box, oval, dot, path, curve } = p;
  const wave = (f, a) => a * Math.sin(time * f);
  const lift = cheer ? Math.abs(wave(5, 5)) : walk ? Math.abs(wave(10, 1.7)) : 0;
  const model = modelStations[action];
  const offset = action === 'search' ? 9 : model || action === 'test' ? -9 : 0;
  c.translate(offset, 0);

  // The head is a little hand-inked machine. Everything below it is a
  // stick figure, leaning from the hip towards its tools.
  const lean = walk ? 3 : action === 'write' ? 2 : action === 'think' ? -1.6 : -Math.sign(offset) * 2.1;
  const neck = -23 - lift + wave(3, 0.6);
  const hip = -10 - lift;
  const shoulder = neck + 3;
  const weight = 1.55;
  for (const side of [-1, 1]) {
    const stride = walk ? wave(10, side * 6.2) : side * (5 + (kind % 3));
    const foot = walk ? Math.min(0, wave(10, side * 4)) : -lift;
    if (walk || cheer) path([0, hip, stride * 0.4 + 1.5, hip + 5, stride, foot], ink, weight);
    else line(0, hip, stride, foot, ink, weight);
  }
  line(0, hip, lean, neck - 1, ink, weight);
  c.save();
  c.translate(lean, neck);
  c.rotate(
    (action === 'think' ? -0.19 : action === 'write' ? 0.18 : -Math.sign(offset) * 0.09) + wave(3, 0.04),
  );
  const half = [8.8, 8, 9, 7.5, 8][kind];
  if (kind === 0) {
    line(0, -12, wave(3, 1), -17);
    dot(wave(3, 1), -18, 1.55, white, ink, 1.2);
  } else if (kind === 1) {
    for (const s of [-1, 1]) {
      const tip = s * 7 + wave(4, 0.9);
      line(s * 3, -12, tip, -17, ink, 1.2);
      dot(tip, -17, 1.55, white, ink, 1.1);
      curve(s * 7, -10, s * 13, -14, s * 11, -5 + wave(5, 1.5), ink, 1.4);
    }
  } else if (kind === 2) {
    for (let i = -1; i <= 1; i++)
      path([i * 3 - 1, -12, i * 3, -17 + Math.abs(i), i * 3 + 2, -18 + Math.abs(i)], ink, 1.45);
  } else if (kind === 3) {
    line(0, -12, 0, -17);
    const rotor = 1 + Math.abs(wave(6, 5));
    oval(0, -17, rotor, 1.25, white, ink, 1.1);
  } else {
    curve(-9, -7, -1, -25, 9, -7, ink, 1.4);
    for (const side of [-1, 1]) oval(side * 8, -6, 2.4, 3.8, white, ink, 1.4);
  }
  box(-half, -12, half * 2, 12, white, ink, 1.38);
  const look = offset ? -Math.sign(offset) * 0.8 : 0;
  for (const s of kind === 3 ? [0] : [-1, 1]) {
    const a = 3.55 * s;
    if (kind === 0 || kind === 3) dot(a, -7, kind === 0 ? 3.2 : 3.6, white, ink, 0.95);
    if (cheer) curve(a - 1.6, -7, a, -10, a + 1.6, -7, ink, 1.2);
    else if (time % 3.8 > 3.56) line(a - 1.1, -7, a + 1.1, -7, ink, 1.2);
    else dot(a + look, -7 + (action === 'think' ? -0.7 : 0), kind === 3 ? 1.7 : 1.04, ink, ink, 0);
  }
  if (kind === 0) line(-0.5, -7, 0.5, -7, ink, 1);
  if (cheer) curve(-2, -3, 0, -1, 2, -3, ink, 1);
  else line(-2, -2.5, 2, -2.5, ink, 0.95);
  c.restore();

  function arm(s, u, v) {
    const elbow = model && v < -18 ? 12 : (u + lean) / 2 + 2 * s;
    const h = Math.max(shoulder + 2, (shoulder + v) / 2 + 1.7);
    path([lean * 0.8, shoulder, elbow, h, u, v], ink, 1.45);
  }
  const rest = () => arm(-1, -8, -9 - lift + wave(4, 1));
  if (model) drawModelKit(p, action, time, arm);
  else if (action === 'search') {
    box(-35, -23, 22, 18, white, ink, 1.35);
    path([-35, -5, -31, -1, -6, -1, -13, -5], ink, 1.25, glass);
    box(-33, -21, 18, 4, glass);
    for (let i = 0; i < 3; i++) line(-31, -14 + i * 3, -23 + ((i + step) % 5), -14 + i * 3, ink, 0.85);
    const v = -15 + (step % 6);
    dot(-22, v, 3, white);
    line(-20, v + 2, -17, v + 5, ink, 1.6);
    arm(-1, -15, -5 - (step % 2) * 2);
    arm(1, -9, -7 + (step % 2) * 2);
  } else if (action === 'test') {
    rest();
    const dy = wave(5, 2);
    path([19, -22, 19, -13, 12, -3, 13, -1, 32, -1, 33, -3, 26, -13, 26, -22], ink, 1.4, white);
    path([15, -4, 18, -10, 27, -10, 31, -3, 15, -3], mint, 1, mint);
    line(17, -22, 28, -22);
    line(16, -26 + dy, 24, -6, ink, 1.4);
    arm(1, 17, -20 + dy);
    for (let i = 0; i < 3; i++) dot(23 + wave(3 + i, 3), -25 - ((time * 9 + i * 5) % 14), 1 + i / 3, white);
  } else if (action === 'write') {
    box(-20, -8, 40, 9, glass);
    path([-12, -13, 11, -13, 15, -1, -10, -1], ink, 1.2, white);
    const v = step % 18;
    for (let i = 0; i <= v / 6; i++)
      line(-7, -10 + 3 * i, i === Math.floor(v / 6) ? -6 + (v % 6) * 3 : 9, -10 + 3 * i, ink, 0.8);
    const u = -6 + (v % 6) * 3,
      h = -10 + Math.floor(v / 6) * 3;
    line(u, h, u + 10, h - 10, ink, 2.6);
    line(u + 2, h - 2, u + 10, h - 10, mint, 1.3);
    arm(-1, -11, -7);
    arm(1, u + 6, h - 6);
  } else if (action === 'think') {
    rest();
    arm(1, 2 + wave(4, 1.4), -22);
    dot(12, -34, 1, white);
    dot(15, -37, 1.5, white);
    oval(15, -47, 10, 8, white);
    if (step % 24 < 14) for (let i = -1; i <= 1; i++) dot(15 + i * 4, -47 + Math.sin(7 * time - i), 0.9);
    else {
      dot(15, -48, 4, '#ffe79d');
      line(13, -43, 17, -43, ink, 1.8);
      line(14, -46, 15, -44);
    }
  } else if (action === 'finding' || action === 'goal') {
    rest();
    const v = -36 + wave(4, 2);
    box(9, v, 16, 20, white);
    box(14, v - 1, 6, 3, glass);
    for (let i = 0; i < 3; i++) {
      if (action === 'finding')
        line(13 + i * 4, v + 16, 13 + i * 4, v + 16 - Math.min(4 + i * 4, 1 + (step % 16)), mint, 2.6);
      else {
        dot(12, v + 6 + i * 4, 1, i <= (step >> 1) % 3 ? mint : white);
        line(15, v + 6 + i * 4, 22, v + 6 + i * 4, ink, 0.85);
      }
    }
    arm(1, 12, v + 17);
  } else if (action === 'assign') {
    rest();
    arm(1, 12, -13 + wave(5, 3));
    sketchMail(p, 17, -20 - (step % 12) * 2);
  } else if (cheer) {
    for (const s of [-1, 1]) {
      arm(s, s * 16, -22 - lift + wave(8, 3));
      for (let i = 0; i < 3; i++)
        line(s * 17, -28 - i * 3 - lift, s * (19 + (step % 3)), -28 - i * 4 - lift, ink, 1.2);
    }
  } else {
    for (const s of [-1, 1])
      arm(s, walk ? wave(10, -s * 10) : 7 * s, -9 - lift + s * (walk ? wave(11, 4) : wave(3, 1.2)));
  }
  c.restore();
}
function sketchMail({ box, path, dot, rose }, x, y) {
  box(x - 8, y - 5, 16, 10);
  path([x - 8, y - 5, x, y + 1, x + 8, y - 5]);
  dot(x, y + 1, 1.6, rose);
}

function makeSketchRoom(canvas, resident) {
  const scale = canvas.width / 320;
  const bg = document.createElement('canvas');
  bg.width = canvas.width;
  bg.height = canvas.height;
  const c = bg.getContext('2d');
  c.scale(scale, scale);
  const { ink, white, glass, mint, rose, line, box, oval, dot, path, curve } = pen(c);
  const trim = robots[resident]?.[1] || mint;
  const grey = '#909995';
  c.fillStyle = white;
  c.fillRect(0, 0, 320, 192);
  // Wall, floor and the long back bench.
  line(0, 79, 320, 79, grey, 0.8);
  line(0, 82, 320, 82, grey, 0.7);
  for (const x of [18, 77, 243, 302]) line(x, 73, x, 91);
  box(6, 68, 84, 5, glass);
  box(230, 68, 84, 5, glass);
  for (let i = 0; i < 6; i++) line(31 + i * 5, 77, 34 + i * 5, 74, grey, 0.65);
  // Monitor and a stack of references.
  box(28, 34, 40, 28, white, ink, 1.3);
  box(31, 37, 34, 20, glass);
  line(48, 63, 48, 67, ink, 3);
  line(39, 67, 57, 67, ink, 2);
  dot(62, 60, 0.9, trim);
  path([35, 42, 38, 45, 35, 48]);
  line(40, 48, 44, 48);
  for (let i = 0; i < 3; i++) box(68 + (i % 2) * 3, 63 - 5 * i, 17, 4, i === 1 ? trim : white);
  // Pinned plot with error bars and a hand-circled outlier.
  box(108, 11, 101, 47, glass);
  box(106, 9, 101, 47, white, ink, 1.4);
  path([114, 16, 114, 48, 166, 48]);
  path([118, 43, 127, 37, 135, 40, 145, 27, 154, 31, 162, 20], mint, 1.7);
  for (const [x, y] of [
    [118, 43],
    [127, 37],
    [135, 40],
    [145, 27],
    [154, 31],
    [162, 20],
  ]) {
    line(x, y - 3, x, y + 3, ink, 0.75);
    dot(x, y, 1);
  }
  oval(162, 20, 6.6, 5.6, null, ink, 1, -0.5);
  curve(183, 22, 177, 16, 170, 20);
  path([172, 17, 170, 20, 174, 21]);
  box(175, 28, 20, 21, '#fff5ce');
  dot(185, 29, 1.3, rose);
  for (let i = 0; i < 3; i++) {
    path([178, 34 + i * 5, 179, 35 + i * 5, 181, 32 + i * 5], ink, 0.8);
    line(184, 34 + i * 5, 192 - i * 2, 34 + i * 5, ink, 0.8);
  }
  line(103, 56, 211, 56, ink, 1.7);
  line(141, 54, 151, 54, trim, 2);
  // Microscope, slide, small flask and clock.
  oval(267, 66, 15, 2, glass);
  curve(267, 45, 287, 49, 271, 65, ink, 4);
  curve(267, 45, 287, 49, 271, 65, glass, 1.7);
  path([260, 52, 256, 49, 266, 34, 271, 37], ink, 1.3, glass);
  line(265, 34, 272, 38, ink, 2.4);
  dot(274, 51, 3.2, trim);
  line(252, 57, 269, 57, ink, 1.7);
  line(257, 55, 264, 55, mint, 1.5);
  path([238, 50, 238, 57, 232, 66, 246, 66, 242, 57, 242, 50], ink, 1, white);
  line(237, 63, 242, 63, mint, 2.8);
  dot(291, 20, 10, white, ink, 1.3);
  path([291, 14, 291, 20, 295, 23]);
  // Loose floor hatching and two potted plants frame the open workspace.
  for (const [x, y] of [
    [84, 103],
    [194, 90],
    [20, 145],
    [221, 155],
    [130, 174],
    [283, 124],
    [68, 183],
  ])
    for (let i = 0; i < 3; i++) line(x + i * 4, y, x + 2 + i * 4, y - 2, grey, 0.58);
  function plant(x, y, s) {
    c.save();
    c.translate(x, y);
    c.scale(s, s);
    for (let i = -2; i <= 2; i++) {
      const a = i * 0.52;
      const u = 10 * Math.sin(a),
        v = -12 - 11 * Math.cos(a);
      curve(0, -8, u, -11, u, v);
      oval(u, v, 2.7, 6, i % 2 ? white : mint, ink, 0.9, a);
    }
    path([-8, -11, 8, -11, 6, 0, -6, 0], ink, 1.1, white);
    box(-9, -12, 18, 3, glass);
    c.restore();
  }
  plant(15, 68, 0.78);
  plant(300, 68, 0.8);
  plant(305, 185, 1.45);
  box(-4, 169, 65, 5, glass);
  line(55, 174, 55, 192);
  oval(42, 160, 6, 4);
  box(27, 154, 14, 14, white);
  oval(34, 154, 7, 2, ink);
  path([31, 159, 34, 162, 37, 159], mint, 2);
  for (let i = 0; i < 3; i++) box(1 + (i % 2) * 3, 164 - 5 * i, 22, 5, i === 1 ? trim : white);
  const ctx = canvas.getContext('2d');
  ctx.scale(scale, scale);
  return function paint(t, bots, mail) {
    ctx.drawImage(bg, 0, 0, 320, 192);
    const p = pen(ctx, Math.floor(t * 3));
    for (let i = 0; i < 2; i++) {
      const y = 151 - ((t * 5 + 5 * i) % 10);
      p.curve(33 + i * 3, y, 37 + i * 3, y - 3, 33 + i * 3, y - 7, grey, 0.9);
    }
    if (bots.some((b) => b.action === 'search')) {
      for (let i = 0; i < 3; i++)
        p.line(47, 42 + i * 4, 50 + ((Math.floor(t * 6) + i * 4) % 12), 42 + i * 4, ink, 0.9);
    }
    for (const { kind, x, y, action, flip } of bots) {
      p.oval(x, y + 1, 19, 2.1, '#e1e6e2', ink, 0);
      drawSketchRobot(ctx, kind, x, y, t, action, flip);
    }
    if (mail) sketchMail(p, mail.x, mail.y);
  };
}
