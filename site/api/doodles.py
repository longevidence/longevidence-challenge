"""Hand-drawn inline SVG: xkcd-style problem doodles and activity icons.
Same wobble as /challenge/how/how.js (seeded per drawing, so pages are stable). Styled from style.css (.dood, .ico)."""
import math
import random


def _f(v):
    return f'{v:.1f}'.rstrip('0').rstrip('.')


def _smooth(P, closed=False):
    n = len(P)
    g = (lambda i: P[i % n]) if closed else (lambda i: P[max(0, min(n - 1, i))])
    d = ''
    for i in range(n if closed else n - 1):
        p0, p1, p2, p3 = g(i - 1), g(i), g(i + 1), g(i + 2)
        d += (f'C{_f(p1[0] + (p2[0] - p0[0]) / 6)} {_f(p1[1] + (p2[1] - p0[1]) / 6)} '
              f'{_f(p2[0] - (p3[0] - p1[0]) / 6)} {_f(p2[1] - (p3[1] - p1[1]) / 6)} {_f(p2[0])} {_f(p2[1])}')
    return d


class Pen:
    def __init__(self, seed, amp=1.3):
        self.r = random.Random(seed).random
        self.amp = amp
        self.out = []

    def _jit(self, pts, amp):
        return [(x + (self.r() - .5) * amp, y + (self.r() - .5) * amp) for x, y in pts]

    def _path(self, d, cls):
        self.out.append(f'<path class="{cls}" d="{d}"/>' if cls in ('fill', 'dash') else f'<path class="{cls}" pathLength="1" d="{d}"/>')

    def poly(self, pts, cls='s', amp=None):
        """Straight segments with sharp corners; each bows and wobbles a little."""
        amp = self.amp if amp is None else amp
        J = self._jit(pts, amp)
        if len(pts) > 2 and pts[0] == pts[-1]:
            J[-1] = J[0]
        d = f'M{_f(J[0][0])} {_f(J[0][1])}'
        for (x1, y1), (x2, y2) in zip(J, J[1:]):
            ln = math.hypot(x2 - x1, y2 - y1) or 1
            n = max(2 if ln > 14 else 1, round(ln / 30))
            nx, ny, bow = -(y2 - y1) / ln, (x2 - x1) / ln, (self.r() - .5) * min(ln * .05, 6)
            P = []
            for k in range(n + 1):
                u = k / n
                o = ((self.r() - .5) * 2 * amp if k % n else 0) + math.sin(u * math.pi) * bow
                P.append((x1 + (x2 - x1) * u + nx * o, y1 + (y2 - y1) * u + ny * o))
            d += _smooth(P)
        self._path(d, cls)

    def line(self, x1, y1, x2, y2, cls='s', amp=None):
        self.poly([(x1, y1), (x2, y2)], cls, amp)

    def curve(self, pts, cls='s', amp=None):
        J = self._jit(pts, self.amp if amp is None else amp)
        self._path(f'M{_f(J[0][0])} {_f(J[0][1])}' + _smooth(J), cls)

    def oval(self, cx, cy, rx, ry, cls='s'):
        n = max(7, round((rx + ry) / 5))
        a0, amp = self.r() * 6.28, min(1.3, (rx + ry) * .06 + .15)
        P = []
        for i in range(n):
            a, w = a0 + i / n * 6.283, 1 + (self.r() - .5) * 2 * amp / ((rx + ry) / 2)
            P.append((cx + math.cos(a) * rx * w, cy + math.sin(a) * ry * w))
        self._path(f'M{_f(P[0][0])} {_f(P[0][1])}' + _smooth(P, True) + 'Z', cls)

    def box(self, x, y, w, h, cls='s'):
        self.poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)], cls)

    def arrow(self, pts, cls='s'):
        self.curve(pts, cls)
        (x1, y1), (x2, y2) = pts[-2], pts[-1]
        a = math.atan2(y2 - y1, x2 - x1)
        for s in (2.6, -2.6):
            self.line(x2, y2, x2 - 7 * math.cos(a + s / 6), y2 - 7 * math.sin(a + s / 6), cls, .4)

    def text(self, x, y, s, size=13, anchor='middle', cls='hand'):
        from html import escape
        self.out.append(f'<text class="{cls}" x="{_f(x)}" y="{_f(y)}" font-size="{size}" text-anchor="{anchor}">{escape(s)}</text>')

    def figure(self, x, base, larm, rarm, tilt=0, legs=None):
        """Stick figure standing at (x, base). Arms are lists of points from the shoulder."""
        hx = x + tilt
        self.oval(hx, base - 49, 7.5, 7.5)
        self.line(hx, base - 41, x, base - 18)
        lx = legs or ((x - 8, base), (x + 8, base))
        self.poly([lx[0], (x, base - 18), lx[1]])
        sh = (x + tilt * .6, base - 35)
        for arm in (larm, rarm):
            if arm:
                self.poly([sh] + arm)

    def svg(self, w, h, cls, label=''):
        aria = f' role="img" aria-label="{label}"' if label else ' aria-hidden="true"'
        return f'<svg class="{cls}" viewBox="0 0 {w} {h}"{aria}>{"".join(self.out)}</svg>'


