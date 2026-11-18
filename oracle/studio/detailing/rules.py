"""Oracle Studio — Detailing Rules (BS 8110, BS 8666, Standard Method of Detailing)

Purpose:
    The rules every detail drawing shares, in one place: anchorage and lap lengths (BS 8110-1 cl 3.12.8,
    Table 3.27), minimum bend radii and bar lengths for the BS 8666:2005 shape codes Studio uses, bar
    designations ("Y" high-yield, "R" mild steel, as the office writes them), cutting lengths rounded up to
    25 mm, and the bar-mark register that numbers every distinct bar once across a drawing.

Role in Oracle:
    Studio's detailing foundation. The five detail drawings (slab, beam, column, foundation, staircase; see
    oracle/studio/skills/) all use these, so a lap or a hook is worked out the same way everywhere.

Dependencies:
    Standard library.

Consumers:
    oracle.studio.detailing.*, tests.

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


# --- anchorage and laps: BS 8110-1 Table 3.27 (deformed type 2 bars, fy 460; plain bars fy 250) ------------------

_T327 = {                                   # fcu: (tension anchorage, compression anchorage, tension lap, compression lap)
    "Y": {25: (40, 32, 40, 40), 30: (37, 29, 37, 37), 35: (34, 27, 34, 34), 40: (32, 26, 32, 32)},
    "R": {25: (39, 32, 39, 39), 30: (36, 29, 36, 36), 35: (33, 27, 33, 33), 40: (31, 25, 31, 31)},
}


def _row(kind: str, fcu: float) -> tuple:
    table = _T327[kind]
    key = max((k for k in table if k <= fcu), default=min(table))
    return table[key]


def anchorage(dia: float, fcu: float, kind: str = "Y", compression: bool = False) -> int:
    """Anchorage length (mm), as a multiple of the bar size from Table 3.27, rounded up to 25 mm."""
    t, c, _, _ = _row(kind, fcu)
    return up25((c if compression else t) * dia)


def lap(dia: float, fcu: float, kind: str = "Y", compression: bool = False, top_or_corner: bool = False) -> int:
    """Lap length (mm): Table 3.27, times 1.4 at the top of a section or a corner (cl 3.12.8.13)."""
    _, _, t, c = _row(kind, fcu)
    n = c if compression else t
    if top_or_corner and not compression:
        n *= 1.4
    return up25(n * dia)


# --- bending: BS 8666:2005 ----------------------------------------------------------------------------------------

def bend_radius(dia: float, kind: str = "Y") -> float:
    """Minimum radius of a standard bend (BS 8666 Table 2): 2d up to 16 mm, 3.5d from 20 mm (grade 500 / 460)."""
    return 2.0 * dia if dia <= 16 else 3.5 * dia


def hook_projection(dia: float) -> float:
    """Minimum straight end after a bend (BS 8666 cl 8): 5d, and not less than 90 mm for links."""
    return max(5.0 * dia, 90.0)


def up25(v: float) -> int:
    return int(math.ceil(v / 25.0) * 25)


def shape_length(code: str, dia: float, A: float = 0, B: float = 0, C: float = 0, D: float = 0, E: float = 0) -> int:
    """Cutting length (mm, rounded up to 25) for the BS 8666 shape codes Studio uses."""
    r = bend_radius(dia)
    d = dia
    if code == "00":                       # straight
        L = A
    elif code == "11":                     # one 90° bend: L = A + B - 0.5r - d
        L = A + B - 0.5 * r - d
    elif code == "21":                     # two 90° bends (U): L = A + B + C - r - 2d
        L = A + B + C - r - 2 * d
    elif code == "25":                     # cranked bar (column lap crank): L = A + B + E, approximated A + B
        L = A + B
    elif code == "51":                     # closed link: L = 2(A + B) + 20d
        L = 2 * (A + B) + 20 * d
    elif code == "33":                     # open link / U with hooks: L = 2A + 1.7B + 2(C) - 4d
        L = 2 * A + 1.7 * B + 2 * C - 4 * d
    elif code == "99":                     # special shape, dimensioned sketch (stair bars bent to the pitch):
        L = A + B + C + D + E              # the sum of the straight lengths along the bar's centre line
    else:
        raise ValueError(f"Shape code {code} is not one Studio uses.")
    return up25(L)


MAX_BAR = 11500             # the office's longest bar (mm): longer runs are broken into lengths and lapped


def lapped_lengths(a: float, b: float, dia: float, fcu: float, max_len: float = MAX_BAR, extra: float = 0.0) -> list:
    """A run of bar from a to b (mm along it) broken into lengths no longer than `max_len`, lapped a full tension
    lap (Table 3.27) at each joint: [(start, end), ...]. `extra` is length the bar also has in bends (legs), which
    counts against the first and last lengths. One length when the run fits."""
    if (b - a) + extra <= max_len:
        return [(a, b)]
    lp = lap(dia, fcu)
    n = math.ceil((b - a + extra - lp) / (max_len - lp))
    while True:
        piece = (b - a + (n - 1) * lp) / n
        if piece + extra <= max_len or n > 50:
            break
        n += 1
    out, at = [], a
    for i in range(n):
        end = b if i == n - 1 else at + piece
        out.append((at, end))
        at = end - lp
    return out


def designation(dia: float, kind: str = "Y") -> str:
    return f"{kind}{int(dia)}"


# --- bar marks ----------------------------------------------------------------------------------------------------

@dataclass
class Bar:
    mark: str
    member: str               # e.g. "1B3" or "C12 (ground to first)" or "1S4"
    kind: str                 # "Y" or "R"
    dia: int
    shape: str
    dims: dict                # A, B, C, D (mm)
    n_members: int
    n_each: int
    length: int = 0
    note: str = ""

    @property
    def total(self) -> int:
        return self.n_members * self.n_each

    @property
    def mass(self) -> float:
        """kg (steel 7850 kg/m³)."""
        return self.total * self.length / 1000 * (math.pi * self.dia ** 2 / 4) * 7850 / 1e6


@dataclass
class Register:
    """Numbers each distinct bar once for a drawing ("01", "02", ...) and keeps the schedule."""
    prefix: str = ""
    bars: list = field(default_factory=list)
    _seen: dict = field(default_factory=dict)

    def add(self, member: str, dia: float, shape: str, dims: dict, n_members: int, n_each: int, kind: str = "Y",
            note: str = "") -> Bar:
        dims = {k: int(round(v)) for k, v in dims.items() if v}
        length = shape_length(shape, dia, **{k: dims.get(k, 0) for k in "ABCDE"})
        key = (member, kind, int(dia), shape, tuple(sorted(dims.items())))
        if key in self._seen:
            bar = self._seen[key]
            bar.n_each += n_each
            return bar
        mark = f"{self.prefix}{len(self.bars) + 1:02d}"
        bar = Bar(mark, member, kind, int(dia), shape, dims, n_members, n_each, length, note)
        self.bars.append(bar)
        self._seen[key] = bar
        return bar

    def total_mass(self) -> dict:
        out: dict = {}
        for b in self.bars:
            out[b.dia] = out.get(b.dia, 0.0) + b.mass
        return {k: round(v, 1) for k, v in sorted(out.items())}


def callout(n: int, bar: Bar, spacing: int = 0, layer: str = "") -> str:
    """Standard Method of Detailing bar label: number, type and size, mark, spacing, layer: "12Y16-03-150 B1"."""
    text = f"{n}{designation(bar.dia, bar.kind)}-{bar.mark}"
    if spacing:
        text += f"-{spacing}"
    if layer:
        text += f" {layer}"
    return text
