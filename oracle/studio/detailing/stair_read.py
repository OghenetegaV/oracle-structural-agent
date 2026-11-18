"""Oracle Studio — Reading a Staircase from the Plan

Purpose:
    Reads the staircase drawn in a stair zone of a plan: its straight flights (runs of evenly spaced tread lines),
    the turns between them (a plain landing, or winders: riser lines that fan round a corner), the turns at its foot
    and head before the floors, a newel or spine wall between flights side by side, the step numbers and the UP/DN
    note that give the direction of travel. From these it names the stair: straight, straight with a landing,
    dog-leg, half-turn round a spine wall, open-well half-turn, quarter-turn, three-flight (two quarter landings),
    three-quarter turn, each "with winders" where it has them; or spiral/helical, which BS 8110 gives no method for.

Role in Oracle:
    The first step of the staircase design: the stair design and drawing (oracle.studio.detailing.stair) work from
    what this reads. A zone it cannot read is laid out as the office's dog-leg, as before, and said so.

Dependencies:
    oracle.studio.sheet. Standard library.

Consumers:
    oracle.studio.detailing.stair, tests.

Status:
    Oracle Studio (detailing).

Migration/Notes:
    Plan-local millimetres, on the building grid (the plan's shift applied). Every riser drawn is one line: a
    tread line in a flight, a winder line at a turn. The plan of a storey often shows the flight from below past
    its cut line; read together, the parts are the whole storey's stair.
"""

from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from typing import Optional

STAIR_CLASSES = {"stair"}
MIN_LINE = 250.0                # a riser line shorter than this is a mark, not a tread
GOING_RANGE = (180.0, 400.0)    # the spacing of tread lines in a flight
MIN_FLIGHT_W = 600.0            # a flight narrower than this is not one
SPINE_MIN = 150.0               # a gap between flights at least this wide with its sides drawn is a spine wall