def _helix(p, x0, x1, y, amp=9):
    n = 24
    a = [(x0 + (x1 - x0) * i / n, y + amp * math.sin(i / n * 2 * math.pi * 2)) for i in range(n + 1)]
    b = [(x0 + (x1 - x0) * i / n, y - amp * math.sin(i / n * 2 * math.pi * 2)) for i in range(n + 1)]
    p.curve(a, amp=.5)
    p.curve(b, amp=.5)
    for i in range(1, n, 3):
        p.line(a[i][0], a[i][1], b[i][0], b[i][1], 'thin', .3)


def _squiggle(p, x, y, w=36, cls='s'):
    p.curve([(x, y), (x + w * .2, y - 10), (x + w * .35, y + 6), (x + w * .55, y - 8), (x + w * .7, y + 7), (x + w * .85, y - 4), (x + w, y + 3)], cls)


def _hexagon(p, cx, cy, r, cls='s'):
    p.poly([(cx + r * math.cos(a * math.pi / 3), cy + r * math.sin(a * math.pi / 3)) for a in range(7)], cls, .5)


# --- one doodle per problem: 200 x 120 ------------------------------------------------------------------------------------

def _origins(p):
    p.figure(50, 112, [(36, 92)], [(70, 66), (98, 56)])
    p.line(98, 56, 132, 92, 'thin')
    p.poly([(124, 30), (124, 58)], amp=.6)
    p.poly([(140, 30), (140, 58)], amp=.6)
    p.curve([(124, 58), (106, 72), (110, 100), (132, 108), (154, 100), (158, 72), (140, 58)])
    p.curve([(112, 84), (122, 80), (132, 86), (144, 80), (155, 84)], 'thin')
    for cx, cy, r in ((128, 94, 3), (140, 96, 2.2), (136, 90, 1.6), (150, 20, 3), (158, 10, 2)):
        p.oval(cx, cy, r, r, 'thin')
    p.text(152, 46, 'come on…', 13, 'start')


def _cryo(p):
    p.figure(46, 112, [(30, 90)], [(64, 70), (80, 58)])
    p.poly([(78, 56), (82, 30), (88, 31), (84, 57)], 'thin')
    p.oval(81, 60, 5, 5)
    p.line(81, 56, 83, 40, 'k', .2)
    p.poly([(104, 34), (170, 28), (176, 96), (110, 102), (104, 34)])
    p.poly([(170, 28), (182, 20), (188, 86), (176, 96)], 'thin')
    p.poly([(104, 34), (118, 24), (182, 20)], 'thin')
    p.curve([(140, 88), (124, 72), (120, 56), (130, 50), (140, 58), (150, 50), (160, 56), (156, 72), (140, 88)])
    p.line(116, 44, 124, 40, 'thin', .4)
    p.line(116, 50, 120, 48, 'thin', .4)
    p.text(46, 34, 'see you in 2040', 13)


def _reverse(p):
    _squiggle(p, 14, 52, 50)
    p.text(39, 30, 'protein', 13)
    p.arrow([(74, 50), (100, 42), (122, 50)])
    _helix(p, 132, 190, 50)
    p.text(161, 30, 'DNA', 13)
    p.figure(100, 116, [(86, 98)], [(112, 74), (106, 64)], tilt=-2)
    p.text(130, 92, 'backwards?', 13, 'start')


def _rubisco(p):
    p.curve([(96, 98), (120, 100), (160, 100), (176, 96), (182, 88), (176, 84)])
    p.oval(136, 80, 22, 18)
    p.curve([(136, 80), (140, 76), (146, 82), (138, 90), (126, 82), (134, 68), (150, 70), (156, 84)], 'thin')
    p.line(176, 86, 180, 70, 'thin')
    p.line(181, 87, 190, 74, 'thin')
    p.text(136, 50, 'CO₂', 14)
    p.figure(46, 112, [(30, 90)], [(62, 62), (70, 54)])
    p.oval(72, 50, 6, 6, 'thin')
    p.line(72, 50, 72, 46, 'thin', .2)
    p.text(46, 34, 'any day now', 13)


