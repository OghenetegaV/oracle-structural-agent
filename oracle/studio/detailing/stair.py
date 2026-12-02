"""Oracle Studio — Staircase Design and Details

Purpose:
    Reads the staircase drawn in every stair zone of the plans (oracle.studio.detailing.stair_read): straight,
    straight with a landing, dog-leg, half-turn round a spine wall, open-well half-turn, quarter-turn, three-flight,
    three-quarter turn, any of them with winders; a zone it cannot read is laid out as the office's dog-leg. Designs
    every flight to BS 8110-1 section 3.10 in the structural scheme the engineer chooses (or the office's default):
    flights and landings spanning along the flight to the walls or beams under the landings' far edges; landings
    spanning across on their side walls, the flights between them (the going plus half the landing, at most 1 m, at
    each end); flights spanning across between walls; or steps cantilevered from a wall. Landings shared by two
    flights at right angles carry half their load to each (cl 3.10.1.3). Spiral and helical stairs are reported:
    BS 8110 gives no method for them. Draws the staircase details in the office's house style (its sample
    "staircase-reinforcement-detail-and-BBS"): for each stair type the arrangement plan and the reinforcement plan
    as drawn, a section along every flight (plain with its dimensions, and with its bars), a section across the
    flight where the flight spans across, and the type's quantity table. The rules are those of the
    staircase-detailing skill (oracle/studio/skills/staircase-detailing/SKILL.md).

Role in Oracle:
    One of Studio's detail drawings, and the staircase design on the Design step.

Dependencies:
    oracle.studio.detailing.rules, sheet, bbs, slab (bar spacing), stair_read; oracle.studio.bs8110; ezdxf (through sheet).

Consumers:
    oracle.studio.detailing.run, arrangement; oracle.studio.design; tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from ezdxf.enums import TextEntityAlignment

from ..bs8110 import area, flexure, vc_table38
from .bbs import write_csv
from .rules import Register, anchorage, up25
from .sheet import Drawing, general_notes
from .slab import choose_mesh
from .style import UNIT_WEIGHT

MAX_RISER = 175.0
GOING = (250.0, 300.0)
GAP = 100.0                     # between the two flights of the office's dog-leg
MIN_FLIGHT = 900.0
MIN_LANDING = 1000.0
STAIR_IMPOSED = 3.0             # kN/m², BS 6399-1: stairs in residential and communal buildings
BEAM = (225.0, 450.0)           # landing and floor beams, as drawn
WALL = 225.0                    # the blockwall under a landing (hollows filled with lean concrete)
WAISTS = (150, 175, 200)        # the waist is tried at these, in order
MAX_WAIST = WAISTS[-1]
MAIN_BARS = (12, 16, 20)        # the office's stair main bars
MAIN_SPACINGS = (200, 175, 150)  # and their spacings, widest first (never more than 200)
LANDING_SPAN_MAX = 1000.0       # cl 3.10.1.4: a landing spanning across carries the flight at most 1 m into it

# the structural schemes the engineer can choose for a stair
SCHEMES = {
    "along": "Flights and landings span along the flight, to the walls or beams under the landings' far edges",
    "landings_across": "Landings span across on their side walls; the flights span between them (going + ½ landing, ≤ 1 m)",
    "across": "Each flight spans across its width, between walls on both sides",
    "cantilever": "Each step cantilevers from the wall on one side",
}


def main_mesh(as_req: float, w: float) -> tuple:
    """(dia, spacing, As per m): Y12, Y16 or Y20 at 200, 175 or 150 mm, the lightest bar and widest spacing that
    give at least As,req and 0.13% bh. Where even Y20 at 150 is short, that is returned and the waist grows."""
    need = max(as_req, 0.0013 * 1000.0 * w)
    for dia in MAIN_BARS:
        for sp in MAIN_SPACINGS:
            prov = 1000.0 * area(dia) / sp
            if prov + 1e-6 >= need:
                return dia, sp, prov
    dia, sp = MAIN_BARS[-1], MAIN_SPACINGS[-1]
    return dia, sp, 1000.0 * area(dia) / sp


# --- the model: flights joined by landings ------------------------------------------------------------------------------

@dataclass
class End:
    """What is at a flight's foot or head."""
    kind: str = "floor"         # "floor" (a suspended floor, on its beam) | "ground" (the ground slab) | "landing"
    length: float = 0.0         # a landing's plan length beyond the flight's first (last) riser, to the support's far face
    share: float = 1.0          # the share of the landing's load this flight carries (½ where two flights at right
                                # angles share it, cl 3.10.1.3)
    support: str = "beam"       # under the landing's far edge: "wall" | "beam"; "landing": the landing spans across
    steps: int = 0              # winder steps formed on the landing on the way to the next flight (or the floor)
    turn: int = 0               # how far the stair turns there


@dataclass
class Flight:
    n: int                      # flight number, in the order of travel
    risers: int
    width: float
    G: float
    foot: End = field(default_factory=End)
    head: End = field(default_factory=End)
    level: float = 0.0          # mm above the stair's lower floor at the flight's foot
    # on plan, in the stair's own (u, v): u along the zone's long side
    axis: str = "u"
    sign: int = 1
    start: float = 0.0          # the first riser, along the axis
    lo: float = 0.0             # its extent across
    hi: float = 0.0
    # design
    span: str = "along"         # "along" | "across" | "cantilever"
    L: float = 0.0
    parts: list = field(default_factory=list)       # (length mm, "flight" | "landing", load per m², share)
    M: float = 0.0
    V: float = 0.0
    main: tuple = ()
    top: tuple = ()
    dist: tuple = ()
    deflection: tuple = (0.0, 0.0)
    shear: tuple = (0.0, 0.0)
    ok: bool = True

    @property
    def run(self) -> float:
        return (self.risers - 1) * self.G

    @property
    def end(self) -> float:
        return self.start + self.sign * self.run


@dataclass
class Stair:
    name: str
    H: float                                # floor to floor, mm
    long: float
    short: float
    zones: list = field(default_factory=list)       # (level name, box, grid location text)
    lower_level: float = 0.0                # m
    # layout
    n: int = 0
    n1: int = 0
    n2: int = 0
    R: float = 0.0
    G: float = 0.0
    wf: float = 0.0
    landing: float = 0.0
    run: float = 0.0
    floor_landing: float = 0.0
    pitch: float = 0.0
    kind: str = "dog-leg"
    scheme: str = "along"
    flights: list = field(default_factory=list)
    turns: list = field(default_factory=list)       # {"box", "angle", "lines", "walls"} on plan, in (u, v)
    spine: Optional[tuple] = None           # (u0, v0, u1, v1)
    divider: Optional[tuple] = None
    read: bool = False                      # read from the plan (else laid out as the office's dog-leg)
    spiral: bool = False
    landings: list = field(default_factory=list)    # landings designed on their own (spanning across)
    # design
    waist: int = 0
    L: float = 0.0
    loads: dict = field(default_factory=dict)
    M: float = 0.0
    V: float = 0.0
    main: tuple = ()
    top: tuple = ()
    dist: tuple = ()
    deflection: tuple = (0.0, 0.0)
    shear: tuple = (0.0, 0.0)
    ok: bool = True
    notes: list = field(default_factory=list)
    calc: list = field(default_factory=list)
    key: str = ""                           # where the engineer's choices for this stair are kept

    @property
    def theta(self) -> float:
        return math.atan2(self.R, self.G)


def layout(st: Stair) -> Stair:
    """The office's dog-leg in the zone (where the plan's stair could not be read): two flights side by side across
    the short side, a half landing at the far end on a 225 blockwall."""
    st.wf = (st.short - GAP) / 2.0
    st.n = int(math.ceil(st.H / MAX_RISER - 1e-9))
    st.R = st.H / st.n
    st.n1 = int(math.ceil(st.n / 2))
    st.n2 = st.n - st.n1
    st.landing = max(st.wf, MIN_LANDING)
    avail = (st.long - st.landing) / max(st.n1 - 1, 1)
    st.G = float(min(GOING[1], max(GOING[0], math.floor(avail / 5.0) * 5.0)))
    st.run = (st.n1 - 1) * st.G
    st.floor_landing = st.long - st.landing - st.run
    st.pitch = math.degrees(st.theta)
    st.kind = "dog-leg"
    st.calc.append(f"H = {st.H:.0f} mm: {st.n} risers of {st.R:.1f} mm ({st.n1} + {st.n2}), going {st.G:.0f} mm, "
                   f"pitch {st.pitch:.1f}°, 2R + G = {2 * st.R + st.G:.0f} mm")
    st.calc.append(f"Flights {st.wf:.0f} mm wide with a {GAP:.0f} mm gap; half landing {st.landing:.0f} mm; "
                   f"run {st.run:.0f} mm; floor landing {st.floor_landing:.0f} mm")
    if st.wf < MIN_FLIGHT:
        st.ok = False
        st.notes.append(f"Stair {st.name}: the zone is {st.short:.0f} mm wide, too narrow for two {MIN_FLIGHT:.0f} mm "
                        "flights. Lay this stair out by hand.")
    if st.floor_landing < 0:
        st.notes.append(f"Stair {st.name}: at a {st.G:.0f} mm going the stair is {-st.floor_landing:.0f} mm longer "
                        "than its zone on the plan. Check the architectural layout.")
    _checks(st)
    fl = max(st.floor_landing, 0.0)
    total = fl + st.run + st.landing
    foot = End("ground" if st.lower_level <= 1e-6 else "floor")
    st.flights = [
        Flight(1, st.n1, st.wf, st.G, foot, End("landing", st.landing, 1.0, "wall", 0, 180), 0.0,
               "u", 1, fl, 0.0, st.wf),
        Flight(2, st.n2, st.wf, st.G, End("landing", st.landing, 1.0, "wall", 0, 180), End("floor"), st.n1 * st.R,
               "u", -1, fl + st.run, st.wf + GAP, st.short),
    ]
    st.turns = [{"box": (fl + st.run, 0.0, total, st.short), "angle": 180, "lines": [],
                 "walls": [(total - WALL, 0.0, total, st.short)]}]
    st.divider = (fl + st.run - (st.n2 - 1) * st.G, st.wf, fl + st.run, st.wf + GAP)
    return st


def _checks(st: Stair) -> None:
    """The geometry against Approved Document K (and BS 5395): 2R + G and the pitch."""
    if not 550 <= 2 * st.R + st.G <= 700:
        st.notes.append(f"Stair {st.name}: 2R + G = {2 * st.R + st.G:.0f} mm is outside 550–700 mm.")
    if st.pitch > 42.0:
        st.notes.append(f"Stair {st.name}: the pitch of {st.pitch:.1f}° is steeper than 42°.")
    if st.R > MAX_RISER + 0.5:
        st.notes.append(f"Stair {st.name}: risers of {st.R:.0f} mm are higher than the office's {MAX_RISER:.0f} mm.")


