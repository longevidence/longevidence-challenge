// The room is painted once at sprite resolution. Only the small animated
// details and the team need to be drawn on subsequent frames.
function makeRoom(canvas, resident) {
  // Repeat each solo robot's enamel colours on its rug and wall trim.
  const [, , trim] = robots[resident] || [];
  const rug = robots[resident]?.[1] || '#f28a67';
  const bg = document.createElement('canvas');
  bg.width = 320;
  bg.height = 192;
  let c = bg.getContext('2d');
  const ink = '#49354b',
    oak = '#ba6850',
    honey = '#ef9d59',
    light = '#ffd489';
  const white = '#fff9dc',
    violet = '#9b86c4',
    jade = '#39816f',
    green = '#73c769';
  const blue = '#7ce0ed',
    red = '#f46766',
    shade = '#713e583b';
  let seed = 193;
  const rand = (n) => Math.floor(((seed = (seed * 16807) % 2147483647) / 2147483647) * n);
  function r(x, y, w, h, color) {
    c.fillStyle = color;
    c.fillRect(x, y, w, h);
  }
  function box(x, y, w, h, color, edge = ink) {
    r(x, y, w, h, edge);
    r(x + 1, y + 1, w - 2, h - 2, color);
  }
  function soft(x, y, w, h, color) {
    r(x + 2, y, w - 4, h, color);
    r(x + 1, y + 1, w - 2, h - 2, color);
    r(x, y + 2, w, h - 4, color);
  }
  function oval(x, y, a, b, color) {
    for (let i = -b; i <= b; i++) {
      const d = Math.round(a * Math.sqrt(1 - (i / (b + 0.25)) ** 2));
      r(x - d, y + i, 2 * d + 1, 1, color);
    }
  }
  function line(x, y, x2, y2, color) {
    const n = Math.max(Math.abs(x2 - x), Math.abs(y2 - y), 1);
    for (let i = 0; i <= n; i++)
      r(Math.round(x + ((x2 - x) * i) / n), Math.round(y + ((y2 - y) * i) / n), 1, 1, color);
  }
  function star(x, y, col) {
    r(x - 2, y, 5, 1, col);
    r(x, y - 3, 1, 7, col);
    r(x - 1, y - 1, 3, 3, col);
  }
  function leaf(x, y, dir) {
    const dx = dir > 0 ? x : x - 6;
    soft(dx, y, 7, 6, '#35596a');
    soft(dx + 1, y, 5, 5, jade);
    r(dx + 2, y, 3, 3, green);
    r(dx + 2, y, 2, 1, '#c4ed7e');
    r(dir > 0 ? x + 5 : x, y, 2, 2, jade);
  }
  function vine(x, y, n) {
    for (let i = 0; i < n; i++) {
      const dir = i % 2 ? 1 : -1;
      r(x, y, 1, 6, '#395c56');
      leaf(x, y + 1, dir);
      x += rand(3) - 1;
      y += 4;
    }
  }
  function plant(x, y, size = 1) {
    c.save();
    c.translate(x, y);
    c.scale(size, size);
    box(-6, -8, 12, 8, oak);
    r(-5, -6, 8, 5, honey);
    r(-4, -5, 2, 3, light);
    box(-7, -10, 14, 4, honey);
    r(-6, -9, 10, 1, light);
    for (const dir of [-1, 1]) {
      line(0, -11, dir * 4, -18, ink);
      leaf(dir * 3, -20, dir);
      leaf(dir * 4, -15, dir);
    }
    leaf(-3, -22, 1);
    leaf(-6, -16, 1);
    leaf(0, -17, 1);
    leaf(-2, -13, 1);
    c.restore();
  }
  function windowAt(x) {
    r(x + 2, 12, 62, 47, shade);
    box(x, 10, 62, 47, oak);
    box(x + 2, 12, 58, 43, light);
    box(x + 4, 14, 54, 39, '#77c9fa', '#96585b');
    r(x + 5, 23, 52, 29, '#9bdefb');
    r(x + 5, 34, 52, 17, '#cef4fc');
    for (let i = 0; i < 5; i++) {
      const u = x + 6 + rand(36),
        v = 18 + rand(18);
      soft(u, v, 14, 4, white);
      soft(u + 4, v - 3, 6, 6, white);
    }
    for (let j = 0; j < 2; j++)
      for (let i = 0; i < 49; i += 4) {
        const a = x + 5 + i,
          b = 36 + j * 7 + rand(5);
        soft(a, b, 5, 9, j ? '#59b282' : '#80c997');
        r(a, b + 3, 5, 49 - b, j ? '#59b282' : '#80c997');
        r(a + 1, b + 1, 3, 2, j ? '#9bd970' : '#c5ed97');
      }
    r(x + 5, 30, 52, 3, oak);
    r(x + 5, 30, 52, 2, light);
    r(x + 29, 14, 4, 39, oak);
    r(x + 30, 14, 2, 39, light);
    for (let i = 0; i < 3; i++) line(x + 8 + i * 4, 28, x + 17 + i * 4, 17, '#ffffff90');
    box(x - 3, 54, 68, 5, honey);
    r(x - 2, 55, 66, 1, white);
    vine(x + 1, 8, 8);
    vine(x + 6, 7, 4);
    vine(x + 60, 8, 5);
  }
  function stack(x, y, n) {
    for (let i = 0; i < n; i++) {
      const a = x + rand(4);
      box(a, y - 5, 16, 5, [red, violet, jade, light][i % 4]);
      r(a + 3, y - 3, 12, 2, white);
      y -= 4;
    }
  }
  function books(x, y, n) {
    for (let i = 0; i < n; i++) {
      const h = 10 + rand(7),
        w = 4 + rand(3);
      box(x, y - h, w, h, [red, light, jade, violet, blue][rand(5)]);
      r(x + 1, y - h + 2, w - 2, 1, white);
      r(x + 1, y - 3, w - 2, 1, shade);
      x += w - 1;
    }
  }
  function bench(x, y, w) {
    soft(x - 2, y + 22, w + 5, 7, shade);
    box(x + 2, y + 8, w - 4, 17, oak);
    for (const a of [x + 3, x + w - 9]) box(a, y + 17, 6, 10, oak);
    box(x + 3, y + 11, w - 6, 11, honey);
    for (let a = x + 4; a < x + w - 20; a += 19) {
      box(a, y + 12, 19, 10, honey, '#915357');
      r(a + 1, y + 13, 17, 1, light);
      box(a + 7, y + 15, 6, 3, light);
    }
    box(x, y, w, 12, oak);
    r(x + 1, y + 1, w - 2, 8, honey);
    r(x + 1, y + 1, w - 2, 1, light);
    r(x + 1, y + 8, w - 2, 1, light);
    for (let i = 0; i < w / 3; i++) r(x + 1 + rand(w - 8), y + 3 + rand(4), 2 + rand(5), 1, '#df8455');
    r(x + 3, y + 12, w - 6, 2, shade);
  }
  function paper(x, y, w, h, col) {
    r(x + 1, y + 1, w, h, shade);
    r(x, y, w, h, col);
    for (let a = 3; a < h - 1; a += 3) r(x + 2, y + a, w - 4 - rand(3), 1, '#85546980');
    r(x + Math.floor(w / 2), y - 1, 2, 2, red);
  }
  function blackboard() {
    r(119, 17, 86, 47, shade);
    box(117, 14, 86, 47, oak);
    box(118, 15, 84, 44, honey, '#99505a');
    r(119, 16, 82, 1, light);
    box(121, 18, 78, 38, '#326366');
    r(123, 21, 75, 34, '#417a70');
    box(115, 57, 90, 4, honey);
    r(116, 58, 88, 1, light);
    r(174, 56, 6, 1, white);
    box(183, 54, 10, 3, '#ea9c76');
    // A hand-drawn chart, observations and pinned reference sheets.
    r(129, 25, 16, 2, white);
    r(147, 25, 5, 2, white);
    r(129, 32, 1, 18, '#bde6d7');
    r(129, 49, 32, 1, '#bde6d7');
    const points = [
      [131, 46],
      [139, 40],
      [146, 42],
      [156, 32],
    ];
    points.forEach(([x, y], i) => {
      if (i) line(...points[i - 1], x, y, '#ffe389');
      r(x - 1, y - 1, 3, 3, '#ffe389');
    });
    for (let y = 25; y < 47; y += 7) {
      line(164, y, 166, y + 2, '#affeac');
      line(166, y + 2, 169, y - 2, '#affeac');
      r(172, y, 5, 1, white);
    }
    paper(181, 23, 13, 13, '#fff2a1');
    paper(178, 39, 11, 11, '#ffb1a1');
    paper(191, 36, 6, 7, white);
    star(158, 24, '#feea99');
  }
  function crt(x, y) {
    soft(x - 1, y - 1, 34, 6, shade);
    box(x + 6, y - 5, 20, 6, '#aa8dae');
    soft(x, y - 28, 32, 26, ink);
    soft(x + 1, y - 27, 30, 24, '#c3abc3');
    soft(x + 1, y - 27, 28, 22, white);
    r(x + 2, y - 6, 26, 2, '#e0c3b0');
    box(x + 3, y - 25, 24, 17, '#546ba3');
    r(x + 5, y - 23, 20, 13, '#303959');
    r(x + 6, y - 22, 18, 1, '#50487a');
    r(x + 21, y - 7, 4, 1, jade);
    for (let i = 0; i < 4; i++) r(x + 4 + i * 2, y - 7, 1, 2, oak);
    box(x + 2, y + 1, 27, 6, '#d7c1cc');
    for (let i = 0; i < 8; i++) r(x + 4 + i * 3, y + 2, 2, 2, white);
    box(x + 30, y + 2, 5, 5, white);
  }
  function flask(x, y, col) {
    box(x - 3, y - 16, 7, 4, white);
    box(x - 2, y - 13, 5, 9, '#b9ebfb');
    for (let i = 0; i < 6; i++) {
      r(x - i - 2, y - 9 + i, 5 + i * 2, 1, ink);
      r(x - i - 1, y - 9 + i, 3 + i * 2, 1, i < 2 ? '#b9ebfb' : col);
    }
    r(x - 7, y - 3, 15, 3, ink);
    r(x - 6, y - 3, 13, 2, col);
    r(x - 4, y - 5, 2, 2, white);
    r(x - 2, y - 7, 1, 2, white);
  }
  function microscope(x, y) {
    soft(x, y - 4, 26, 5, ink);
    r(x + 2, y - 3, 22, 2, '#acc4dd');
    soft(x + 9, y - 25, 15, 23, ink);
    soft(x + 9, y - 23, 12, 19, '#9f9abb');
    r(x + 10, y - 19, 7, 10, '#bde1bd');
    r(x + 7, y - 14, 6, 7, '#bde1bd');
    for (let i = 0; i < 12; i++) {
      r(x + 2 + i, y - 23 - i, 9, 6, ink);
      r(x + 3 + i, y - 22 - i, 7, 4, i > 8 ? violet : white);
    }
    box(x + 1, y - 20, 6, 5, '#566285');
    box(x, y - 12, 16, 4, '#59648b');
    box(x + 17, y - 15, 7, 7, '#7382a8');
    r(x + 19, y - 13, 3, 3, white);
    r(x + 5, y - 13, 7, 1, blue);
  }

  // Mint walls and sunlit floorboards.
  r(0, 0, 320, 192, '#bde1bd');
  for (let x = 0; x < 320; x += 16) {
    r(x, 0, 1, 78, '#aed4b0');
    r(x + 1, 0, 1, 78, '#d7ecc0');
    for (let y = 10; y < 60; y += 16) r(x + 8, y, 2, 2, '#aed4b0');
  }
  r(0, 60, 320, 20, resident === undefined ? '#78b3a5' : rug);
  r(0, 60, 320, 3, trim || jade);
  r(0, 61, 320, 1, white);
  for (let x = 0; x < 320; x += 10) r(x, 63, 1, 16, trim || jade);
  box(-1, 76, 322, 6, oak);
  r(0, 77, 320, 1, honey);
  r(0, 0, 320, 9, shade);
  box(-1, -1, 322, 7, oak);
  r(0, 1, 320, 2, honey);
  for (let y = 82; y < 192; y += 10) {
    for (let x = -rand(50); x < 320; x += 50) {
      r(x, y, 50, 10, '#d89069');
      r(x + 1, y, 49, 9, ['#f8bc79', '#fac580', '#f6b978', '#ffc880'][rand(4)]);
      r(x + 1, y, 49, 1, '#ffd991');
      for (let i = 0; i < 6; i++) r(x + rand(39), y + 2 + rand(6), 2 + rand(10), 1, '#de825636');
    }
  }
  r(0, 82, 320, 4, shade);
  windowAt(38);
  windowAt(220);
  blackboard();
  // Clock
  oval(107, 33, 8, 8, ink);
  oval(107, 33, 7, 7, oak);
  oval(107, 33, 6, 6, white);
  r(107, 28, 1, 6, ink);
  line(107, 33, 110, 35, ink);
  for (const x of [3, 286]) {
    box(x, 24, 31, 66, oak);
    box(x + 2, 26, 27, 62, '#794859');
    books(x + 4, 44, 5);
    stack(x + 6, 65, 3);
    books(x + 3, 84, 5);
    for (let y = 44; y <= 85; y += 20) {
      box(x, y, 31, 4, honey);
      r(x + 1, y + 1, 29, 1, light);
    }
  }
  plant(301, 25);
  stack(9, 24, 3);
  vine(315, 4, 10);
  vine(309, 5, 4);
  // Carpet
  for (const [a, b, col] of [
    [73, 32, shade],
    [72, 31, '#894b56'],
    [71, 30, trim || '#dc7661'],
    [68, 28, '#ffdda0'],
    [65, 26, trim || '#ca5857'],
    [63, 25, rug],
  ])
    oval(160, 134, a, b, col);
  for (let i = -4; i <= 4; i++) {
    for (const d of [-1, 1]) {
      const x = 160 + i * 13,
        y = 134 + d * Math.round(21 * Math.sqrt(1 - ((i * 13) / 63) ** 2));
      star(x, y, '#ffca85');
    }
  }
  bench(17, 72, 86);
  crt(36, 74);
  plant(91, 74);
  stack(18, 76, 3);
  bench(217, 72, 86);
  microscope(270, 74);
  flask(227, 76, '#75e4c5');
  flask(246, 76, '#cd85fa');
  for (let i = 0; i < 3; i++) {
    box(256 + 4 * i, 64, 4, 13, white);
    r(257 + 4 * i, 69, 2, 7, [red, blue, green][i]);
  }
  box(254, 71, 16, 3, oak);
  plant(7, 110, 2);
  plant(314, 109, 2);
  // Foreground shelves, open field book and coffee.
  bench(-6, 161, 85);
  stack(40, 166, 4);
  plant(15, 166, 2);
  books(0, 190, 7);
  bench(236, 161, 91);
  plant(306, 166, 2);
  stack(275, 170, 3);
  for (const x of [243, 257]) {
    box(x, 154, 15, 14, oak);
    r(x + 1, 154, 13, 12, white);
    for (let i = 0; i < 3; i++) r(x + 3, 157 + i * 3, 7 + rand(4), 1, '#b4888b');
  }
  line(260, 157, 265, 151, ink);
  line(261, 157, 266, 151, red);
  box(70, 157, 6, 6, white);
  box(61, 155, 11, 11, '#b6dadd');
  r(62, 156, 9, 2, oak);
  r(63, 159, 2, 5, white);
  plant(217, 197, 2);
  plant(99, 201, 2);
  c = canvas.getContext('2d');

  return function paint(t, bots, mail) {
    c.drawImage(bg, 0, 0);
    const working = (action) => bots.some((bot) => bot.action === action);
    if (working('search')) {
      for (let i = 0; i < 4; i++)
        r(44, 55 + i * 2, 4 + Math.floor((i * 4 + 5 * t) % 11), 1, i % 2 ? blue : '#9df5ab');
      r(58, 62, 2, 2, white);
    } else {
      r(47, 57, 9, 1, blue);
      r(51, 53, 1, 9, blue);
    }
    if (working('think') || working('finding') || working('goal')) {
      const step = Math.floor(t * 2) % 4;
      star(
        ...[
          [131, 46],
          [139, 40],
          [146, 42],
          [156, 32],
        ][step],
        white,
      );
    }
    if (working('test')) {
      for (let i = 0; i < 6; i++) {
        const rise = Math.floor((10 * t + 5 * i) % 17);
        const x = (i % 2 ? 246 : 227) + Math.round(Math.sin(i + rise / 3) * 3);
        soft(x, 58 - rise, 4, 4, i % 2 ? '#ce95fa' : '#60dfcb');
        r(x + 1, 59 - rise, 1, 1, white);
      }
    }
    for (let i = 0; i < 3; i++) {
      const step = Math.floor((t * 6 + 5 * i) % 14);
      r(65 + Math.round(2 * Math.sin(i + step / 4)), 153 - step, 2, 3, '#fffee0bf');
    }
    for (const [x, y] of [
      [27, 110],
      [286, 135],
      [121, 90],
      [196, 101],
      [86, 145],
      [238, 35],
    ]) {
      if ((t + x * 0.3) % 4 < 1) star(x, y, white);
    }
    for (const { kind, x, y, action, flip } of bots) {
      const offset = action === 'search' ? 10 : modelStations[action] ? -9 : action === 'test' ? -8 : 0;
      oval(x + offset, y, 14, 3, '#72354450');
      drawRobot(c, kind, x, y, t, action, flip);
    }
    if (mail) {
      const { x, y } = mail;
      box(x - 7, y - 5, 15, 11, white);
      line(x - 6, y - 4, x, y + 1, oak);
      line(x, y + 1, x + 6, y - 4, oak);
      r(x - 1, y, 3, 3, red);
      star(x - 12, y + 3, white);
    }
  };
}