@dataclass
class Run:
    """A straight flight as drawn: its riser lines across the direction of travel."""
    axis: str                   # "x": travel along x (the tread lines are vertical); "y": along y
    lines: list                 # positions of the riser lines along the axis, ascending
    lo: float                   # its extent across the travel
    hi: float
    sign: int = 1               # +1: travels towards increasing axis; -1: decreasing
    numbers: dict = field(default_factory=dict)     # line position -> step number written on it

    @property
    def going(self) -> float:
        d = sorted(b - a for a, b in zip(self.lines, self.lines[1:]))
        return d[len(d) // 2] if d else 0.0

    @property
    def width(self) -> float:
        return self.hi - self.lo

    @property
    def start(self) -> float:
        return self.lines[0] if self.sign > 0 else self.lines[-1]

    @property
    def end(self) -> float:
        return self.lines[-1] if self.sign > 0 else self.lines[0]

    @property
    def risers(self) -> int:
        return len(self.lines)


@dataclass
class Turn:
    """The ground between two flights (or between a flight and its floor): a landing, or winders."""
    box: tuple                  # (x0, y0, x1, y1)
    angle: int                  # 0, 90 or 180: how far the direction of travel turns
    winders: int = 0            # winder risers in it (0: a plain landing)
    lines: list = field(default_factory=list)       # the winder lines, for the drawing
    where: str = "between"      # "between" | "foot" | "head"


@dataclass
class StairPlan:
    box: tuple
    runs: list                  # in order of travel
    turns: list                 # turns[i] between runs[i] and runs[i + 1]
    foot: Optional[Turn] = None
    head: Optional[Turn] = None
    spine: Optional[tuple] = None   # (x0, y0, x1, y1) of a spine or newel wall between flights side by side
    divider: bool = False           # a thin divider (a balustrade) between flights side by side
    well: float = 0.0               # the gap between flights side by side
    kind: str = ""
    spiral: bool = False
    numbers_max: int = 0            # the highest step number written on the plan
    direction_known: bool = False
    notes: list = field(default_factory=list)

    @property
    def risers_drawn(self) -> int:
        return (sum(r.risers for r in self.runs) + sum(t.winders for t in self.turns)
                + (self.foot.winders if self.foot else 0) + (self.head.winders if self.head else 0))

    @property
    def total_turn(self) -> int:
        return sum(t.angle for t in self.turns) + sum(t.angle for t in (self.foot, self.head) if t is not None)

    @property
    def winders(self) -> bool:
        return any(t.winders for t in self.turns + [t for t in (self.foot, self.head) if t is not None])


# --- reading ---------------------------------------------------------------------------------------------------------------

def stair_segments(sheet, plan, shift, box, grow: float = 150.0) -> list:
    """Straight segments ((x1, y1), (x2, y2)) on stair layers inside the zone, plan-local on the building grid.
    Block contents count (stairs are often blocks)."""
    sx, sy = shift
    x0, y0, x1, y1 = box[0] - grow, box[1] - grow, box[2] + grow, box[3] + grow
    out = []
    for layer, pts in sheet.linework.paths:
        if sheet.layer_class.get(layer) not in STAIR_CLASSES or len(pts) < 2:
            continue
        loc = []
        for p in pts:
            lx, ly = sheet.to_local(plan, p[0], p[1])
            loc.append((lx + sx, ly + sy))
        for a, b in zip(loc, loc[1:]):
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            if x0 <= mx <= x1 and y0 <= my <= y1 and math.hypot(b[0] - a[0], b[1] - a[1]) > 1.0:
                out.append((a, b))
    return out


def stair_texts(sheet, plan, shift, box, grow: float = 400.0) -> list:
    sx, sy = shift
    out = []
    for _layer, x, y, text, h, _r in sheet.linework.texts:
        lx, ly = sheet.to_local(plan, x, y)
        lx, ly = lx + sx, ly + sy
        if box[0] - grow <= lx <= box[2] + grow and box[1] - grow <= ly <= box[3] + grow:
            out.append((lx, ly, " ".join(text.split()), h * sheet.factor))
    return out


def read_stair(sheet, plan, shift, box) -> Optional[StairPlan]:
    """The stair in a zone, or None when no flight can be read from it."""
    return read_segments(stair_segments(sheet, plan, shift, box), stair_texts(sheet, plan, shift, box), box)


def read_segments(segs: list, texts: list, box: tuple) -> Optional[StairPlan]:
    axis_lines, diag = _sort_lines(segs)
    runs = _runs(axis_lines)
    if not runs:
        if _spiral(diag, box):
            sp = StairPlan(box, [], [], spiral=True, kind="spiral")
            sp.notes.append("A spiral or helical stair: BS 8110 gives no simplified method for it. Design it as a "
                            "space structure (or use a precast or steel spiral stair) and add its reactions to the frame.")
            return sp
        return None
    _number_lines(runs, texts)
    order = _chain(runs, box)
    if order is None:
        # flights that do not join up: the longest is the stair, the rest are reported
        main = max(runs, key=lambda r: r.risers)
        sp = StairPlan(box, [main], [])
        sp.notes.append(f"{len(runs) - 1} more flight(s) drawn in the zone do not join this one; check the plan.")
        order = [main]
        sp.runs = order
    else:
        sp = StairPlan(box, order, [])
    _direction(sp, texts)
    _turns(sp, axis_lines, diag)
    _well(sp, axis_lines)
    X0, Y0, X1, Y1 = box
    numbers = [int(t) for x, y, t, _h in texts if re.fullmatch(r"\d{1,2}", t) and 0 < int(t) <= 60
               and X0 - 150 <= x <= X1 + 150 and Y0 - 150 <= y <= Y1 + 150]
    sp.numbers_max = max(numbers) if numbers else 0
    sp.kind = _kind(sp)
    return sp


def _sort_lines(segs: list) -> tuple:
    """(axis lines {"V": [(x, ylo, yhi)], "H": [(y, xlo, xhi)]}, diagonal segments), collinear pieces joined."""
    v, h, diag = [], [], []
    seen: set = set()
    for (x1, y1), (x2, y2) in segs:
        dx, dy = abs(x2 - x1), abs(y2 - y1)
        L = math.hypot(dx, dy)
        if L < MIN_LINE:
            continue
        if dx <= 0.035 * L:
            v.append(((x1 + x2) / 2, min(y1, y2), max(y1, y2)))
        elif dy <= 0.035 * L:
            h.append(((y1 + y2) / 2, min(x1, x2), max(x1, x2)))
        else:
            a, b = sorted(((x1, y1), (x2, y2)))
            key = (round(a[0] / 25), round(a[1] / 25), round(b[0] / 25), round(b[1] / 25))
            if key not in seen:
                seen.add(key)
                diag.append((a, b))

    def join(lines):
        out = []
        for pos, lo, hi in sorted(lines):
            for k, (p, l, hh) in enumerate(out):
                if abs(p - pos) <= 15 and lo <= hh + 25 and hi >= l - 25:
                    out[k] = (p, min(l, lo), max(hh, hi))
                    break
            else:
                out.append((pos, lo, hi))
        return out
    return {"V": join(v), "H": join(h)}, diag


def _runs(axis_lines: dict) -> list:
    """Flights: lines of nearly the same extent across, at a regular spacing within the going range."""
    out = []
    for orient, lines in axis_lines.items():
        lines = [ln for ln in lines if ln[2] - ln[1] >= MIN_FLIGHT_W]
        lanes: list = []
        for ln in lines:
            for lane in lanes:
                ref = lane[0]
                if abs(ln[1] - ref[1]) <= 200 and abs(ln[2] - ref[2]) <= 200:
                    lane.append(ln)
                    break
            else:
                lanes.append([ln])
        for lane in lanes:
            lane.sort()
            run = [lane[0]]

            def close(r):
                if len(r) >= 3:
                    pos = [q[0] for q in r]
                    out.append(Run("x" if orient == "V" else "y", pos, min(q[1] for q in r), max(q[2] for q in r)))
            for ln in lane[1:]:
                gap = ln[0] - run[-1][0]
                gaps = [b[0] - a[0] for a, b in zip(run, run[1:])]
                med = sorted(gaps)[len(gaps) // 2] if gaps else gap
                if GOING_RANGE[0] <= gap <= GOING_RANGE[1] and abs(gap - med) <= 30:
                    run.append(ln)
                elif len(run) >= 2 and any(abs(gap - k * med) <= 40 for k in (2, 3)):
                    k = round(gap / med)                  # lines lost where the plan's cut line crosses the flight
                    for _i in range(1, k):
                        run.append((run[-1][0] + med, ln[1], ln[2]))
                    run.append(ln)
                elif gap < 15:
                    continue                            # the same line drawn twice
                else:
                    close(run)
                    run = [ln]
            close(run)
    return out


def _number_lines(runs: list, texts: list) -> None:
    """Step numbers written on the treads: each to the line just behind it (the riser it follows)."""
    for x, y, t, h in texts:
        if not re.fullmatch(r"\d{1,2}", t):
            continue
        n = int(t)
        for r in runs:
            along, across = (x, y) if r.axis == "x" else (y, x)
            if not (r.lo - 100 <= across <= r.hi + 100):
                continue
            near = min(r.lines, key=lambda p: abs(p - along))
            if abs(near - along) <= max(r.going, 250):
                r.numbers.setdefault(near, n)
                break


def _connect(a: Run, sa: int, b: Run, sb: int) -> Optional[tuple]:
    """How flight b (travelling sb) follows flight a (travelling sa): (turn angle, cost), or None."""
    a_end = a.lines[-1] if sa > 0 else a.lines[0]
    b_start = b.lines[0] if sb > 0 else b.lines[-1]
    if a.axis == b.axis:
        overlap = min(a.hi, b.hi) - max(a.lo, b.lo)
        if overlap >= 0.5 * min(a.width, b.width):              # in line: a landing between
            if sa != sb:
                return None
            gap = (b_start - a_end) * sa
            return (0, gap) if 0 < gap <= 3500 else None
        if overlap > -1500 and sa == -sb:                        # side by side: a half turn
            d = abs(b_start - a_end)
            return (180, d) if d <= 700 else None
        return None
    # at right angles: b's lane lies ahead of a's end, and b starts at a's side
    ahead = (b.lo - a_end) if sa > 0 else (a_end - b.hi)
    if not -150 <= ahead <= 3000:
        return None
    side = a.hi if sb > 0 else a.lo
    d = abs(b_start - side)
    return (90, ahead + d) if d <= 600 else None


def _chain(runs: list, box: tuple = None) -> Optional[list]:
    """The flights in the order of travel (with their directions), the chain that joins them all most closely. A
    half turn needs room for its landing beyond the flights' ends (most of a flight's width, up to the zone's edge)."""
    if len(runs) == 1:
        return list(runs)
    best = None
    for perm in itertools.permutations(runs):
        for signs in itertools.product((1, -1), repeat=len(perm)):
            cost = 0.0
            for (a, sa), (b, sb) in zip(zip(perm, signs), zip(perm[1:], signs[1:])):
                c = _connect(a, sa, b, sb)
                if c is None:
                    cost = None
                    break
                cost += c[1]
                if c[0] == 180 and box is not None:
                    far = (box[2] if sa > 0 else box[0]) if a.axis == "x" else (box[3] if sa > 0 else box[1])
                    room = abs(far - (a.lines[-1] if sa > 0 else a.lines[0]))
                    if room < 0.5 * min(a.width, b.width):
                        cost += 1e6                         # no room for a landing there
            if cost is not None and (best is None or cost < best[0]):
                best = (cost, perm, signs)
        if len(runs) > 5:
            break
    if best is None:
        return None
    for r, s in zip(best[1], best[2]):
        r.sign = s
    return list(best[1])


def _reverse(sp: StairPlan) -> None:
    sp.runs.reverse()
    for r in sp.runs:
        r.sign = -r.sign


def _direction(sp: StairPlan, texts: list) -> None:
    """Up the stair: by the step numbers, else by an UP (or DN) note at a flight's end; else as found."""
    nums = [(r, pos, n) for r in sp.runs for pos, n in r.numbers.items()]
    if len(nums) >= 2:
        # the numbers rise along the chain as found, or fall
        order = []
        for k, r in enumerate(sp.runs):
            for pos, n in sorted(r.numbers.items(), key=lambda q: q[0] * r.sign):
                order.append(n)
        if order and order[0] > order[-1]:
            _reverse(sp)
        sp.direction_known = True
        return
    for x, y, t, h in texts:
        word = t.upper().strip(" .")
        if word not in ("UP", "DN", "DOWN"):
            continue
        first, last = sp.runs[0], sp.runs[-1]

        def dist(r, end):
            along = r.start if end == "start" else r.end
            mid = (r.lo + r.hi) / 2
            px, py = (along, mid) if r.axis == "x" else (mid, along)
            return math.hypot(px - x, py - y)
        near_start, near_end = dist(first, "start"), dist(last, "end")
        # UP is written where the stair starts going up; DN where it starts going down
        flip = (near_end < near_start) if word == "UP" else (near_start < near_end)
        if flip:
            _reverse(sp)
        sp.direction_known = True
        return
    sp.notes.append("No step numbers or UP/DN note: the direction of travel is assumed. Check which end is the foot.")


def _region_lines(region: tuple, axis_lines: dict, diag: list, runs: list, single: bool = False) -> list:
    """Riser lines of a turn: lines inside the region (not on its edges, not a flight's), at least half a
    flight wide."""
    x0, y0, x1, y1 = region
    m = 40.0
    w = min((r.width for r in runs), default=900.0)
    found = []
    flight_pos = {(r.axis, round(p)) for r in runs for p in r.lines}
    g = 80.0

    def inside(p):
        return x0 - g <= p[0] <= x1 + g and y0 - g <= p[1] <= y1 + g
    for orient, lines in axis_lines.items():
        for pos, lo, hi in lines:
            if hi - lo < 0.45 * w:
                continue
            if orient == "V":
                mx, my, key = pos, (lo + hi) / 2, ("x", round(pos))
                ends = ((pos, lo), (pos, hi))
            else:
                mx, my, key = (lo + hi) / 2, pos, ("y", round(pos))
                ends = ((lo, pos), (hi, pos))
            if key in flight_pos:
                continue
            if x0 + m < mx < x1 - m and y0 + m < my < y1 - m and all(inside(q) for q in ends):
                found.append(ends)
    for a, b in diag:
        if math.hypot(b[0] - a[0], b[1] - a[1]) < 0.45 * w:
            continue
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        if x0 + m < mx < x1 - m and y0 + m < my < y1 - m and inside(a) and inside(b):
            found.append((a, b))
    # one line alone is a landing's edge or an arrow, not winders
    return found if single or len(found) >= 2 else []


def _turns(sp: StairPlan, axis_lines: dict, diag: list) -> None:
    X0, Y0, X1, Y1 = sp.box
    runs = sp.runs

    def rect(axis, a0, a1, c0, c1):
        a0, a1 = sorted((a0, a1))
        c0, c1 = sorted((c0, c1))
        return (a0, c0, a1, c1) if axis == "x" else (c0, a0, c1, a1)

    def edge(axis, sign):
        if axis == "x":
            return X1 if sign > 0 else X0
        return Y1 if sign > 0 else Y0
    for a, b in zip(runs, runs[1:]):
        c = _connect(a, a.sign, b, b.sign) or _connect(b, -b.sign, a, -a.sign)
        angle = c[0] if c else (0 if a.axis == b.axis and (min(a.hi, b.hi) - max(a.lo, b.lo)) > 0 else
                                90 if a.axis != b.axis else 180)
        if angle == 180:
            far = edge(a.axis, a.sign)
            near = max(a.end, b.start) if a.sign > 0 else min(a.end, b.start)
            region = rect(a.axis, near, far, min(a.lo, b.lo), max(a.hi, b.hi))
        elif angle == 0:
            region = rect(a.axis, a.end, b.start, a.lo, a.hi)
        else:
            far = b.hi if a.sign > 0 else b.lo
            region = rect(a.axis, a.end, far, a.lo, a.hi)
        lines = _region_lines(region, axis_lines, diag, runs)
        sp.turns.append(Turn(region, angle, len(lines), lines))
    # before the first flight and after the last: winders on the way to a floor. Each end takes the ground in front
    # of its own flight; the well beside it goes to the end whose winders fan into it.
    ends = []
    for end, r, where in ((runs[0].start, runs[0], "foot"), (runs[-1].end, runs[-1], "head")):
        sign = -r.sign if where == "foot" else r.sign
        far = edge(r.axis, sign)
        if abs(far - end) < 0.6 * max(r.width, 600):
            continue
        X_lo, X_hi = (X0, X1) if r.axis == "y" else (Y0, Y1)
        side = [o for o in runs if o is not r and o.axis == r.axis and (o.lo >= r.hi - 50 or o.hi <= r.lo + 50)]
        lo = X_lo if not any(o.hi <= r.lo + 50 for o in side) else r.lo
        hi = X_hi if not any(o.lo >= r.hi - 50 for o in side) else r.hi
        lane = rect(r.axis, end, far, lo, hi)
        well = None
        if side:
            o = min(side, key=lambda q: min(abs(q.lo - r.hi), abs(r.lo - q.hi)))
            w0, w1 = (r.hi, o.lo) if o.lo >= r.hi - 50 else (o.hi, r.lo)
            if w1 - w0 > 60:
                well = (rect(r.axis, end, far, w0, w1), sign, far)
        ends.append([where, r, lane, well, _region_lines(lane, axis_lines, diag, runs, single=True)])
    for e in ends:
        where, r, lane, well, lines = e
        if well is not None:
            rivals = [f for f in ends if f is not e and f[3] is not None and f[3][2] == well[2]]
            mine = sum(not _axis_aligned(q) for q in lines)
            if not rivals or mine > max(sum(not _axis_aligned(q) for q in f[4]) for f in rivals):
                lines = lines + [q for q in _region_lines(well[0], axis_lines, diag, runs, single=True) if q not in lines]
                lane = (min(lane[0], well[0][0]), min(lane[1], well[0][1]), max(lane[2], well[0][2]), max(lane[3], well[0][3]))
        if len(lines) >= 2:
            angle = 90 if any(not _axis_aligned(q) for q in lines) else 0
            t = Turn(lane, angle, len(lines), lines, where)
            if where == "foot":
                sp.foot = t
            else:
                sp.head = t


def _axis_aligned(seg) -> bool:
    (x1, y1), (x2, y2) = seg
    L = math.hypot(x2 - x1, y2 - y1)
    return abs(x2 - x1) <= 0.035 * L or abs(y2 - y1) <= 0.035 * L


def _well(sp: StairPlan, axis_lines: dict) -> None:
    """The gap between flights side by side: a thin divider, a spine (newel) wall, or an open well."""
    for a, b, t in zip(sp.runs, sp.runs[1:], sp.turns):
        if t.angle != 180:
            continue
        lo_r, hi_r = (a, b) if a.lo < b.lo else (b, a)
        gap = hi_r.lo - lo_r.hi
        sp.well = max(gap, 0.0)
        if gap < SPINE_MIN:
            sp.divider = True
            continue
        # a spine wall: its two long sides drawn, along the flights, in the gap
        orient = "V" if a.axis == "y" else "H"
        along_lo, along_hi = min(min(a.lines), min(b.lines)), max(max(a.lines), max(b.lines))
        sides = [ln for ln in axis_lines[orient] if lo_r.hi - 60 <= ln[0] <= hi_r.lo + 60 and ln[2] - ln[1] >= 600
                 and ln[1] <= along_hi + 300 and ln[2] >= along_lo - 300]
        if len({round(ln[0] / 30) for ln in sides}) >= 2:
            p0, p1 = min(ln[0] for ln in sides), max(ln[0] for ln in sides)
            if p1 - p0 < SPINE_MIN:
                sp.divider = True                       # a balustrade or a thin divider, not a wall
                continue
            # its length: where its two outermost sides (the longest line on each) run together
            s0 = max((ln for ln in sides if abs(ln[0] - p0) < 30), key=lambda ln: ln[2] - ln[1])
            s1 = max((ln for ln in sides if abs(ln[0] - p1) < 30), key=lambda ln: ln[2] - ln[1])
            l0, l1 = max(s0[1], s1[1]), min(s0[2], s1[2])
            if l1 - l0 < 300:
                continue
            sp.spine = (p0, l0, p1, l1) if orient == "V" else (l0, p0, l1, p1)


def _spiral(diag: list, box: tuple) -> bool:
    """Many lines fanning out from one centre and no straight flight: a spiral or helical stair."""
    if len(diag) < 6:
        return False
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    toward = 0
    for a, b in diag:
        da, db = math.hypot(a[0] - cx, a[1] - cy), math.hypot(b[0] - cx, b[1] - cy)
        inner, outer = (a, b) if da < db else (b, a)
        # the line points at the centre: its inner end is much nearer the centre than its outer end
        ux, uy = outer[0] - inner[0], outer[1] - inner[1]
        L = math.hypot(ux, uy) or 1.0
        rx, ry = inner[0] - cx, inner[1] - cy
        cross = abs(ux * ry - uy * rx) / L
        if cross < 0.25 * max(box[2] - box[0], box[3] - box[1]):
            toward += 1
    return toward >= 6


def _kind(sp: StairPlan) -> str:
    """The stair's name, as an engineer says it."""
    if sp.spiral:
        return "spiral"
    total = sp.total_turn
    between = [t.angle for t in sp.turns]
    w = " with winders" if sp.winders else ""
    if total == 0:
        return "straight" if len(sp.runs) == 1 else "straight with a landing" + ("s" if len(sp.runs) > 2 else "")
    if total == 90:
        return "quarter-turn" + w
    if total == 180:
        if between == [180]:
            if sp.spine is not None:
                return "half-turn round a spine wall" + w
            if sp.divider or sp.well < SPINE_MIN:
                return "dog-leg" + w
            return "open-well half-turn" + w
        if between.count(90) == 2:
            return "three-flight (two quarter landings)" + w
        return "half-turn" + w
    if total == 270:
        return "three-quarter turn" + w
    if total == 360:
        return "full-turn" + w
    return f"{len(sp.runs)}-flight" + w