def _quadruplet(p):
    for i, ch in enumerate('AUG'):
        p.text(30 + i * 15, 46, ch, 18)
    p.box(18, 28, 48, 26, 'thin')
    p.line(14, 58, 72, 24, 's')
    for i, ch in enumerate('AUGC'):
        p.text(106 + i * 15, 46, ch, 18)
    p.oval(129, 40, 38, 18)
    p.figure(150, 116, [(136, 100)], [(162, 74), (158, 62)])
    p.text(70, 100, 'one more letter', 13)


def _limb(p):
    p.oval(24, 62, 12, 8)
    p.oval(20, 59, 1.3, 1.3, 'fill')
    p.curve([(34, 57), (60, 52), (90, 54), (110, 60), (140, 64), (168, 58), (186, 50)])
    p.curve([(34, 67), (60, 70), (90, 68), (110, 64)])
    for x, d, solid in ((52, -1, True), (52, 1, True), (94, -1, True), (94, 1, False)):
        y0 = 54 if d < 0 else 69
        pts = [(x, y0), (x + 8, y0 + d * 14), (x + 14, y0 + d * 16)]
        p.poly(pts, 'thin' if solid else 'dash')
        if solid:
            for t in (-4, 0, 4):
                p.line(pts[-1][0], pts[-1][1], pts[-1][0] + 4, pts[-1][1] + d * (2 + t / 2), 'thin', .2)
    p.figure(150, 116, [(136, 98)], [(158, 80)])
    p.poly([(158, 80), (166, 96)], 'dash')
    p.text(150, 30, 'teach me', 13)


def _bacterial(p):
    p.curve([(30, 50), (60, 38), (100, 40), (114, 58), (100, 76), (60, 78), (26, 70), (20, 58), (30, 50)])
    p.curve([(22, 62), (10, 54), (4, 66), (-2, 58)], 'thin')
    for x, y, r in ((134, 40, 7), (154, 60, 7), (138, 78, 6), (172, 36, 6), (176, 82, 7)):
        _hexagon(p, x, y, r)
        p.line(x, y + r, x, y + r + 6, 'thin', .2)
    p.arrow([(108, 54), (124, 48)], 'thin')
    p.text(70, 104, 'tiny factory', 13)


def _protease(p):
    p.curve([(60, 70), (52, 50), (70, 38), (92, 46), (80, 60), (100, 70), (120, 54), (110, 36), (90, 30), (70, 26),
             (50, 34), (40, 56), (52, 82), (80, 88), (104, 86), (124, 78)])
    p.line(118, 46, 126, 54, 'k', .3)
    p.line(126, 46, 118, 54, 'k', .3)
    p.oval(150, 50, 6, 6)
    p.oval(150, 70, 6, 6)
    p.line(154, 54, 128, 66, 's', .4)
    p.line(154, 66, 128, 54, 's', .4)
    p.text(150, 100, 'only here', 13)


def _binders(p):
    p.oval(124, 62, 62, 46)
    p.oval(124, 62, 56, 40, 'thin')
    p.poly([(132, 58), (138, 66), (130, 72), (124, 64), (132, 58)], 'thin')
    p.poly([(52, 50), (78, 58)])
    p.poly([(78, 58), (86, 50)], 'thin')
    p.poly([(78, 58), (88, 62)], 'thin')
    p.arrow([(94, 60), (116, 64)], 'dash')
    p.figure(30, 116, [(16, 98)], [(44, 74), (54, 50)])
    p.text(124, 16, 'knock knock', 13)


def _ppcr(p):
    _squiggle(p, 8, 60, 28)
    p.arrow([(42, 60), (58, 60)], 'thin')
    for y in (44, 76):
        _squiggle(p, 66, y, 28)
    p.arrow([(100, 60), (116, 60)], 'thin')
    for y in (24, 48, 72, 96):
        _squiggle(p, 124, y, 28)
    p.text(178, 64, '…', 18)
    p.text(100, 116, '×2 ×2 ×2', 13)