def from_plan(st: Stair, sp, frame: tuple) -> Stair:
    """The stair as read from the plan (a stair_read.StairPlan), in the stair's own (u, v): u along the zone's long
    side. The risers drawn are kept where they suit the storey height; else they are adjusted, and said so."""
    x0, y0, x1, y1 = frame
    along_x = (x1 - x0) >= (y1 - y0)

    def uv(p):
        return (p[0] - x0, p[1] - y0) if along_x else (p[1] - y0, p[0] - x0)

    def box_uv(b):
        a, c = uv((b[0], b[1])), uv((b[2], b[3]))
        return (min(a[0], c[0]), min(a[1], c[1]), max(a[0], c[0]), max(a[1], c[1]))

    def axis_uv(ax):
        return "u" if (ax == "x") == along_x else "v"

    def off_along(ax):
        return (x0 if ax == "x" else y0)

    def off_across(ax):
        return (y0 if ax == "x" else x0)
    st.read = True
    st.kind = sp.kind
    st.spiral = sp.spiral
    st.notes += [f"Stair {st.name}: {n}" for n in sp.notes]
    if sp.spiral:
        st.ok = False
        return st
    runs = sp.runs
    drawn = sp.risers_drawn
    # the risers the storey needs: as numbered on the plan, else as drawn if they give a sensible riser
    extra_foot = 0
    if sp.numbers_max > drawn:
        low = min((n for r in runs for n in r.numbers.values()), default=1)
        extra_foot = max(low - 1, 0)
        if extra_foot:
            st.notes.append(f"Stair {st.name}: steps 1–{extra_foot} are not on this plan; they are taken to continue "
                            "the first flight in a straight line. Check the plan of the floor below.")
    counts = [r.risers for r in runs]
    counts[0] += extra_foot
    turn_steps = [t.winders for t in sp.turns]
    foot_steps = sp.foot.winders if sp.foot else 0
    head_steps = sp.head.winders if sp.head else 0
    total = sum(counts) + sum(turn_steps) + foot_steps + head_steps
    R = st.H / total if total else 0.0
    if sp.numbers_max and not 140.0 <= R <= MAX_RISER + 5.0:
        # the architect numbered the steps: the plan is right, and the storey height is the thing to check
        st.notes.append(f"Stair {st.name}: the plan numbers {total} risers; over the {st.H:.0f} mm storey in the "
                        f"design basis they are {R:.0f} mm high. Check the storey height on the Design step.")
    elif not 140.0 <= R <= MAX_RISER + 5.0:
        need = int(math.ceil(st.H / MAX_RISER - 1e-9))
        st.notes.append(f"Stair {st.name}: the plan shows {total} risers; a {st.H:.0f} mm storey needs {need} "
                        f"(risers {st.H / need:.0f} mm). The flights are adjusted to suit: check the architectural layout.")
        diff = need - total
        k = 0
        while diff and k < 200:
            i = max(range(len(counts)), key=lambda q: counts[q]) if diff < 0 else min(range(len(counts)), key=lambda q: counts[q])
            counts[i] += 1 if diff > 0 else -1
            diff += -1 if diff > 0 else 1
            k += 1
        total = need
        R = st.H / total
    st.n = total
    st.R = R
    st.G = float(sorted(r.going for r in runs)[len(runs) // 2])
    st.pitch = math.degrees(st.theta)
    st.wf = min(r.width for r in runs)
    st.n1 = counts[0]
    st.n2 = total - counts[0]
    st.run = (counts[0] - 1) * st.G
    # the flights, their ends and their landings
    flights = []
    level = foot_steps * R
    for i, (r, cnt) in enumerate(zip(runs, counts)):
        ax = axis_uv(r.axis)
        start = r.start - off_along(r.axis)
        if i == 0 and cnt != r.risers:
            start -= r.sign * (cnt - r.risers) * r.going      # the steps added go on behind the first riser drawn
        f = Flight(i + 1, cnt, r.width, r.going, axis=ax, sign=r.sign, start=start,
                   lo=r.lo - off_across(r.axis), hi=r.hi - off_across(r.axis), level=level)
        flights.append(f)
        level += cnt * R + (turn_steps[i] * R if i < len(turn_steps) else 0.0)
    for i, t in enumerate(sp.turns):
        a, b = flights[i], flights[i + 1]
        tb = box_uv(t.box)
        share = 0.5 if t.angle == 90 else 1.0
        if t.angle == 0:
            gap = abs(b.start - a.end)
            a.head = End("landing", gap / 2 + BEAM[0] / 2, 1.0, "beam", t.winders, 0)
            b.foot = End("landing", gap / 2 + BEAM[0] / 2, 1.0, "beam", t.winders, 0)
            mid = (a.end + b.start) / 2
            walls = [(mid - BEAM[0] / 2, tb[1], mid + BEAM[0] / 2, tb[3]) if a.axis == "u" else (tb[0], mid - BEAM[0] / 2, tb[2], mid + BEAM[0] / 2)]
            st.notes.append(f"Stair {st.name}: the landing between flights {a.n} and {b.n} in line is carried on a "
                            f"{BEAM[0]:.0f} × {BEAM[1]:.0f} landing beam across its middle.")
        else:
            a.head = End("landing", _beyond(a, tb, a.sign), share, "wall", t.winders, t.angle)
            b.foot = End("landing", _beyond(b, tb, -b.sign), share, "wall", t.winders, t.angle)
            walls = [_wall_strip(a, tb, a.sign), _wall_strip(b, tb, -b.sign)]
        st.turns.append({"box": tb, "angle": t.angle, "lines": [(uv(p), uv(q)) for p, q in t.lines], "walls": walls})
    first, last = flights[0], flights[-1]
    ground = st.lower_level <= 1e-6
    if sp.foot is not None:
        tb = box_uv(sp.foot.box)
        first.foot = End("landing", _beyond(first, tb, -first.sign), 1.0, "beam", foot_steps, sp.foot.angle)
        st.turns.append({"box": tb, "angle": sp.foot.angle, "lines": [(uv(p), uv(q)) for p, q in sp.foot.lines],
                         "walls": [], "floor": True})
    else:
        first.foot = End("ground" if ground else "floor")
    if sp.head is not None:
        tb = box_uv(sp.head.box)
        last.head = End("landing", _beyond(last, tb, last.sign), 1.0, "beam", head_steps, sp.head.angle)
        st.turns.append({"box": tb, "angle": sp.head.angle, "lines": [(uv(p), uv(q)) for p, q in sp.head.lines],
                         "walls": [], "floor": True})
    else:
        last.head = End("floor")
    st.flights = flights
    if sp.spine is not None:
        st.spine = box_uv(sp.spine)
    if sp.divider:
        st.divider = ()
    st.landing = max((f.head.length for f in flights if f.head.kind == "landing"), default=0.0)
    st.floor_landing = 0.0
    st.calc.append(f"Read from the plan: a {st.kind} stair, {len(flights)} flight{'s' if len(flights) != 1 else ''}"
                   + (f", {sum(turn_steps) + foot_steps + head_steps} winders" if sp.winders else "")
                   + (", round a spine wall" if st.spine else ""))
    st.calc.append(f"H = {st.H:.0f} mm: {st.n} risers of {st.R:.1f} mm ("
                   + " + ".join(str(c) for c in counts)
                   + (f" + {sum(turn_steps) + foot_steps + head_steps} winders" if sp.winders else "")
                   + f"), going {st.G:.0f} mm, pitch {st.pitch:.1f}°, 2R + G = {2 * st.R + st.G:.0f} mm")
    st.calc.append("Flights " + ", ".join(f"{f.n}: {f.risers} risers, {f.width:.0f} wide" for f in flights))
    if st.wf < MIN_FLIGHT:
        st.notes.append(f"Stair {st.name}: a flight is {st.wf:.0f} mm wide, narrower than {MIN_FLIGHT:.0f} mm.")
    for t in sp.turns + [q for q in (sp.foot, sp.head) if q is not None]:
        if t.winders and t.angle and t.winders > 3 * t.angle / 90 + 1:
            st.notes.append(f"Stair {st.name}: {t.winders} winders turn {t.angle}°: more than three to a quarter turn "
                            "makes the narrow ends of the treads too small to walk on (Approved Document K).")
    _checks(st)
    return st


def _beyond(f: Flight, tb: tuple, sign: int) -> float:
    """How far a turn's box reaches beyond a flight's end (sign: the way out of the flight)."""
    edge = f.end if sign == f.sign else f.start
    if f.axis == "u":
        far = tb[2] if sign > 0 else tb[0]
    else:
        far = tb[3] if sign > 0 else tb[1]
    return max(abs(far - edge), WALL)


def _wall_strip(f: Flight, tb: tuple, sign: int) -> tuple:
    """The wall under a landing's far edge, beyond a flight (sign: the way out of the flight), across the landing."""
    if f.axis == "u":
        far = tb[2] if sign > 0 else tb[0]
        u0, u1 = (far - WALL, far) if sign > 0 else (far, far + WALL)
        return (u0, tb[1], u1, tb[3])
    far = tb[3] if sign > 0 else tb[1]
    v0, v1 = (far - WALL, far) if sign > 0 else (far, far + WALL)
    return (tb[0], v0, tb[2], v1)


# --- design (BS 8110-1 section 3.10) --------------------------------------------------------------------------------------

def _moment(st: Stair, n_flight: float, n_land: float) -> tuple:
    """Largest moment (kNm/m) and reaction (kN/m) of the flight and landing, simply supported over L, the flight's
    load over the run and the landing's over the rest."""
    run = min(st.run, st.L)
    return _span_effects([(run, n_flight), (st.L - run, n_land)])


def _span_effects(parts: list) -> tuple:
    """Simply supported over the parts laid end to end ((length mm, load kN/m² per m width)): the largest moment
    (kNm/m) and the larger reaction (kN/m)."""
    L = sum(p[0] for p in parts) / 1000.0
    if L <= 0:
        return 0.0, 0.0
    loads, x = [], 0.0
    for length, w in parts:
        a = x
        x += length / 1000.0
        loads.append((a, x, w))
    W = sum((b - a) * w for a, b, w in loads)
    RB = sum((b - a) * w * (a + b) / 2 for a, b, w in loads) / L
    RA = W - RB
    best = 0.0
    for i in range(201):
        xx = L * i / 200
        m = RA * xx
        for a, b, w in loads:
            if xx > a:
                seg = min(xx, b) - a
                m -= w * seg * (xx - (a + seg / 2))
        best = max(best, m)
    return best, max(RA, RB)


def _loads(st: Stair, basis, w: float) -> dict:
    th = st.theta
    gk_f = basis.concrete_density * (w / math.cos(th) + st.R / 2) / 1000.0 + basis.finishes
    gk_l = basis.concrete_density * w / 1000.0 + basis.finishes
    qk = STAIR_IMPOSED
    return {"gk_flight": gk_f, "gk_landing": gk_l, "qk": qk, "n_flight": 1.4 * gk_f + 1.6 * qk,
            "n_landing": 1.4 * gk_l + 1.6 * qk}


def _end_part(e: End, nl: float, st: Stair, basis) -> tuple:
    """The length (mm) a flight's span runs beyond its first or last riser at this end, and its load (kN/m²)."""
    if e.kind != "landing":
        return BEAM[0] / 2, nl                          # to the centre of the floor beam (or the slab's bearing)
    steps = basis.concrete_density * (e.steps * st.R / 2) / 1000.0 * 1.4 if e.steps else 0.0
    if e.support == "landing":                           # the landing spans across: cl 3.10.1.4
        return min(e.length / 2, LANDING_SPAN_MAX), (nl + steps) * e.share
    half = (WALL if e.support == "wall" else BEAM[0]) / 2
    return max(e.length - half, 0.0), (nl + steps) * e.share


def _reinforce(M: float, w: float, c: float, basis, calc: list, label: str) -> tuple:
    """(mesh, d, flexure) for a moment per metre in a waist w."""
    d = w - c - 12 / 2
    f = flexure(M, 1000.0, d, basis.fcu, basis.fy)
    mesh = main_mesh(f["As"], w)
    if mesh[0] != 12:
        d = w - c - mesh[0] / 2
        f = flexure(M, 1000.0, d, basis.fcu, basis.fy)
        mesh = main_mesh(f["As"], w)
    calc.append(f"{label}d = {d:.0f} mm, K = {f['K']:.3f}, As,req = {f['As']:.0f} mm²/m -> Y{mesh[0]} at {mesh[1]} "
                f"({mesh[2]:.0f} mm²/m)")
    return mesh, d, f


def _deflect(span: float, d: float, M: float, as_req: float, mesh: tuple, basic: float, w: float, c: float, basis,
             calc: list, label: str) -> tuple:
    """Span/d against basic × the Table 3.10 factor; more steel is tried (up to 1.5 × the area needed) before a
    thicker waist. Returns (mesh, d, actual, allowed)."""
    m_bd2 = M * 1e6 / (1000.0 * d * d)

    def allowed_for(prov):
        fs = 2.0 / 3.0 * basis.fy * max(as_req, 1.0) / prov
        return basic * min(2.0, 0.55 + (477.0 - fs) / (120.0 * (0.9 + m_bd2)))
    actual, allowed = span / d, allowed_for(mesh[2])
    if actual > allowed:
        cap = 1.5 * max(as_req, 0.0013 * 1000.0 * w)
        for dd, sp in sorted(((a, b) for a in MAIN_BARS for b in MAIN_SPACINGS), key=lambda t: 1000.0 * area(t[0]) / t[1]):
            prov = 1000.0 * area(dd) / sp
            d_try = w - c - dd / 2
            if prov <= mesh[2] or prov > cap:
                continue
            if span / d_try <= allowed_for(prov):
                mesh, d = (dd, sp, prov), d_try
                actual, allowed = span / d_try, allowed_for(prov)
                calc.append(f"{label}Main bars increased to Y{dd} at {sp} to lower the service stress for deflection")
                break
    return mesh, d, actual, allowed


def _design_along(st: Stair, f: Flight, basis, w: int, ld: dict) -> list:
    """A flight spanning along its length with its landings (cl 3.10.1): simply supported between the support at
    its foot and the one at its head."""
    c = basis.cover_slab
    calc = []
    lab = f"Flight {f.n}: " if len(st.flights) > 1 else ""
    nf, nl = ld["n_flight"], ld["n_landing"]
    foot_len, foot_w = _end_part(f.foot, nl, st, basis)
    head_len, head_w = _end_part(f.head, nl, st, basis)
    f.parts = [(foot_len, "landing", foot_w), (f.run, "flight", nf), (head_len, "landing", head_w)]
    f.L = sum(p[0] for p in f.parts)
    f.M, f.V = _span_effects([(p[0], p[2]) for p in f.parts])

    def end_text(e, ln):
        if e.kind != "landing":
            return f"{ln:.0f} to the {'ground slab' if e.kind == 'ground' else 'floor beam'}"
        how = ("into the landing spanning across (½ landing, ≤ 1 m)" if e.support == "landing"
               else f"over the landing to the {'blockwall' if e.support == 'wall' else 'beam'} under its far edge")
        extra = []
        if e.share < 1:
            extra.append("½ its load: shared with the flight at right angles, cl 3.10.1.3")
        if e.steps:
            extra.append(f"{e.steps} winders formed on it")
        return f"{ln:.0f} {how}" + (f" ({'; '.join(extra)})" if extra else "")
    calc.append(f"{lab}span L = {f.L:.0f} mm: {end_text(f.foot, foot_len)}; run {f.run:.0f}; {end_text(f.head, head_len)}. "
                f"Simply supported: M = {f.M:.1f} kNm/m, V = {f.V:.1f} kN/m")
    mesh, d, fl = _reinforce(f.M, w, c, basis, calc, lab)
    as_req = fl["As"]
    factor = 1.15 if f.run >= 0.6 * f.L else 1.0      # cl 3.10.2.2
    mesh, d, actual, allowed = _deflect(f.L, d, f.M, as_req, mesh, 20.0 * factor, w, c, basis, calc, lab)
    f.deflection = (round(actual, 1), round(allowed, 1))
    calc.append(f"{lab}deflection: basic 20{' × 1.15 (the flight is 60% or more of the span, cl 3.10.2.2)' if factor > 1 else ''}, "
                f"L/d = {actual:.1f} against {allowed:.1f}")
    v = f.V * 1e3 / (1000.0 * d)
    vc = vc_table38(mesh[2], 1000.0, d, basis.fcu)
    f.shear = (round(v, 2), round(vc, 2))
    calc.append(f"{lab}shear: v = {v:.2f} against vc = {vc:.2f} N/mm² (Table 3.8)")
    f.main = mesh
    f.top = main_mesh(0.5 * mesh[2], w)
    f.dist = choose_mesh(0.0, d - mesh[0], w)
    calc.append(f"{lab}top bars at the supports, half the main steel: Y{f.top[0]} at {f.top[1]}; "
                f"distribution Y{f.dist[0]} at {f.dist[1]}")
    f.ok = fl["K"] <= 0.156 and actual <= allowed and v <= vc and mesh[2] + 1e-6 >= max(as_req, 0.0013 * 1000.0 * w)
    return calc


def _design_across(st: Stair, f: Flight, basis, w: int, ld: dict, cantilever: bool) -> list:
    """A flight spanning across its width: simply supported between walls on both sides (effective span the clear
    width + d, cl 3.4.1.2), or cantilevered from the wall on one side (the width + d/2). The waist is the depth: the
    steps' concrete is load, not strength."""
    c = basis.cover_slab
    calc = []
    lab = f"Flight {f.n}: "
    n = ld["n_flight"]
    d0 = w - c - 6
    f.L = f.width + (d0 / 2 if cantilever else d0)
    span = f.L / 1000.0
    f.M = n * span ** 2 / (2 if cantilever else 8)
    f.V = n * span * (1 if cantilever else 0.5)
    f.parts = [(f.L, "flight", n)]
    calc.append(f"{lab}spans across {'as a cantilever from the wall' if cantilever else 'between walls'}: "
                f"L = {f.L:.0f} mm, n = {n:.2f} kN/m² -> M = {f.M:.1f} kNm/m, V = {f.V:.1f} kN/m")
    mesh, d, fl = _reinforce(f.M, w, c, basis, calc, lab)
    as_req = fl["As"]
    mesh, d, actual, allowed = _deflect(f.L, d, f.M, as_req, mesh, 7.0 if cantilever else 20.0, w, c, basis, calc, lab)
    f.deflection = (round(actual, 1), round(allowed, 1))
    calc.append(f"{lab}deflection: basic {7 if cantilever else 20} ({'cantilever' if cantilever else 'simply supported'}), "
                f"L/d = {actual:.1f} against {allowed:.1f}")
    v = f.V * 1e3 / (1000.0 * d)
    vc = vc_table38(mesh[2], 1000.0, d, basis.fcu)
    f.shear = (round(v, 2), round(vc, 2))
    calc.append(f"{lab}shear: v = {v:.2f} against vc = {vc:.2f} N/mm² (Table 3.8)")
    f.main = mesh
    f.top = main_mesh(0.5 * mesh[2], w) if not cantilever else mesh
    f.dist = choose_mesh(0.0, d - mesh[0], w)
    calc.append(f"{lab}{'main bars in the top, anchored a full anchorage into the wall' if cantilever else 'main bars in the bottom; top bars half the main steel into each wall'}; "
                f"distribution along the flight Y{f.dist[0]} at {f.dist[1]}")
    f.ok = fl["K"] <= 0.156 and actual <= allowed and v <= vc
    return calc


def _design_landings(st: Stair, basis, w: int, ld: dict) -> list:
    """Landings that span across on their side walls (scheme "landings_across", and the landings of flights that
    span across or cantilever): one-way slabs over their width, carrying the flights' reactions over their depth."""
    c = basis.cover_slab
    calc = []
    st.landings = []
    for k, t in enumerate(st.turns, start=1):
        if t.get("floor"):
            continue
        u0, v0, u1, v1 = t["box"]
        meeting = [f for f in st.flights if (f.head.kind == "landing" and _touches(f, t["box"], f.sign))
                   or (f.foot.kind == "landing" and _touches(f, t["box"], -f.sign))]
        axis = meeting[0].axis if meeting else "u"
        depth = (u1 - u0) if axis == "u" else (v1 - v0)
        span_w = (v1 - v0) if axis == "u" else (u1 - u0)
        L = span_w + WALL
        reaction = sum(f.V for f in meeting if st.scheme == "landings_across") / max(depth / 1000.0, 0.3)
        n = ld["n_landing"] + reaction
        M = n * (L / 1000.0) ** 2 / 8
        mesh, d, fl = _reinforce(M, w, c, basis, calc, f"Landing {k}: ")
        dist = choose_mesh(0.0, d - mesh[0], w)
        calc.append(f"Landing {k}: spans {L:.0f} mm across on its side walls, n = {n:.2f} kN/m²"
                    + (" (with the flights' reactions)" if reaction else "") + f": M = {M:.1f} kNm/m -> Y{mesh[0]} at {mesh[1]}")
        st.landings.append({"n": k, "box": t["box"], "axis": axis, "L": L, "M": M, "main": mesh, "dist": dist,
                            "ok": fl["K"] <= 0.156})
    return calc


def _touches(f: Flight, box: tuple, sign: int) -> bool:
    edge = f.end if sign == f.sign else f.start
    u0, v0, u1, v1 = box
    if f.axis == "u":
        return u0 - 400 <= edge <= u1 + 400 and f.lo < v1 and f.hi > v0
    return v0 - 400 <= edge <= v1 + 400 and f.lo < u1 and f.hi > u0


def scheme_check(st: Stair) -> Optional[str]:
    """Why the chosen scheme does not suit this stair (None when it does)."""
    if st.scheme == "across":
        for f in st.flights:
            inner_wall = st.spine is not None
            touches = (f.lo <= 150 or (f.hi >= (st.short if f.axis == "u" else st.long) - 150))
            both = (f.lo <= 150 and f.hi >= (st.short if f.axis == "u" else st.long) - 150)
            if not (both or (inner_wall and touches)):
                return (f"flight {f.n} has no wall on both sides (a spine wall, or the stair's walls each side), so it "
                        "cannot span across")
    if st.scheme == "landings_across" and not any(f.head.kind == "landing" or f.foot.kind == "landing" for f in st.flights):
        return "the stair has no landing to span across"
    return None


def design(st: Stair, basis) -> Stair:
    """Every flight (and landing) in the stair's scheme, one waist for the stair: 150 mm, else 175, else 200."""
    from ..codes import code_of
    if code_of(basis) == "ec2":                                        # a Eurocode 2 project
        from ..ec2_stair import design as ec2_design
        return ec2_design(st, basis)
    if code_of(basis) == "aci318":                                     # an ACI 318 project
        from ..aci_stair import design as aci_design
        return aci_design(st, basis)
    if not st.flights:
        layout(st)
    if st.spiral:
        return st
    why = scheme_check(st)
    if why:
        st.notes.append(f"Stair {st.name}: the scheme chosen does not suit it ({why}); designed with the flights "
                        "spanning along instead.")
        st.scheme = "along"
    for f in st.flights:
        if st.scheme == "landings_across":
            for e in (f.foot, f.head):
                if e.kind == "landing" and e.support != "beam":
                    e.support = "landing"
        f.span = {"across": "across", "cantilever": "cantilever"}.get(st.scheme, "along")
    st.calc.append(f"Scheme: {SCHEMES.get(st.scheme, st.scheme)}.")
    if st.scheme == "cantilever":
        st.notes.append(f"Stair {st.name}: the steps cantilever from the wall, which must hold their fixing moment "
                        "(a reinforced concrete wall, or masonry with enough load on it). Check the wall.")
    waists = list(WAISTS)
    while True:
        w = waists.pop(0)
        st.waist = w
        ld = _loads(st, basis, w)
        st.loads = ld
        calc = [f"Waist {w} mm: flight gk = {ld['gk_flight']:.2f}, landing gk = {ld['gk_landing']:.2f}, "
                f"qk = {ld['qk']:.1f} kN/m² (BS 6399-1); n = 1.4gk + 1.6qk = {ld['n_flight']:.2f} / {ld['n_landing']:.2f} kN/m²"]
        for f in st.flights:
            if f.span == "along":
                calc += _design_along(st, f, basis, w, ld)
            else:
                calc += _design_across(st, f, basis, w, ld, f.span == "cantilever")
        if st.scheme != "along":
            calc += _design_landings(st, basis, w, ld)
        passes = all(f.ok for f in st.flights) and all(q["ok"] for q in st.landings)
        if passes or not waists:
            break
        st.calc.append(f"Waist {w} mm does not pass; try {waists[0]} mm")
    st.calc += calc
    gov = max(st.flights, key=lambda q: q.M)
    st.L, st.M, st.V = gov.L, gov.M, gov.V
    st.main, st.top, st.dist = gov.main, gov.top, gov.dist
    st.deflection, st.shear = gov.deflection, gov.shear
    if not passes:
        st.ok = False
        st.notes.append(f"Stair {st.name}: it does not pass at a {MAX_WAIST} mm waist. "
                        + ("Support the landings on a beam at their near edge as well to shorten the span."
                           if st.scheme == "along" else "Choose another scheme or add supports."))
    return st


def _where(g, box) -> str:
    """The grid lines that bound a stair zone each way ("15–16 / 21–20"): the line at or just outside each edge,
    so a stair over several bays is named by its whole extent, not by the bay at its middle."""
    def span(axes, lo, hi):
        if not axes:
            return "?"
        a = max((x for x in axes if x.pos <= lo + 300), key=lambda x: x.pos, default=axes[0])
        b = min((x for x in axes if x.pos >= hi - 300), key=lambda x: x.pos, default=axes[-1])
        return a.label if a is b else f"{a.label}–{b.label}"
    return f"{span(g.v, box[0], box[2])} / {span(g.h, box[1], box[3])}"


def _signature(st: Stair) -> tuple:
    """Stairs that are the same (in turn, mirror or rotation) are one type."""
    if not st.read:
        return ("zone", round(st.long / 50.0) * 50, round(st.short / 50.0) * 50, st.H)

    def kind(e):
        return "landing" if e.kind == "landing" else "floor"
    fwd = tuple((f.risers, round(f.width / 50.0), kind(f.foot), kind(f.head), f.foot.steps, f.head.steps, f.foot.turn,
                 f.head.turn) for f in st.flights)
    back = tuple((r, w, h, fo, hs, fs, ht, ft) for r, w, fo, h, fs, hs, ft, ht in reversed(fwd))
    return (st.kind.replace(" with winders", ""), st.H, round(st.G), min(fwd, back))    # read either way, it is one stair


def find_stairs(project, results: Optional[dict], basis, analysis: Optional[list] = None) -> list:
    """Every stair type: the stair in each zone on the plan under each level with a floor slab, read from the plan
    (else the office's dog-leg), grouped into types, designed in its scheme."""
    from .stair_read import read_stair
    analysis = analysis if analysis is not None else project.analysis()
    elev = []
    for k in range(len(project.levels)):
        if results and k < len(results.get("levels", [])) and results["levels"][k].get("elevation") is not None:
            elev.append(float(results["levels"][k]["elevation"]))
        else:
            elev.append((basis.storey_heights[k] if k < len(basis.storey_heights) else basis.storey_height) + (elev[-1] if elev else 0.0))
    schemes = (getattr(project, "decisions", None) or {}).get("stair_schemes", {})
    types: dict = {}
    for k, lv in enumerate(project.levels):
        if not analysis[k]["slabs"]:
            continue
        lower = elev[k - 1] if k > 0 else 0.0
        H = round((elev[k] - lower) * 1000.0)
        plan = lv.plan
        shift = project.shifts.get(plan.id, (0.0, 0.0))
        for box in project.facts(plan).stairs:
            wx, wy = box[2] - box[0], box[3] - box[1]
            long, short = max(wx, wy), min(wx, wy)
            where = _where(project.grid, box)
            st = Stair("", float(H), float(long), float(short), lower_level=lower)
            try:
                sp = read_stair(project.sheet, plan, shift, box)
            except Exception as exc:                        # noqa: BLE001 - an odd drawing falls back to the dog-leg
                sp = None
                st.notes.append(f"The stair at {where} could not be read ({exc}).")
            if sp is not None:
                from_plan(st, sp, box)
            else:
                layout(st)
                st.notes.append(f"Stair at {where}: its flights could not be read from the plan, so the office's "
                                "dog-leg is laid out in the zone. Check it against the architectural plan.")
            sig = _signature(st)
            if sig not in types:
                st.name = f"ST{len(types) + 1}"
                st.notes = [n.replace("Stair :", f"Stair {st.name}:").replace("Stair  ", f"Stair {st.name} ") for n in st.notes]
                st.key = f"{lv.ga.name}|{where}"
                st.scheme = schemes.get(st.key, "along")
                types[sig] = st
            types[sig].zones.append((lv.ga.name, box, where))
    out = []
    for st in types.values():
        if st.spiral:
            st.notes.append(f"Stair {st.name} is a spiral or helical stair: BS 8110 gives no method for it. Design it as "
                            "a space structure, or use a precast or steel spiral stair, and add its reactions to the frame.")
        elif st.wf >= MIN_FLIGHT or st.read:
            design(st, basis)
        out.append(st)
    return out


# --- the drawing: the office's house style (its sample "staircase-reinforcement-detail-and-BBS") -----------------------
#
# One A1 sheet at 1:50 (more if needed), everything drawn full size: the sheet title STAIRCASE; for each stair type
# its arrangement plan and its reinforcement plan side by side, then a section along each flight (the last flight
# first, as the office sets them out), each drawn twice (plain with its dimensions, then with its bars), a section
# across the flight where the flight spans across, and the type's "Quantity Table". A landing stands on a 225
# blockwall hollow filled with lean concrete, as the office builds it; the design treats it as a simple support.

GROUND_SLAB = 150.0             # the ground floor slab at the foot of a ground floor stair
THICKENING = (675.0, 175.0)     # the slab thickened under that foot: width, depth below the slab
EXT = 700.0                     # floors shown beyond a stair's ends, with break lines
LABEL_H = 180.0                 # plan bar labels, model mm (3.6 mm at 1:50)
MARK_H = 100.0                  # marks and section titles
TITLE_H = 150.0                 # view titles
LEVEL_H = 50.0


def _level_names(project, st):
    """("GROUND FLOOR", "1ST FLOOR"): the floors a stair type runs between, as the office writes them."""
    names = [lv.ga.name for lv in project.levels]
    upper = st.zones[0][0] if st.zones else ""
    k = names.index(upper) if upper in names else 0

    def office(name, k_):
        n = name.upper()
        for word, short in (("FIRST", "1ST"), ("SECOND", "2ND"), ("THIRD", "3RD"), ("FOURTH", "4TH"), ("FIFTH", "5TH")):
            n = n.replace(word, short)
        return n
    lower = office(names[k - 1], k - 1) if k > 0 else "GROUND FLOOR"
    return lower, office(upper, k)


def _label(n: int, bar, sp: int, layer: str) -> str:
    """The office's stair bar label: "8-T1611-200crs. (T)" (count, T or R, size, mark, spacing, layer)."""
    kind = "R" if bar.kind == "R" else "T"
    gap = " " if layer == "T&B" else ""
    return f"{n}-{kind}{bar.dia}{bar.mark}-{sp}{gap}crs. ({layer})"


def detail_stairs(project, results: dict, basis, out_dir, stairs: Optional[list] = None, number: str = "S-501") -> dict:
    stairs = stairs if stairs is not None else find_stairs(project, results, basis)
    dwg = Drawing("Staircase details", project.sheet.source.stem, number, info=getattr(project, "info", None), scale=50,
                  notes=general_notes(basis, [
                      ("Staircases designed to Eurocode 2 (EN 1992-1-1, UK NA), each in the scheme noted on its arrangement: "
                       if _ec2_stair(basis) else
                       "Staircases designed to ACI 318-19 (SI) as one-way slabs, each in the scheme noted on its arrangement: "
                       if _aci_stair(basis) else "Staircases designed to BS 8110-1 section 3.10, each in the scheme noted on its arrangement: ") +
                      "flights spanning along with their landings to the walls or beams under the landings' far "
                      "edges, unless noted otherwise. Imposed load 3.0 kN/m² (BS 6399-1"
                      + ("; to be confirmed against ASCE 7)." if _aci_stair(basis) else ").") ,
                      "Landings stand on 225 mm blockwalls, hollows filled with lean concrete, unless noted otherwise.",
                      "Winders are formed in concrete on the landing slab, cast with it.",
                      "Plans and sections are drawn full size.",
                      "At re-entrant corners the bars cross and are anchored a full tension anchorage.",
                      "Bar labels: number, T (high yield), size, mark, spacing, layer: 8-T1611-200crs. (T).",
                      "Levels are from natural ground (NGL +0.00).",
                  ]), scale_text="1:50 AT A1 (DRAWN FULL SIZE, mm)")
    notes = []
    csv_reg = Register()
    mass: dict = {}
    rebar: list = []
    first = True
    try:
        from .column import column_types
        ctypes = column_types(project, results)
    except Exception:                                   # noqa: BLE001 - the marks are a nicety
        ctypes = {}
    analysis = project.analysis()
    for n_type, st in enumerate(stairs, start=1):
        notes.extend(st.notes)
        if st.spiral or not st.flights or not st.flights[0].main or (not st.read and st.wf < MIN_FLIGHT):
            continue
        reg = Register()                                 # marks from 01 for each stair type, flight 1 first
        geoms = [_flight_geom(st, f, reg, basis) for f in st.flights]
        lands = _landing_bars(st, reg, basis)
        if first:
            _sheet_title(dwg, "STAIRCASE")
            dwg.break_row()
            first = False
        names = _level_names(project, st)
        _arrangement(dwg, project, analysis, st, n_type, names, ctypes)
        _reinforcement_plan(dwg, project, analysis, st, n_type, names, ctypes, geoms, lands)
        _quantity_table(dwg, reg, f"Quantity Table (STAIRCASE TYPE {n_type})")
        rebar += _rebar(project, results, basis, st, geoms, lands, number, n_type)
        dwg.break_row()
        for g in reversed(geoms):                        # as the office sets them out: the last flight on top
            _section(dwg, st, g, basis, reinforced=False)
            _section(dwg, st, g, basis, reinforced=True)
            if g["f"].span != "along":
                _section_across(dwg, st, g, basis)
            dwg.break_row()
        for b in reg.bars:                               # the schedule names each bar as its type's drawing does
            row = csv_reg.add(f"ST{n_type} {b.member}", b.dia, b.shape, b.dims, b.n_members, b.n_each, kind=b.kind)
            row.mark = f"ST{n_type}-{b.mark}"
        for d, kg in reg.total_mass().items():
            mass[d] = round(mass.get(d, 0.0) + kg, 1)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{number} Staircase details.dxf"
    dwg.finish(path)
    csv = write_csv(csv_reg, out_dir / f"{number} Staircase bar schedule.csv")
    return {"dxf": path, "csv": csv, "sheets": len(dwg.sheets), "bars": len(csv_reg.bars), "mass": dict(sorted(mass.items())),
            "notes": notes, "rebar": rebar, "stairs": [{"type": s.name, "kind": s.kind, "scheme": s.scheme, "count": len(s.zones),
                                        "waist": s.waist, "ok": s.ok, "at": [z[2] for z in s.zones]} for s in stairs]}


def _rebar(project, results, basis, st, geoms, lands, number, n_type) -> list:
    """A stair type's bars in 3D (detailing.rebar3d), in every zone of the type, each from its lower floor."""
    from .rebar3d import stair_sets
    names = [lv.ga.name for lv in project.levels]
    elev = [float(lv.get("elevation") or 0.0) * 1000.0 for lv in (results or {}).get("levels", [])]
    zs = []
    for level_name, _box, _where in st.zones:
        k = names.index(level_name) if level_name in names else 0
        zs.append(elev[k - 1] if 0 < k <= len(elev) else 0.0)
    return stair_sets(st, geoms, lands, zs, number, n_type, basis.cover_slab)


def _ec2_stair(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "ec2"


def _aci_stair(basis) -> bool:
    from ..codes import code_of
    return code_of(basis) == "aci318"


def _sheet_title(dwg, text: str) -> None:
    """The sheet's title in large green bold capitals across the top, as the office heads its detail sheets."""
    s = dwg.scale
    x0, _y0, x1, _y1 = dwg._area
    v = dwg.place(x1 - x0 - 1, 40.0 * 1.3 * s, dwg.scale)
    v.text(text, (x1 - x0) / 2, 40.0 * 0.15 * s, 40.0, TextEntityAlignment.BOTTOM_CENTER, "G-ANNO-TEXT", style="Arial_B",
           colour=3)


# --- a flight in section: geometry and bars, in its own mm (x along the travel from the first riser, y up from the
# --- top of the floor or landing at its foot) -------------------------------------------------------------------------

def _formed(x0: float, y0: float, x1: float, k: int, R: float, G: float) -> list:
    """The top of a landing from (x0, y0) to x1, with k winder steps formed on it at its x1 end (rising k R)."""
    if k <= 0:
        return [(x0, y0), (x1, y0)]
    gw = min(G, 0.8 * abs(x1 - x0) / k)
    xs = x1 - k * gw
    pts = [(x0, y0), (xs, y0)]
    for i in range(k):
        pts += [(xs + i * gw, y0 + (i + 1) * R), (xs + (i + 1) * gw, y0 + (i + 1) * R)]
    return pts


def _legs(pts) -> dict:
    keys = "ABCDE"
    return {keys[i]: up25(math.hypot(b[0] - a[0], b[1] - a[1])) for i, (a, b) in enumerate(zip(pts, pts[1:])) if i < 5}


def _flight_geom(st: Stair, f: Flight, reg, basis) -> dict:
    c = basis.cover_slab
    w = t = st.waist
    R, G = st.R, f.G
    th = math.atan2(R, G)
    tn, cs = math.tan(th), math.cos(th)
    n, run, Hf = f.risers, f.run, f.risers * R
    fe, he = f.foot, f.head
    Lf = fe.length if fe.kind == "landing" else 0.0
    Lh = he.length if he.kind == "landing" else 0.0
    yL = -fe.steps * R if fe.kind == "landing" else 0.0
    member = f"flight {f.n}"
    n_st = len(st.zones)
    top = _stepped(G, R, 0.0, 0.0, n)
    # the concrete
    if fe.kind == "landing":
        x_c = (yL - t + w / cs) / tn
        foot_bot = [(-Lf, yL - t), (max(x_c, -Lf), yL - t)]
        foot_top = _formed(-Lf, yL, 0.0, fe.steps, R, G)
    else:
        foot_bot, foot_top = [(0.0, -w / cs)], [(0.0, 0.0)]
    if he.kind == "landing":
        x_k = (Hf - t + w / cs) / tn
        head_bot = [(x_k, Hf - t), (run + Lh, Hf - t)]
        head_top = _formed(run, Hf, run + Lh, he.steps, R, G)
    else:
        head_bot, head_top = [(run, run * tn - w / cs)], [(run, Hf)]
    outline = foot_bot + head_bot + list(reversed(head_top))[:-1] + list(reversed(top)) + list(reversed(foot_top))[1:]
    clean = []
    for p in outline:
        if not clean or math.hypot(p[0] - clean[-1][0], p[1] - clean[-1][1]) > 0.5:
            clean.append(p)
    bars, dots = [], []
    if not f.main:
        return {"f": f, "n": f.n, "outline": clean, "H": Hf, "run": run, "Lf": Lf, "Lh": Lh, "yL": yL, "bars": [],
                "dots": [], "across": [], "soffit": ((0.0, -w / cs), (run, run * tn - w / cs)), "risers": n, "treads": n - 1,
                "y0": st.lower_level * 1000.0 + f.level}
    dm, sm = f.main[0], f.main[1]
    dt, sp_t = f.top[0], f.top[1]
    dd, sd = f.dist[0], f.dist[1]
    count = int((f.width - 2 * c) // sm) + 1
    n_top = int((f.width - 2 * c) // sp_t) + 1
    la = anchorage(dm, basis.fcu)
    la_t = anchorage(dt, basis.fcu)
    off = (w - c - dm / 2) / cs
    top_off = (c + dt / 2) / cs
    L = f.L
    across = []

    def soffit_bar(dia, dist_layer=False):
        """A bar along the bottom: from the foot's support, up the soffit, into the head's support."""
        o = (w - c - dia / 2) / cs
        pts = []
        if fe.kind == "landing":
            y_b = yL - t + c + dia / 2
            x_m = (y_b + o) / tn
            x_far = -Lf + c
            pts += [(x_far, y_b), (x_m, y_b)] if x_m > x_far + 50 else [(x_far, x_far * tn - o)]
        else:
            x_s = -BEAM[0] + c
            pts.append((x_s, x_s * tn - o))
        if he.kind == "landing":
            y_t = Hf - c - dia / 2
            x_t = (y_t + o) / tn
            x_c2 = (Hf - t + o) / tn
            rest = max(anchorage(dia, basis.fcu) - (x_t - x_c2) / cs, 12 * dia)
            rest = max(min(rest, run + Lh - c - x_t), 0.0)
            pts += [(x_t, y_t)] + ([(x_t + rest, y_t)] if rest > 1 else [])
        else:
            x_e = run + BEAM[0] - c
            pts.append((x_e, x_e * tn - o))
        return pts
    if f.span == "along":
        p1 = soffit_bar(dm)
        b1 = reg.add(member, dm, "99" if len(p1) > 2 else "00", _legs(p1), n_st, count)
        bars.append({"pts": p1, "bar": b1, "n": count, "sp": sm, "layer": "B"})
        bot_runs = [(a, b, dm / 2 + dd / 2) for a, b in zip(p1, p1[1:])]
        if he.kind == "landing":
            bot_runs = bot_runs[:-1] if len(p1) > 2 and abs(p1[-1][1] - p1[-2][1]) < 1 else bot_runs
            # the landing's bottom bars past the re-entrant kink, down the flight's top layer a full anchorage
            y_lb = Hf - t + c + dm / 2
            o_t = (c + dm / 2) / cs
            x_i = (y_lb + o_t) / tn
            x_j = x_i - la * cs
            p2 = [(run + Lh - c, y_lb), (x_i, y_lb), (x_j, x_j * tn - o_t)]
            b2 = reg.add(member, dm, "99", _legs(p2), n_st, count)
            bars.append({"pts": p2, "bar": b2, "n": count, "sp": sm, "layer": "B"})
            x_c2 = (Hf - t + off) / tn
            bot_runs.append(((max(x_c2, x_i), y_lb), (run + Lh - c, y_lb), dd))
        top_bars = []
        # top bars at the foot
        if fe.kind != "landing":
            x_s = -BEAM[0] + c
            x_f = (-(c + dt / 2) + top_off) / tn
            up = 0.15 * L / cs
            leg = max(12 * dt, 150)
            y_top = -(c + dt / 2)
            x_u = x_f + up * cs
            top_bars.append([(x_s, y_top - leg), (x_s, y_top), (x_f, y_top), (x_u, x_u * tn - top_off)])
        elif fe.support == "landing":
            yt = yL - c - dt / 2
            x_f = (yt + top_off) / tn
            top_bars.append([(max(-Lf + c, x_f - 0.15 * L), yt), (x_f, yt), (x_f + 0.15 * L, (x_f + 0.15 * L) * tn - top_off)])
        else:
            A2 = (WALL if fe.support == "wall" else BEAM[0]) - c + 0.15 * L
            yt = yL - c - dt / 2
            x0 = -Lf + c
            top_bars.append([(x0, yt - max(12 * dt, 200)), (x0, yt), (x0 + A2, yt)])
        # top bars at the head
        if he.kind != "landing":
            y_fl = Hf - c - dt / 2
            x_m = (y_fl + top_off) / tn
            x_d = x_m - 0.15 * L
            top_bars.append([(x_d, x_d * tn - top_off), (x_m, y_fl), (run + BEAM[0] + la_t, y_fl)])
        elif he.support == "landing":
            yt = Hf - c - dt / 2
            x_m = (yt + top_off) / tn
            x_d = x_m - 0.15 * L
            top_bars.append([(x_d, x_d * tn - top_off), (x_m, yt), (min(x_m + 0.15 * L, run + Lh - c), yt)])
        else:
            A4 = (WALL if he.support == "wall" else BEAM[0]) - c + 0.15 * L
            yt = Hf - c - dt / 2
            xe = run + Lh - c
            top_bars.append([(xe - A4, yt), (xe, yt), (xe, yt - max(12 * dt, 200))])
        top_runs = []
        for p in top_bars:
            shape = "11" if len(p) == 3 and (abs(p[0][0] - p[1][0]) < 1 or abs(p[1][0] - p[2][0]) < 1) and \
                (abs(p[0][1] - p[1][1]) < 1 or abs(p[1][1] - p[2][1]) < 1) else "99"
            dims = _legs(p)
            if shape == "11":                            # a straight leg and a turned-down one: A along, B down
                legs = sorted(dims.values(), reverse=True)
                dims = {"A": legs[0], "B": legs[1]}
            b = reg.add(member, dt, shape, dims, n_st, n_top)
            bars.append({"pts": p, "bar": b, "n": n_top, "sp": sp_t, "layer": "T"})
            for a, bb in zip(p, p[1:]):
                if abs(bb[0] - a[0]) > 1:
                    a2, b2_ = (a, bb) if bb[0] > a[0] else (bb, a)
                    top_runs.append((a2, b2_, -(dt / 2 + dd / 2)))
        d_bot = _dot_runs(bot_runs, sd)
        d_top = _dot_runs(top_runs, sd)
        b5 = reg.add(member, dd, "00", {"A": up25(f.width - 2 * c)}, n_st, len(d_bot))
        b6 = reg.add(member, dd, "00", {"A": up25(f.width - 2 * c)}, n_st, len(d_top))
        dots = [{"pts": d_bot, "bar": b5, "sp": sd, "layer": "B"}, {"pts": d_top, "bar": b6, "sp": sd, "layer": "T"}]
    else:
        # the flight spans across: the bars along it are the distribution bars, the main bars are across it
        cant = f.span == "cantilever"
        p_d = soffit_bar(dd)
        if cant:                                         # the distribution under the top main bars
            o = (c + dm + dd / 2) / cs
            p_d = [(p[0], p[1] + (w - 2 * c - dm - dd) / cs) for p in p_d] if p_d else p_d
        n_d = int((f.width - 2 * c) // sd) + 1
        bd_ = reg.add(member, dd, "99" if len(p_d) > 2 else "00", _legs(p_d), n_st, n_d)
        bars.append({"pts": p_d, "bar": bd_, "n": n_d, "sp": sd, "layer": "T" if cant else "B"})
        main_line = [(a, b, (-(dd / 2 + dm / 2) if cant else (dd / 2 + dm / 2))) for a, b in zip(p_d, p_d[1:])]
        d_main = _dot_runs(main_line, sm)
        if cant:
            A = up25(la + f.width - c)
            bm = reg.add(member, dm, "11", {"A": A, "B": up25(max(w - 2 * c, 12 * dm))}, n_st, len(d_main))
        else:
            bm = reg.add(member, dm, "00", {"A": up25(f.width + WALL - 2 * c)}, n_st, len(d_main))
            bt = reg.add(member, dt, "11", {"A": up25(WALL - c + 0.15 * f.L), "B": up25(max(12 * dt, 200))}, n_st,
                         2 * (int(len(d_main) * sm // sp_t) + 1))
            across.append({"bar": bt, "sp": sp_t, "layer": "T", "role": "top"})
        across.append({"bar": bm, "sp": sm, "layer": "T" if cant else "B", "role": "main"})
        dots = [{"pts": d_main, "bar": bm, "sp": sm, "layer": "T" if cant else "B"}]
    return {"f": f, "n": f.n, "outline": clean, "H": Hf, "run": run, "Lf": Lf, "Lh": Lh, "yL": yL, "bars": bars,
            "dots": dots, "across": across, "soffit": ((0.0, -w / cs), (run, run * tn - w / cs)), "risers": n,
            "treads": n - 1, "y0": st.lower_level * 1000.0 + f.level}


def _landing_bars(st: Stair, reg, basis) -> list:
    """The bars of landings designed on their own (spanning across on their side walls)."""
    c = basis.cover_slab
    out = []
    n_st = len(st.zones)
    for q in st.landings:
        u0, v0, u1, v1 = q["box"]
        dm, sm = q["main"][0], q["main"][1]
        dd, sd = q["dist"][0], q["dist"][1]
        span_u = q["axis"] != "u"                       # the landing spans across the flights' direction
        Ls = (u1 - u0) if span_u else (v1 - v0)
        depth = (v1 - v0) if span_u else (u1 - u0)
        nm = int((depth - 2 * c) // sm) + 1
        bm = reg.add(f"landing {q['n']}", dm, "00", {"A": up25(Ls + WALL - 2 * c)}, n_st, nm)
        bd = reg.add(f"landing {q['n']}", dd, "00", {"A": up25(depth - 2 * c)}, n_st, int((Ls - 2 * c) // sd) + 1)
        out.append({"q": q, "main": bm, "dist": bd, "sm": sm, "sd": sd, "nm": nm, "span_u": span_u})
    return out


def _dot_runs(runs, spacing) -> list:
    """Distribution bars seen end on: points at `spacing` along each run (a, b, offset to the left of a->b)."""
    out = []
    for a, b, off in runs:
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if L <= 0:
            continue
        ux, uy = (b[0] - a[0]) / L, (b[1] - a[1]) / L
        nx, ny = -uy, ux
        n = int((L - 50) // spacing)
        for i in range(n + 1):
            tt = min(50 + i * spacing, L)
            out.append((a[0] + ux * tt + nx * off, a[1] + uy * tt + ny * off))
    return out


# --- the plans ------------------------------------------------------------------------------------------------------------

def _zone_frame(project, analysis, st):
    """The stair's first zone in the plan: (u, v) of the stair (u along the zone's long side, v across) mapped to the
    world, and the grid lines and columns around it, in (u, v)."""
    level, box, _where_ = st.zones[0]
    x0, y0, x1, y1 = box
    along_x = (x1 - x0) >= (y1 - y0)
    g = project.grid
    if along_x:
        to_uv = lambda x, y: (x - x0, y - y0)            # noqa: E731
        u_axes = [(a.label, a.pos - x0) for a in g.v]
        v_axes = [(a.label, a.pos - y0) for a in g.h]
    else:
        to_uv = lambda x, y: (y - y0, x - x0)            # noqa: E731
        u_axes = [(a.label, a.pos - y0) for a in g.h]
        v_axes = [(a.label, a.pos - x0) for a in g.v]
    near = 1500.0
    U, V = _extent(st)
    u_axes = [(lab, p) for lab, p in u_axes if -near <= p <= U + near]
    v_axes = [(lab, p) for lab, p in v_axes if -near <= p <= V + near]
    names = [lv.ga.name for lv in project.levels]
    k = names.index(level) if level in names else 0
    cols = []
    for col in analysis[k].get("columns", []):
        n = g.parse(col["ref"])
        if n is None:
            continue
        dx, dy = col.get("offset") or (0, 0)
        u, v = to_uv(g.v[n[0]].pos + dx, g.h[n[1]].pos + dy)
        sx, sy = col.get("section") or (225, 225)
        su, sv = (sx, sy) if along_x else (sy, sx)
        if -near <= u <= U + near and -near <= v <= V + near:
            cols.append((col["ref"], u, v, su, sv))
    return u_axes, v_axes, cols


def _extent(st: Stair) -> tuple:
    """(U, V): the stair's size on plan, in (u, v)."""
    us, vs = [st.long], [st.short]
    for f in st.flights:
        a0, a1 = sorted((f.start, f.end))
        if f.axis == "u":
            us += [a1]
            vs += [f.hi]
        else:
            vs += [a1]
            us += [f.hi]
    for t in st.turns:
        us.append(t["box"][2])
        vs.append(t["box"][3])
    return max(us), max(vs)


def _hatch_wall(v, pts):
    v.pline(pts, "Beams", closed=True)
    h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": "Staircase"})
    h.set_pattern_fill("ANSI31", scale=200.0 / 50.0 * 2.0)
    h.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)


def _stair_outline(v, st, P) -> dict:
    """The stair on plan, as read (or laid out): the zone, each flight with its treads, the landings and winders, the
    walls under the landings and any spine wall hatched, in the office's colours (beams and landings yellow, treads
    orange)."""
    U, V = _extent(st)
    v.pline([P(0, 0), P(U, 0), P(U, V), P(0, V)], "Beams", closed=True)
    for f in st.flights:
        a0, a1 = sorted((f.start, f.end))
        if f.axis == "u":
            v.pline([P(a0, f.lo), P(a1, f.lo), P(a1, f.hi), P(a0, f.hi)], "S-STRS", closed=True)
            for k_ in range(1, f.risers - 1):
                x = f.start + f.sign * k_ * f.G
                v.line(P(x, f.lo), P(x, f.hi), "S-STRS")
        else:
            v.pline([P(f.lo, a0), P(f.hi, a0), P(f.hi, a1), P(f.lo, a1)], "S-STRS", closed=True)
            for k_ in range(1, f.risers - 1):
                y = f.start + f.sign * k_ * f.G
                v.line(P(f.lo, y), P(f.hi, y), "S-STRS")
    for t in st.turns:
        u0, v0, u1, v1 = t["box"]
        if u1 - u0 > 1 and v1 - v0 > 1:
            v.pline([P(u0, v0), P(u1, v0), P(u1, v1), P(u0, v1)], "Beams", closed=True)
        for a, b in t["lines"]:
            v.line(P(*a), P(*b), "S-STRS")
        for wall in t["walls"]:
            a0, b0, a1, b1 = wall
            if a1 - a0 > 1 and b1 - b0 > 1:
                _hatch_wall(v, [P(a0, b0), P(a1, b0), P(a1, b1), P(a0, b1)])
    if st.spine:
        a0, b0, a1, b1 = st.spine
        _hatch_wall(v, [P(a0, b0), P(a1, b0), P(a1, b1), P(a0, b1)])
    return {"total": U, "V": V}


def _grid_and_columns(v, st, P, u_axes, v_axes, cols, ctypes, bubbles=True):
    """Grid lines through the stair, their bubbles and the columns with their type marks."""
    r = 240.0
    U, V = _extent(st)
    if bubbles:                                          # bubbles beyond the columns on the grid's outer lines
        top = max([V] + [p for _l, p in v_axes]) + 1100
        left = min([0.0] + [p for _l, p in u_axes]) - 1100
        bottom = min([0.0] + [p for _l, p in v_axes]) - 300
        right = max([U] + [p for _l, p in u_axes]) + 300
        for lab, u in u_axes:
            v.line(P(u, bottom), P(u, top), "Axis Line(Dir 1)")
            v.circle(P(u, top + r), r, "S-GRID-IDEN", fill=False)
            v.text(lab, *P(u, top + r), 4.8, TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN", style="Arial_1", colour=1)
        for lab, vv in v_axes:
            v.line(P(left, vv), P(right, vv), "Axis Line(Dir 1)")
            v.circle(P(left - r, vv), r, "S-GRID-IDEN", fill=False)
            v.text(lab, *P(left - r, vv), 4.8, TextEntityAlignment.MIDDLE_CENTER, "S-GRID-IDEN", style="Arial_1", colour=1)
    for ref, u, vv, su, sv in cols:
        pts = [P(u - su / 2, vv - sv / 2), P(u + su / 2, vv - sv / 2), P(u + su / 2, vv + sv / 2), P(u - su / 2, vv + sv / 2)]
        v.pline(pts, "Columns", closed=True)
        h = v.d.msp.add_hatch(color=3, dxfattribs={"layer": "Columns"})
        h.paths.add_polyline_path([v.p(*q) for q in pts], is_closed=True)
        mark = ctypes.get(ref)
        if mark:
            v.text(mark, *P(u + su / 2 + 60, vv + sv / 2 + 60), 3.0, TextEntityAlignment.BOTTOM_LEFT, "0", style="Times New Roman")


def _cut_symbol(v, at, n, facing):
    """The office's section mark on plan: a circle with the section's number, a solid triangle pointing the way
    the section looks (facing: "N", "S", "E", "W")."""
    x, y = at
    r = 154.0
    v.circle((x, y), r, "0", fill=False)
    d = {"N": (0, 1), "S": (0, -1), "E": (1, 0), "W": (-1, 0)}[facing]
    tip = (x + d[0] * r * 1.45, y + d[1] * r * 1.45)
    side = (-d[1] * r, d[0] * r)
    tri = [(x + side[0], y + side[1]), tip, (x - side[0], y - side[1])]
    v.pline(tri + [tri[0]], "0")
    h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": "0"})
    h.paths.add_polyline_path([v.p(*q) for q in [tri[0], tip, (x, y)]], is_closed=True)
    v.text(str(n), x, y + r * 0.35, 2.26, TextEntityAlignment.MIDDLE_CENTER, "0", style="Times New Roman")


def _view_title(v, lines, x, y):
    for i, line in enumerate(lines):
        v.text(line, x, y - i * TITLE_H * 1.6, TITLE_H / 50.0, TextEntityAlignment.TOP_CENTER, "0", style="PDF Stylus BT")


def _plan_view(dwg, st, room_left, room_top, room_right=900.0, room_bottom=1500.0):
    U, V = _extent(st)
    Wl = room_left + U + room_right
    Hl = room_bottom + V + room_top
    v = dwg.place(Wl, Hl, 50, gap=12.0)
    P = lambda u, vv: (room_left + u, room_bottom + vv)  # noqa: E731
    return v, P, Wl


def _cut_positions(st, U, V) -> list:
    """Where each flight's section mark sits: (n, at, facing) at both ends of the flight, beyond the stair."""
    out = []
    for f in st.flights:
        across = f.lo + (0.7 if f.n % 2 else 0.3) * (f.hi - f.lo)
        if f.axis == "u":
            out += [(f.n, (-850.0, across), "S"), (f.n, (U + 500.0, across), "S")]
        else:
            out += [(f.n, (across, -500.0), "W"), (f.n, (across, V + 600.0), "W")]
    return out


def _breaks(vals, lo, hi):
    out = sorted({round(q) for q in vals if lo - 1 <= q <= hi + 1} | {round(lo), round(hi)})
    keep = []
    for q in out:
        if not keep or q - keep[-1] > 20:
            keep.append(q)
    return keep


def _arrangement(dwg, project, analysis, st, n_type, names, ctypes) -> None:
    """STAIRCASE TYPE n ARRANGEMENT: the stair on its grid, treads, landings, winders, the walls, one tread
    dimensioned, the plan dimensions, the section marks, and what kind of stair it is and how it spans."""
    u_axes, v_axes, cols = _zone_frame(project, analysis, st)
    v, P, Wl = _plan_view(dwg, st, 2400.0, 2000.0)
    o = _stair_outline(v, st, P)
    _grid_and_columns(v, st, P, u_axes, v_axes, cols, ctypes)
    U, V = o["total"], o["V"]
    # dimensions: along the top every change along u, down the left every change across
    us, vs = [], []
    for f in st.flights:
        if f.axis == "u":
            us += [f.start, f.end]
            vs += [f.lo, f.hi]
        else:
            vs += [f.start, f.end]
            us += [f.lo, f.hi]
    for t in st.turns:
        us += [t["box"][0], t["box"][2]]
        vs += [t["box"][1], t["box"][3]]
    y_d = V + 450
    marks = _breaks(us, 0.0, U)
    for a, b in zip(marks, marks[1:]):
        v.dim(P(a, y_d), P(b, y_d), 0, house="stair", layer="DIM")
    marks = _breaks(vs, 0.0, V)
    for a, b in zip(marks, marks[1:]):
        v.dim(P(-450, a), P(-450, b), 0, vertical=True, house="stair", layer="DIM")
    f = st.flights[0]
    g_ = f.G
    x1 = f.start + f.sign * g_
    x2 = f.start + f.sign * 2 * g_
    mid = f.lo + 0.55 * (f.hi - f.lo)
    if f.axis == "u":
        v.dim(P(min(x1, x2), mid), P(max(x1, x2), mid), 0, house="stair", layer="DIM")
    else:
        v.dim(P(mid, min(x1, x2)), P(mid, max(x1, x2)), 0, vertical=True, house="stair", layer="DIM")
    # the wall's note, on a leader out to the right, clear of the title
    walls = [w_ for t in st.turns for w_ in t["walls"] if w_[2] - w_[0] > 1 and w_[3] - w_[1] > 1]
    if walls:
        w0 = walls[0]
        a = P((w0[0] + w0[2]) / 2, (w0[1] + w0[3]) / 2)
        b = (P(U, 0)[0] + 450, P(0, -380)[1])
        v.line(a, b, "0")
        v.line(b, (b[0] + 2500, b[1]), "0")
        wall_txt = "DOUBLE 225mm BLOCKWALL" if any(t["angle"] == 180 for t in st.turns) else "225mm BLOCKWALL"
        v.text(wall_txt, b[0] + 60, b[1] + 40, 1.6, TextEntityAlignment.BOTTOM_LEFT, "text", style="PDF Stylus BT")
        v.text("HOLLOW  FILLED WITH LEAN CONCRETE", b[0] + 60, b[1] - 40, 1.6, TextEntityAlignment.TOP_LEFT, "text",
               style="PDF Stylus BT")
    if st.spine:
        a0, b0, a1, b1 = st.spine
        a = P((a0 + a1) / 2, (b0 + b1) / 2)
        b = (P(U, 0)[0] + 450, P(0, V)[1] + 300)
        v.line(a, b, "0")
        v.line(b, (b[0] + 1800, b[1]), "0")
        v.text("225mm SPINE WALL", b[0] + 60, b[1] + 40, 1.6, TextEntityAlignment.BOTTOM_LEFT, "text", style="PDF Stylus BT")
    for n, at, facing in _cut_positions(st, U, V):
        _cut_symbol(v, P(*at), n, facing)
    lines = [f"STAIRCASE TYPE {n_type} ARRANGEMENT", f"{names[0]} - {names[1]}", f"{len(st.zones)} NO. THUS"]
    if st.read or st.scheme != "along":
        lines.append(f"({st.kind.upper()}; {_scheme_short(st)})")
    _view_title(v, lines, P(U / 2, 0)[0], P(0, -700)[1])


def _scheme_short(st) -> str:
    return {"along": "FLIGHTS SPAN ALONG", "landings_across": "LANDINGS SPAN ACROSS", "across": "FLIGHTS SPAN ACROSS",
            "cantilever": "STEPS CANTILEVER FROM THE WALL"}.get(st.scheme, st.scheme.upper())


def _plan_sets(st, geoms, lands) -> list:
    """The bars on plan, one set per mark and flight: bars along a flight drawn along it, bars across it drawn across.
    Positions come from the sections: a flight's x is along its axis from its first riser."""
    from .slab import BarSet
    c = 25.0
    out = []
    U, V = _extent(st)
    for g in geoms:
        f = g["f"]
        limit = U if f.axis == "u" else V
        along_dir, across_dir = ("x", "y") if f.axis == "u" else ("y", "x")

        def to_a(x):
            return f.start + f.sign * x
        for b in g["bars"]:
            us = [to_a(p[0]) for p in b["pts"]]
            a, bb = max(min(us), 0.0), min(max(us), limit)
            count = b["n"]
            lo = f.lo + c + 25
            hi = lo + (count - 1) * b["sp"]
            at = f.lo + (0.35 if b["layer"] == "B" else 0.65) * (f.hi - f.lo)
            s_ = BarSet(b["layer"], along_dir, b["layer"], b["bar"].dia, b["sp"], count, b["bar"], a, bb, at, lo, hi,
                        reg={"shape": b["bar"].shape, "dims": b["bar"].dims})
            s_.stair_layer = b["layer"]
            out.append(s_)
        # bars across the flight (distribution, or the main bars of a flight spanning across): one set per mark,
        # "T&B" where the same bar is in both layers, as the office writes them
        by_mark: dict = {}
        for d in g["dots"]:
            if d["pts"]:
                by_mark.setdefault(d["bar"].mark, []).append(d)
        for mark, ds in by_mark.items():
            us = sorted(to_a(p[0]) for d in ds for p in d["pts"])
            lo, hi = us[0], us[-1]
            count = sum(len(d["pts"]) for d in ds)
            layers = {d["layer"] for d in ds}
            s_ = BarSet("B", across_dir, "B", ds[0]["bar"].dia, ds[0]["sp"], count, ds[0]["bar"], f.lo + c, f.hi - c,
                        lo + 0.45 * (hi - lo), lo, hi, reg={"shape": ds[0]["bar"].shape, "dims": ds[0]["bar"].dims})
            s_.stair_layer = "T&B" if len(layers) > 1 else next(iter(layers))
            out.append(s_)
    for q in lands:
        u0, v0, u1, v1 = q["q"]["box"]
        if q["span_u"]:
            s1 = BarSet("B", "x", "B", q["main"].dia, q["sm"], q["nm"], q["main"], u0, u1, v0 + 0.4 * (v1 - v0), v0 + c, v1 - c)
            s2 = BarSet("B", "y", "B", q["dist"].dia, q["sd"], q["dist"].n_each, q["dist"], v0 + c, v1 - c,
                        u0 + 0.4 * (u1 - u0), u0 + c, u1 - c)
        else:
            s1 = BarSet("B", "y", "B", q["main"].dia, q["sm"], q["nm"], q["main"], v0, v1, u0 + 0.4 * (u1 - u0), u0 + c, u1 - c)
            s2 = BarSet("B", "x", "B", q["dist"].dia, q["sd"], q["dist"].n_each, q["dist"], u0 + c, u1 - c,
                        v0 + 0.4 * (v1 - v0), v0 + c, v1 - c)
        for s_ in (s1, s2):
            s_.stair_layer = "B"
            out.append(s_)
    return out


def _reinforcement_plan(dwg, project, analysis, st, n_type, names, ctypes, geoms, lands) -> None:
    """DETAILS OF STAIRCASE TYPE n: the bars on plan, each set drawn once with its span line (arrows at the first and
    last bar, a dot where it crosses the bar) led out to its label: sets along u up to the top, sets along v out to
    the left, clear of one another."""
    u_axes, v_axes, cols = _zone_frame(project, analysis, st)
    v, P, Wl = _plan_view(dwg, st, 5200.0, 3700.0, room_right=2200.0, room_bottom=1300.0)
    o = _stair_outline(v, st, P)
    _grid_and_columns(v, st, P, u_axes, v_axes, cols, ctypes, bubbles=False)
    U, V = o["total"], o["V"]
    sets = _plan_sets(st, geoms, lands)
    cuts = _cut_positions(st, U, V)
    _place(sets, [p for _l, p in u_axes], [p for _l, p in v_axes],
           {"y": [at[1] for _n, at, fc in cuts if fc == "S"], "x": [at[0] for _n, at, fc in cuts if fc == "W"]})
    gap = 400.0
    top_y = V + gap + 2900.0
    left_x = -gap - 3900.0
    for s_ in sets:
        v.line(*((P(s_.a, s_.at), P(s_.b, s_.at)) if s_.dir == "x" else (P(s_.at, s_.a), P(s_.at, s_.b))), "REINFT")
        if s_.dir == "x":                                # along u: a vertical span line up to the top band
            v.line(P(s_.pos, s_.lo), P(s_.pos, top_y), "RBarSpanLines")
            for yy, sgn in ((s_.lo, 1), (s_.hi, -1)):
                _tick(v, P(s_.pos, yy), (0, sgn))
            _dot(v, P(s_.pos, s_.at))
            _mt(v, _label(s_.count, s_.bar, s_.s, s_.stair_layer), P(s_.pos, 0)[0] + 40, P(0, top_y)[1], LABEL_H, "text",
                rot=-90, attach=7)
        else:                                            # along v: a horizontal span line out to the left
            v.line(P(s_.hi, s_.pos), P(left_x, s_.pos), "RBarSpanLines")
            for xx, sgn in ((s_.lo, 1), (s_.hi, -1)):
                _tick(v, P(xx, s_.pos), (sgn, 0))
            _dot(v, P(s_.at, s_.pos))
            _mt(v, _label(s_.count, s_.bar, s_.s, s_.stair_layer), P(left_x, 0)[0], P(0, s_.pos)[1] + 40, LABEL_H, "text",
                attach=7)
    for n, at, facing in cuts:
        _cut_symbol(v, P(*at), n, facing)
    _view_title(v, [f"DETAILS OF STAIRCASE TYPE {n_type}", f"{names[0]} - {names[1]}", f"{len(st.zones)} NO. THUS"],
                P(U / 2, 0)[0], P(0, -700)[1])


def _place(sets, u_axes, v_axes, reserved=None) -> None:
    """Where each set's span line runs: along its bar, nearest its middle, at least a label's height clear of the
    other span lines in its band and of the grid axes."""
    used = {"x": list((reserved or {}).get("x", [])), "y": list((reserved or {}).get("y", []))}
    clear = LABEL_H * 2.0
    for s_ in sorted(sets, key=lambda q: (q.dir, -(q.b - q.a))):
        span = s_.b - s_.a
        step = max(span / 40.0, 20.0)
        cands = sorted((s_.a + 0.03 * span + k_ * step for k_ in range(max(int(0.94 * span / step) + 1, 0))),
                       key=lambda q: abs(q - (s_.a + s_.b) / 2)) or [(s_.a + s_.b) / 2]
        axes = u_axes if s_.dir == "x" else v_axes
        best, pos = -1.0, cands[0]
        for q in cands:
            room = min([abs(q - u) for u in used[s_.dir]] + [abs(q - a_) * 1.5 for a_ in axes] + [1e9])
            if room >= clear:
                pos = q
                break
            if room > best:
                best, pos = room, q
        used[s_.dir].append(pos)
        s_.pos = pos


def _tick(v, at, d):
    """An open arrow at the first or last bar of a spread, pointing into it, with a stop across the span line."""
    x, y = at
    ux, uy = d
    s = 75.0
    v.line((x - uy * s * 0.6, y - ux * s * 0.6), (x + uy * s * 0.6, y + ux * s * 0.6), "RBarSpanLines")
    for side in (-1, 1):
        v.line((x, y), (x + ux * s - uy * side * s * 0.35, y + uy * s - ux * side * s * 0.35), "RBarSpanLines")


def _dot(v, at):
    h = v.d.msp.add_hatch(color=7, dxfattribs={"layer": "RBar_TOP"})
    h.paths.add_edge_path().add_arc(v.p(*at), 35.0, 0, 360)


def _mt(v, text, x, y, h, layer, rot=0.0, attach=7, style="Standard"):
    m = v.d.msp.add_mtext(text, dxfattribs={"layer": layer, "char_height": h, "attachment_point": attach, "style": style,
                                            "rotation": rot})
    m.set_location(v.p(x, y))


# --- the sections -----------------------------------------------------------------------------------------------------------

def _section(dwg, st, g, basis, reinforced: bool) -> None:
    """SECTION n-n (FLIGHT n), as the office draws them with a landing on the left: the concrete, the wall or beam
    under each landing (a wall hatched, broken off), the floor at a floor end; plain with every dimension, or with the
    bars (red), the bars across seen end on (red dots, marked) and each bar's mark on a leader."""
    f = g["f"]
    n, H, run, Lf, Lh, yL = g["n"], g["H"], g["run"], g["Lf"], g["Lh"], g["yL"]
    t = st.waist
    bw, bd = BEAM
    mirror = -1.0 if (f.head.kind == "landing" and f.foot.kind != "landing") else 1.0
    # everything drawn, to size the view
    xs = [q[0] for q in g["outline"]]
    ys = [q[1] for q in g["outline"]]
    if f.foot.kind != "landing":
        xs.append(-(bw + EXT))
        ys.append(-(THICKENING[1] + GROUND_SLAB) if f.foot.kind == "ground" else -bd)
    else:
        ys.append(yL - t - 700)
    if f.head.kind != "landing":
        xs.append(run + bw + EXT)
        ys.append(H - bd)
    else:
        ys.append(H - t - 700)
    xm = [mirror * x for x in xs]
    x_lo, x_hi = min(xm), max(xm)
    y_lo, y_hi = min(ys) - 100, max(ys)
    left, right = 2700.0, 1300.0
    bottom, top_room = 800.0, 1100.0
    W = left + (x_hi - x_lo) + right
    Hh = bottom + (y_hi - y_lo) + top_room
    v = dwg.place(W, Hh, 50, gap=10.0)

    def T(x, y):
        return (left + (mirror * x - x_lo), bottom + (y - y_lo))
    v.pline([T(*q) for q in g["outline"]], "0", closed=True)
    notes_at = []

    def support(end, x_edge, y_top, outward):
        """Under a landing's far edge (x_edge, outward: the way out of the landing): a wall or a beam, or a break where
        the landing spans across."""
        if end.support == "wall":
            x0, x1 = sorted((x_edge, x_edge - outward * WALL))
            wall = [T(x0, y_top - t), T(x1, y_top - t), T(x1, y_top - t - 700), T(x0, y_top - t - 700)]
            v.pline([wall[3], wall[0], wall[1], wall[2]], "0")
            h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": "2d tarama cephe"})
            h.set_pattern_fill("ANSI31", scale=4.0)
            h.paths.add_polyline_path([v.p(*q) for q in wall], is_closed=True)
            _zigzag(v, wall[3], wall[2])
            notes_at.append(("wall", T((x0 + x1) / 2, y_top - t - 550)))
        elif end.support == "beam":
            x0, x1 = sorted((x_edge, x_edge - outward * bw))
            v.pline([T(x0, y_top - t), T(x0, y_top - bd), T(x1, y_top - bd), T(x1, y_top - t)], "0")
        else:
            _break_end(v, T(x_edge, y_top), T(x_edge, y_top - t))
            notes_at.append(("across", T(x_edge, y_top - t - 250)))
    # the foot
    if f.foot.kind == "landing":
        support(f.foot, -Lf, yL, -1)
    else:
        foot = g["outline"][0][1]
        end = -(bw + EXT)
        v.pline([T(0, 0), T(end, 0)], "0")
        if f.foot.kind == "ground":                       # the ground slab, thickened under the foot, on the earth
            slab, (tw, td) = GROUND_SLAB, THICKENING
            v.pline([T(0, foot), T(0, -slab - td), T(-tw, -slab - td), T(-tw, -slab), T(end, -slab)], "0")
            _break_end(v, T(end, 0), T(end, -slab))
            _ground_line(v, T(-tw, -slab - td), T(0, -slab - td))
        else:                                            # the floor beam and its slab
            v.pline([T(0, foot), T(0, -bd), T(-bw, -bd), T(-bw, -150), T(end, -150)], "0")
            _break_end(v, T(end, 0), T(end, -150))
    # the head
    if f.head.kind == "landing":
        support(f.head, run + Lh, H, 1)
    else:
        v.pline([T(run, H), T(run + bw + EXT, H)], "0")
        v.pline([T(run, run * math.tan(math.atan2(st.R, f.G)) - t / math.cos(math.atan2(st.R, f.G))), T(run, H - bd),
                 T(run + bw, H - bd), T(run + bw, H - 150), T(run + bw + EXT, H - 150)], "0")
        _break_end(v, T(run + bw + EXT, H), T(run + bw + EXT, H - 150))
    # levels
    y0 = g["y0"] + getattr(basis, "ground_above_ngl", 0.0) * 1000.0
    lo_txt, hi_txt = f"{(y0 + yL) / 1000:+.3f}", f"{(y0 + H) / 1000:+.3f}"
    _level_mark(v, T(-Lf + 120 if f.foot.kind == "landing" else -(bw + 350), yL), lo_txt)
    _level_mark(v, T(run + Lh - 120 if f.head.kind == "landing" else run + bw + 200, H), hi_txt)
    # the waist, on a leader
    (sa, sb) = g["soffit"]
    mid = (sa[0] * 0.45 + sb[0] * 0.55, sa[1] * 0.45 + sb[1] * 0.55)
    pm = T(*mid)
    shelf = (pm[0] - 350, pm[1] - 1050)
    v.line(pm, shelf, "0")
    v.line(shelf, (shelf[0] - 1000, shelf[1]), "0")
    v.text(f"{st.waist}mm", shelf[0] - 50, shelf[1] + 180, 2.5, TextEntityAlignment.BOTTOM_RIGHT, "0", style="DIMENSION", colour=8)
    v.text("WaisT", shelf[0] - 50, shelf[1] + 20, 2.5, TextEntityAlignment.BOTTOM_RIGHT, "0", style="DIMENSION", colour=8)
    _aligned(v, T(*sa), T(*sb), 250)                     # the slope, dimensioned along the soffit
    for what, at in notes_at:
        shelf = (at[0] - 250, at[1] - 350)
        v.line(at, shelf, "0")
        v.line(shelf, (shelf[0] - 2150, shelf[1]), "0")
        if what == "wall":
            v.text("225mm BLOCKWALL HOLLOW", shelf[0] - 30, shelf[1] + 30, 1.6, TextEntityAlignment.BOTTOM_RIGHT, "text", style="PDF Stylus BT")
            v.text("FILLED WITH LEAN CONCRETE", shelf[0] - 30, shelf[1] - 30, 1.6, TextEntityAlignment.TOP_RIGHT, "text", style="PDF Stylus BT")
        else:
            v.text("LANDING SPANS ACROSS", shelf[0] - 30, shelf[1] + 30, 1.6, TextEntityAlignment.BOTTOM_RIGHT, "text", style="PDF Stylus BT")
            v.text("(SEE PLAN)", shelf[0] - 30, shelf[1] - 30, 1.6, TextEntityAlignment.TOP_RIGHT, "text", style="PDF Stylus BT")
    if f.foot.steps or f.head.steps:
        x_w = (-Lf / 2) if f.foot.steps else (run + Lh / 2)
        y_w = (yL + 0) / 2 if f.foot.steps else H + f.head.steps * st.R / 2
        at = T(x_w, y_w)
        v.text("WINDERS FORMED ON THE LANDING", at[0], at[1] + 600, 1.6, TextEntityAlignment.BOTTOM_CENTER, "text", style="PDF Stylus BT")
    if not reinforced:
        _section_dims(v, st, g, T)
    else:
        _section_bars(v, st, g, T)
    # the title: a circle at its start, underlined twice (black over red)
    title = f"SECTION {n}-{n} (FLIGHT {n})"
    tx, ty = left + 200, 350.0
    v.circle((tx, ty), 64.0, "0", fill=False)
    v.text(title, tx + 130, ty + 60, 2.0, TextEntityAlignment.BOTTOM_LEFT, "0", style="PDF Stylus BT")
    tl = len(title) * 100 * 0.72
    v.line((tx + 64, ty + 15), (tx + 130 + tl, ty + 15), "REINFT")
    v.line((tx + 64, ty - 15), (tx + 130 + tl, ty - 15), "0")


def _section_dims(v, st, g, T):
    """The plain section's dimensions, as the office gives them: the treads and risers as "No Equal" counts, one
    tread and one riser, the landings, the waist at a landing's edge, the floor's thickening."""
    f = g["f"]
    H, run, Lf, Lh, yL = g["H"], g["run"], g["Lf"], g["Lh"], g["yL"]
    G, R = f.G, st.R
    t = st.waist
    y_d = H + 450 + f.head.steps * R
    v.dim(T(0.0, y_d), T(run, y_d), 0, text=f"{g['treads']} No Equal Threads @\\P{G:.0f}mm", house="stair", layer="DIM")
    if Lf:
        v.dim(T(-Lf, y_d), T(0.0, y_d), 0, house="stair", layer="DIM")
    if Lh:
        v.dim(T(run, y_d), T(run + Lh, y_d), 0, house="stair", layer="DIM")
    else:
        v.dim(T(run, y_d), T(run + BEAM[0], y_d), 0, house="stair", layer="DIM")
    x_r = -(Lf + 700) if Lf else -(225 + EXT + 550)
    v.dim(T(x_r, 0), T(x_r, H), 0, vertical=True, text=f"{g['risers']} No Equal Risers @\\P{R:.0f}mm", house="stair",
          layer="DIM")
    k = max(g["treads"] // 3, 1)
    v.dim(T((k - 1) * G + 0.0, k * R + 60), T(k * G, k * R + 60), 0, house="stair", layer="DIM")
    v.dim(T(k * G + 60, (k - 1) * R), T(k * G + 60, k * R), 0, vertical=True, house="stair", layer="DIM")
    if Lh:
        v.dim(T(run + Lh + 250, H - t), T(run + Lh + 250, H), 0, vertical=True, house="stair", layer="DIM")
    if Lf:
        v.dim(T(-Lf - 250, yL - t), T(-Lf - 250, yL), 0, vertical=True, house="stair", layer="DIM")
    if f.foot.kind == "ground":
        tw, td = THICKENING
        v.dim(T(-tw, -GROUND_SLAB - td - 250), T(0, -GROUND_SLAB - td - 250), 0, house="stair", layer="DIM")
        v.dim(T(-tw - 200, -GROUND_SLAB), T(-tw - 200, -GROUND_SLAB - td), 0, vertical=True, house="stair", layer="DIM")


def _section_bars(v, st, g, T):
    """The bars in the section: each bar red at its true place, its mark on a shelf with a leader and arrow; the bars
    across seen end on as red dots, every few marked along the slope."""
    for i, b in enumerate(g["bars"]):
        pts = [T(*q) for q in b["pts"]]
        v.pline(pts, "REINFT")
        k = 1 if len(pts) > 2 else 0
        a, c_ = pts[k], pts[k + 1] if k + 1 < len(pts) else pts[k]
        at = ((a[0] + c_[0]) / 2, (a[1] + c_[1]) / 2)
        up = b["layer"] == "T"
        ox = 450 + 150 * (i % 2)
        shelf = (at[0] + (ox if up else -ox), at[1] + (650 if up else -650))
        v.line(at, shelf, "0")
        v.line(shelf, (shelf[0] + 330, shelf[1]), "0")
        _arrow(v, at, shelf, 70)
        v.text(b["bar"].mark, shelf[0] + 40, shelf[1] + 30, 2.0, TextEntityAlignment.BOTTOM_LEFT, "text", style="PDF Stylus BT")
    for d in g["dots"]:
        pts = [T(*q) for q in d["pts"]]
        for p in pts:
            h = v.d.msp.add_hatch(color=1, dxfattribs={"layer": "REINFT"})
            h.paths.add_edge_path().add_arc(v.p(*p), 12.0, 0, 360)
        for j in range(1, len(pts), 4):                  # every fourth bar marked, beside it, along the slope
            p = pts[j]
            q = pts[min(j + 1, len(pts) - 1)] if j + 1 < len(pts) else pts[j - 1] if j else p
            ang = math.degrees(math.atan2(q[1] - p[1], q[0] - p[0])) if q != p else 0.0
            if ang > 90:
                ang -= 180
            if ang < -90:
                ang += 180
            nrm = (-math.sin(math.radians(ang)), math.cos(math.radians(ang)))
            off = 90 if d["layer"] == "T" else -150
            v.text(d["bar"].mark, p[0] + nrm[0] * off, p[1] + nrm[1] * off, 2.0, TextEntityAlignment.MIDDLE_CENTER, "text",
                   rot=ang, style="PDF Stylus BT")


def _section_across(dwg, st, g, basis) -> None:
    """SECTION ACROSS FLIGHT n, where the flight spans across: the waist between its walls (or out from the one wall
    it cantilevers from), the main bars across with their ends into the walls, the top bars over the walls, and the
    bars along the flight seen end on."""
    f = g["f"]
    c = basis.cover_slab
    t = st.waist / math.cos(math.atan2(st.R, f.G))       # the waist's depth, cut vertically
    Wd = f.width
    cant = f.span == "cantilever"
    left, right, bottom, top_room = 1800.0, 1400.0, 900.0, 900.0
    v = dwg.place(left + Wd + 2 * WALL + right, bottom + t + 700 + st.R + top_room, 50, gap=10.0)

    def T(x, y):
        return (left + WALL + x, bottom + 700 + y)
    v.pline([T(0, 0), T(Wd, 0), T(Wd, t), T(0, t)], "0", closed=True)
    v.pline([T(0, t), T(0, t + st.R), T(Wd, t + st.R), T(Wd, t)], "0")             # the step over the waist
    for side in ((-WALL, 0.0),) + (() if cant else ((Wd, Wd + WALL),)):
        x0, x1 = side
        wall = [T(x0, t + st.R), T(x1, t + st.R), T(x1, -700), T(x0, -700)]
        v.pline(wall, "0", closed=True)
        h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": "2d tarama cephe"})
        h.set_pattern_fill("ANSI31", scale=4.0)
        h.paths.add_polyline_path([v.p(*q) for q in wall], is_closed=True)
    main = next((a for a in g["across"] if a["role"] == "main"), None)
    top = next((a for a in g["across"] if a["role"] == "top"), None)
    dm = f.main[0]
    if main is not None:
        if cant:
            y = t - c - dm / 2
            la = main["bar"].dims.get("A", Wd) - Wd + c
            pts = [T(-la, y), T(Wd - c, y), T(Wd - c, y - main["bar"].dims.get("B", 0))]
        else:
            y = c + dm / 2
            pts = [T(-WALL / 2, y), T(Wd + WALL / 2, y)]
        v.pline(pts, "REINFT")
        at = ((pts[0][0] + pts[1][0]) / 2, pts[0][1])
        shelf = (at[0] + 400, at[1] + (600 if cant else -600))
        v.line(at, shelf, "0")
        v.line(shelf, (shelf[0] + 330, shelf[1]), "0")
        _arrow(v, at, shelf, 70)
        v.text(main["bar"].mark, shelf[0] + 40, shelf[1] + 30, 2.0, TextEntityAlignment.BOTTOM_LEFT, "text", style="PDF Stylus BT")
    if top is not None:
        y = t - c - f.top[0] / 2
        A, B = top["bar"].dims.get("A", 0), top["bar"].dims.get("B", 0)
        for x_w, s_ in ((0.0, 1), (Wd, -1)):
            x_in = x_w - s_ * (WALL - c)
            pts = [T(x_in, y - B), T(x_in, y), T(x_in + s_ * A, y)]
            v.pline(pts, "REINFT")
        at = T(min(A / 2, Wd / 3), y)
        shelf = (at[0] + 300, at[1] + 600)
        v.line(at, shelf, "0")
        v.line(shelf, (shelf[0] + 330, shelf[1]), "0")
        _arrow(v, at, shelf, 70)
        v.text(top["bar"].mark, shelf[0] + 40, shelf[1] + 30, 2.0, TextEntityAlignment.BOTTOM_LEFT, "text", style="PDF Stylus BT")
    dist = g["bars"][0] if g["bars"] else None
    if dist is not None:
        y = (t - c - dm - dist["bar"].dia / 2) if cant else (c + dm + dist["bar"].dia / 2)
        n = int((Wd - 2 * c) // dist["sp"]) + 1
        for i in range(n):
            p = T(c + i * dist["sp"], y)
            h = v.d.msp.add_hatch(color=1, dxfattribs={"layer": "REINFT"})
            h.paths.add_edge_path().add_arc(v.p(*p), 12.0, 0, 360)
        p = T(c + dist["sp"] * min(1, n - 1), y)
        v.text(dist["bar"].mark, p[0], p[1] + (-150 if not cant else 120), 2.0, TextEntityAlignment.MIDDLE_CENTER, "text",
               style="PDF Stylus BT")
    v.dim(T(0, -300), T(Wd, -300), 0, house="stair", layer="DIM")
    title = f"SECTION ACROSS FLIGHT {f.n}" + (" (CANTILEVER)" if cant else "")
    tx, ty = left, 350.0
    v.circle((tx, ty), 64.0, "0", fill=False)
    v.text(title, tx + 130, ty + 60, 2.0, TextEntityAlignment.BOTTOM_LEFT, "0", style="PDF Stylus BT")
    tl = len(title) * 100 * 0.72
    v.line((tx + 64, ty + 15), (tx + 130 + tl, ty + 15), "REINFT")
    v.line((tx + 64, ty - 15), (tx + 130 + tl, ty - 15), "0")


def _arrow(v, tip, towards, size):
    dx, dy = towards[0] - tip[0], towards[1] - tip[1]
    L = math.hypot(dx, dy) or 1.0
    ux, uy = dx / L, dy / L
    base = (tip[0] + ux * size, tip[1] + uy * size)
    w = size * 0.25
    h = v.d.msp.add_hatch(color=256, dxfattribs={"layer": "0"})
    h.paths.add_polyline_path([v.p(*q) for q in [tip, (base[0] - uy * w, base[1] + ux * w), (base[0] + uy * w, base[1] - ux * w)]],
                              is_closed=True)


def _aligned(v, a, b, offset):
    """A dimension along a slope, below it, read from the left."""
    if a[0] > b[0]:
        a, b = b, a
    ov = dict(v.d.stair_dim)
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    dim = v.d.msp.add_aligned_dim(p1=v.p(*a), p2=v.p(*b), distance=-offset, dimstyle="EZDXF",
                                  override=ov, text=f"{length:.0f}", dxfattribs={"layer": "DIM"})
    dim.render()


def _level_mark(v, at, text):
    """A small level: a green open triangle on the surface, the level over it."""
    x, y = at
    v.pline([(x - 25, y + 45), (x + 25, y + 45), (x, y), (x - 25, y + 45)], "text")
    v.line((x - 25, y + 45), (x + 180, y + 45), "text")
    v.text(text, x - 20, y + 60, 1.0, TextEntityAlignment.BOTTOM_LEFT, "text", style="Romans")


def _zigzag(v, a, b):
    """The break at the foot of a wall."""
    xm = (a[0] + b[0]) / 2
    y = a[1]
    v.pline([(a[0] - 60, y), (xm - 40, y), (xm - 15, y - 50), (xm + 15, y + 50), (xm + 40, y), (b[0] + 60, y)], "0")


def _break_end(v, top, bottom):
    """A break line closing a floor shown beyond a stair."""
    x = top[0]
    ym = (top[1] + bottom[1]) / 2
    v.pline([(x, top[1] + 60), (x, ym + 25), (x + 40, ym + 10), (x - 40, ym - 10), (x, ym - 25), (x, bottom[1] - 60)], "0")


def _ground_line(v, a, b):
    """Earth under a slab thickening: the line and short hatch strokes under it."""
    v.line(a, b, "0")
    n = int((b[0] - a[0]) // 30)
    for i in range(n + 1):
        x = a[0] + i * 30
        v.line((x, a[1]), (x - 25, a[1] - 25), "0")


# --- the quantity table -----------------------------------------------------------------------------------------------------

QT_COLS = (("BM", 9.0), ("SIZE", 9.0), ("No. of\nBars", 11.0), ("No.\nThus.", 11.5), ("Total\nNo.", 14.0),
           ("Length\n(mm)", 20.0), ("FORM", 21.0))
QT_SIZE_W = 12.5
QT_ROW = 10.0
QT_HEAD = 9.0
QT_TITLE = 6.0
QT_FOOT = 6.5


def _quantity_table(dwg, reg, title: str) -> None:
    """Quantity Table (STAIRCASE TYPE n), as the office sets it: a double frame; BM, SIZE, No. of Bars, No. Thus.,
    Total No., Length (mm), FORM (the bar's shape in red with its lengths) and TOTAL LENGTH (m) by size; then the total
    length, unit weight and weight of each size, and the total weight."""
    s = dwg.scale
    sizes = sorted({10, 12, 16} | {b.dia for b in reg.bars})
    sx0 = sum(w for _, w in QT_COLS)
    W = sx0 + QT_SIZE_W * len(sizes)
    rows = reg.bars
    Ht = QT_TITLE + QT_HEAD + QT_ROW * len(rows) + 4 * QT_FOOT
    v = dwg.place(W * s, Ht * s, dwg.scale, gap=12.0)
    T = lambda y: (Ht - y) * s                          # noqa: E731
    tl = "Quantity Table Line"
    txt = 3.5

    def put(text, x, y, layer="Quantity Table Text", align=TextEntityAlignment.MIDDLE_CENTER, h=txt, colour=None):
        v.text(text, x * s, T(y), h, align, layer, style=layer, colour=colour)
    for inset in (0.0, 0.5):                            # the double frame
        v.rect(inset * s, inset * s, (W - inset) * s, (Ht - inset) * s, tl)
    put(title, W / 2, QT_TITLE / 2, "Quantity Table Header")
    y_h = QT_TITLE
    v.line((0, T(y_h)), (W * s, T(y_h)), tl)
    x = 0.0
    for name, w in QT_COLS:
        parts = name.split("\n")
        for i, part in enumerate(parts):
            put(part, x + w / 2, y_h + QT_HEAD / 2 + (i - (len(parts) - 1) / 2) * 3.4, "Quantity Table Header")
        x += w
    put("TOTAL LENGTH (m)", sx0 + QT_SIZE_W * len(sizes) / 2, y_h + 2.2, "Quantity Table Header", h=2.5)
    v.line((sx0 * s, T(y_h + 4.2)), (W * s, T(y_h + 4.2)), tl)
    for i, d in enumerate(sizes):
        put(f"T{d}", sx0 + (i + 0.5) * QT_SIZE_W, y_h + 6.6, "Quantity Table Header")
    y = y_h + QT_HEAD
    v.line((0, T(y)), (W * s, T(y)), tl)
    v.line((0, T(y) - 0.5 * s), (W * s, T(y) - 0.5 * s), tl)
    totals = {d: 0.0 for d in sizes}
    for b in rows:
        mid = y + QT_ROW / 2
        vals = (str(int(b.mark)), str(b.dia), f"{b.n_each:02d}" if b.n_each < 10 else str(b.n_each), str(b.n_members),
                str(b.total), str(b.length))
        x = 0.0
        for (_name, w), val in zip(QT_COLS, vals):
            put(val, x + w / 2, mid)
            x += w
        _qt_form(v, b, (x + 1.5) * s, (x + QT_COLS[-1][1] - 1.5) * s, T(mid), s)
        length = b.total * b.length / 1000.0
        totals[b.dia] += length
        put(f"{length:.2f}", sx0 + (sizes.index(b.dia) + 0.5) * QT_SIZE_W, mid)
        y += QT_ROW
        v.line((0, T(y)), (W * s, T(y)), tl)
    y_body = y
    unit = {d: UNIT_WEIGHT.get(d, round(0.00617 * d * d, 3)) for d in sizes}
    weights = {d: totals[d] * unit[d] for d in sizes}
    for label, vals in (("TOTAL LENGTH (m)", {d: f"{totals[d]:.2f}" for d in sizes}),
                        ("UNIT WEIGHT (Kg/m)", {d: f"{unit[d]:.3f}" for d in sizes}),
                        ("WEIGHT (Kg)", {d: f"{weights[d]:.2f}" for d in sizes}), ("T. WEIGHT (kg)", None)):
        mid = y + QT_FOOT / 2
        put(label, 2.0, mid, "Quantity Table Header", TextEntityAlignment.MIDDLE_LEFT)
        if vals:
            for i, d in enumerate(sizes):
                put(vals[d], sx0 + (i + 0.5) * QT_SIZE_W, mid, h=2.8)
        else:
            put(f"{sum(weights.values()):.2f}", sx0 + QT_SIZE_W * len(sizes) / 2, mid)
        y += QT_FOOT
        v.line((0, T(y)), (W * s, T(y)), tl)
    x = 0.0
    for _name, w in QT_COLS[:-1]:
        x += w
        v.line((x * s, T(y_h)), (x * s, T(y_body)), tl)
    v.line((sx0 * s, T(y_h)), (sx0 * s, T(Ht)), tl)
    for i in range(1, len(sizes)):
        xx = sx0 + i * QT_SIZE_W
        v.line((xx * s, T(y_h + 4.2)), (xx * s, T(Ht - QT_FOOT)), tl)


def _qt_form(v, b, xa, xb, ym, s) -> None:
    """A bar's shape in the FORM column, in red: its legs in turn (down, along, up the pitch) with their lengths."""
    lay = "Quantity Table Rebar Line"
    A, B, C = b.dims.get("A", 0), b.dims.get("B", 0), b.dims.get("C", 0)
    w = xb - xa
    small = 2.4

    def t(val, x, y, al):
        v.text(str(val), x, y, small, al, "Section Small Text", style="Section Small Text", colour=7)
    y = ym - 1.0 * s
    if b.shape == "00":
        v.line((xa + 0.1 * w, y), (xb - 0.1 * w, y), lay)
        t(A, (xa + xb) / 2, y + 0.4 * s, TextEntityAlignment.BOTTOM_CENTER)
    elif b.shape == "11":
        v.pline([(xa + 0.1 * w, y + 2.2 * s), (xa + 0.1 * w, y), (xb - 0.1 * w, y)], lay)
        t(B, xa + 0.1 * w - 0.4 * s, y + 1.1 * s, TextEntityAlignment.MIDDLE_RIGHT)
        t(A, (xa + xb) / 2, y + 0.4 * s, TextEntityAlignment.BOTTOM_CENTER)
    elif "C" in b.dims:                                  # down, along, up the pitch
        p = [(xa + 0.12 * w, y + 2.0 * s), (xa + 0.12 * w, y), (xa + 0.5 * w, y), (xb - 0.1 * w, y + 3.0 * s)]
        v.pline(p, lay)
        t(A, p[0][0] - 0.4 * s, y + 1.0 * s, TextEntityAlignment.MIDDLE_RIGHT)
        t(B, (p[1][0] + p[2][0]) / 2, y - 0.4 * s, TextEntityAlignment.TOP_CENTER)
        t(C, (p[2][0] + p[3][0]) / 2 + 0.5 * s, (p[2][1] + p[3][1]) / 2, TextEntityAlignment.MIDDLE_LEFT)
    else:                                                # along the pitch, then flat
        p = [(xa + 0.1 * w, y - 1.0 * s), (xa + 0.5 * w, y + 2.0 * s), (xb - 0.1 * w, y + 2.0 * s)]
        v.pline(p, lay)
        t(A, (p[0][0] + p[1][0]) / 2 - 0.5 * s, (p[0][1] + p[1][1]) / 2 + 0.3 * s, TextEntityAlignment.BOTTOM_RIGHT)
        t(B, (p[1][0] + p[2][0]) / 2, p[1][1] + 0.4 * s, TextEntityAlignment.BOTTOM_CENTER)


def _stepped(G, R, x0, y0, n):
    """The top profile of a flight: n risers from (x0, y0)."""
    pts = [(x0, y0)]
    for k in range(n):
        x = x0 + k * G
        pts.append((x, y0 + (k + 1) * R))
        if k < n - 1:
            pts.append((x + G, y0 + (k + 1) * R))
    return pts