def _five_prime(p):
    p.line(10, 70, 190, 70, 's', .5)
    for x in range(110, 190, 12):
        p.line(x, 70, x, 58, 'thin', .3)
        p.oval(x, 55, 3, 3, 'thin')
    p.oval(96, 60, 16, 14)
    p.arrow([(80, 40), (50, 40)])
    p.text(150, 96, "5′", 14)
    p.text(30, 96, "3′", 14)
    p.text(96, 24, 'the other way', 13)


def _nitrogenase(p):
    p.text(130, 76, 'N', 34)
    p.text(176, 76, 'N', 34)
    for y in (58, 64, 70):
        p.line(142, y, 164, y, 's', .4)
    p.figure(58, 112, [(70, 70), (92, 52)], [(78, 74), (92, 52)], tilt=3)
    p.line(92, 52, 118, 28, 'k')
    p.poly([(106, 16), (130, 40), (136, 34), (112, 10), (106, 16)])
    p.text(58, 34, 'a new way in', 13)


def _aging(p):
    p.figure(36, 112, [(22, 92)], [(50, 92)])
    p.figure(156, 112, [(150, 92)], [(170, 88)], tilt=8, legs=((150, 112), (162, 112)))
    p.line(172, 86, 176, 112, 's', .4)
    p.curve([(172, 86), (170, 80), (176, 80)], 's', .3)
    p.arrow([(62, 70), (96, 62), (128, 70)])
    p.arrow([(128, 92), (96, 100), (64, 92)], 'dash')
    p.text(96, 40, 'and back?', 13)


PROBLEM_ART = {'mp-01': _origins, 'mp-02': _cryo, 'mp-03': _reverse, 'mp-04': _rubisco, 'mp-05': _quadruplet, 'mp-06': _limb,
               'mp-07': _bacterial, 'mp-08': _protease, 'mp-09': _binders, 'mp-10': _ppcr, 'mp-11': _five_prime, 'mp-12': _nitrogenase,
               'aging': _aging}


def problem(pid):
    draw = PROBLEM_ART.get(pid)
    if not draw:
        return ''
    p = Pen(sum(map(ord, pid)) * 7 + 3)
    draw(p)
    return p.svg(200, 120, 'dood')


def podium():
    """Leaderboard doodle: three stick figures on a podium, the winner holding up a star."""
    p = Pen(4242)
    p.box(20, 110, 70, 50)
    p.box(90, 80, 70, 80)
    p.box(160, 125, 70, 35)
    p.text(55, 142, '2', 22)
    p.text(125, 128, '1', 26)
    p.text(195, 150, '3', 20)
    p.figure(55, 110, [(42, 94)], [(68, 94)])
    p.figure(125, 80, [(110, 48), (113, 18)], [(140, 48), (137, 18)])
    p.figure(195, 125, [(182, 109)], [(208, 109)])
    star = [(125 + math.cos(-math.pi / 2 + i * math.pi / 5) * (13 if i % 2 == 0 else 5.5),
             4 + math.sin(-math.pi / 2 + i * math.pi / 5) * (13 if i % 2 == 0 else 5.5)) for i in range(11)]
    p.poly(star, 's', .4)
    p.line(107, 0, 99, -6, 'thin', .3)
    p.line(143, 0, 151, -6, 'thin', .3)
    p.line(125, -14, 125, -22, 'thin', .3)
    return p.svg(250, 165, 'dood', 'Three people on a podium; the winner holds up a star')

# --- activity icons: 24 x 24 ----------------------------------------------------------------------------------------------

def _i_map(p):
    p.poly([(3, 6), (9, 4), (15, 6), (21, 4), (21, 18), (15, 20), (9, 18), (3, 20), (3, 6)])
    p.line(9, 4, 9, 18, 'thin', .3)
    p.line(15, 6, 15, 20, 'thin', .3)


def _i_audit(p):
    p.oval(10, 10, 6, 6)
    p.line(14.5, 14.5, 21, 21, 'k', .3)


def _i_hypothesize(p):
    p.curve([(9, 16), (6, 12), (6, 6), (12, 3), (18, 6), (18, 12), (15, 16)])
    p.line(9, 16, 15, 16, 's', .3)
    p.line(9.5, 19, 14.5, 19, 's', .3)
    p.line(11, 21.5, 13, 21.5, 's', .2)


def _i_redteam(p):
    p.oval(12, 12, 8, 8)
    p.oval(12, 12, 3, 3, 'thin')
    p.line(12, 1, 12, 7, 's', .2)
    p.line(12, 17, 12, 23, 's', .2)
    p.line(1, 12, 7, 12, 's', .2)
    p.line(17, 12, 23, 12, 's', .2)


def _i_test(p):
    p.poly([(9, 3), (9, 10), (4, 20), (20, 20), (15, 10), (15, 3)])
    p.line(7.5, 3, 16.5, 3, 's', .2)
    p.line(6.5, 15, 17.5, 15, 'thin', .3)


def _i_replicate(p):
    p.curve([(19, 9), (16, 4), (9, 4), (5, 9)])
    p.line(19, 9, 19.5, 3.5, 's', .2)
    p.line(19, 9, 14, 8, 's', .2)
    p.curve([(5, 15), (8, 20), (15, 20), (19, 15)])
    p.line(5, 15, 4.5, 20.5, 's', .2)
    p.line(5, 15, 10, 16, 's', .2)


def _i_design(p):
    p.box(3, 3, 18, 18, 'thin')
    p.poly([(7, 17), (7, 9), (12, 9), (12, 13), (17, 13), (17, 7)])


def _i_build(p):
    p.line(5, 19, 14, 10, 'k', .3)
    p.curve([(14, 10), (12, 6), (15, 3), (19, 3.5), (17, 6), (18, 8), (20.5, 7), (20, 11), (16.5, 12), (14, 10)])


def _i_scout(p):
    p.line(6, 21, 6, 3, 's', .3)
    p.poly([(6, 4), (18, 6), (13, 9), (18, 12), (6, 13)])


def _i_synthesize(p):
    p.poly([(5, 3), (15, 3), (19, 7), (19, 21), (5, 21), (5, 3)])
    for y in (9, 13, 17):
        p.line(8, y, 16, y, 'thin', .3)


def _i_review(p):
    p.curve([(2, 12), (7, 6), (17, 6), (22, 12), (17, 18), (7, 18), (2, 12)])
    p.oval(12, 12, 3, 3, 'fill')


def _i_accept(p):
    p.oval(12, 12, 9, 9, 'thin')
    p.poly([(7, 12), (11, 16), (17, 8)], 'k', .3)


def _i_revert(p):
    p.curve([(8, 8), (16, 7), (20, 12), (17, 18), (8, 18)])
    p.line(8, 8, 12, 4, 's', .2)
    p.line(8, 8, 12, 12, 's', .2)


def _i_status(p):
    p.oval(5, 12, 2.5, 2.5, 'thin')
    p.arrow([(9, 12), (14, 12), (20, 12)])


def _i_question(p):
    p.curve([(7, 8), (8, 4), (12, 3), (16, 4.5), (16.5, 8.5), (12, 11.5), (12, 15)])
    p.oval(12, 19.5, 1.4, 1.4, 'fill')


def _i_task(p):
    p.box(4, 4, 16, 16, 'thin')
    p.line(12, 8, 12, 16, 's', .3)
    p.line(8, 12, 16, 12, 's', .3)


def _i_claim(p):
    p.curve([(4, 14), (4, 9), (7, 8), (8, 12), (8, 5), (11, 4), (12, 11), (12, 4), (15, 4), (16, 11), (16, 7), (19, 7), (20, 13), (18, 20), (8, 20), (4, 14)])


def _i_person(p):
    p.oval(12, 8, 4, 4)
    p.curve([(4, 21), (6, 15), (12, 13.5), (18, 15), (20, 21)])


def _i_card(p):
    p.box(3, 5, 18, 14)
    p.line(6, 10, 14, 10, 'thin', .3)
    p.line(6, 14, 17, 14, 'thin', .3)


ICONS = {'map': _i_map, 'audit': _i_audit, 'hypothesize': _i_hypothesize, 'redteam': _i_redteam, 'test': _i_test, 'replicate': _i_replicate, 'rerun': _i_replicate,
         'design': _i_design, 'build': _i_build, 'scout': _i_scout, 'synthesize': _i_synthesize, 'review': _i_review, 'accept': _i_accept,
         'revert': _i_revert, 'status': _i_status, 'question': _i_question, 'task': _i_task, 'claim': _i_claim, 'person': _i_person, 'card': _i_card}
_ICON_CACHE = {}


def icon(name):
    if name not in _ICON_CACHE:
        p = Pen(sum(map(ord, name)) * 13 + 1, amp=.55)
        ICONS.get(name, _i_task)(p)
        _ICON_CACHE[name] = p.svg(24, 24, 'ico')
    return _ICON_CACHE[name]
