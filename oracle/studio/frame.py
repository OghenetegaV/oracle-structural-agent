"""Oracle Studio — Oracle's own frame analysis (for when STAAD.Pro is not installed)

Purpose:
    Analyses the very model Studio writes for STAAD.Pro (oracle.studio.staad.build_model: the same joints,
    members, plates, releases, offsets, supports, load cases, pattern arrangements and combinations, as
    write_std puts them in the .std file) with PyNite, an open-source finite-element library, and returns the
    results in the shape staad.parse_anl reads from STAAD's report, so the design does not know which engine ran:

      ends[(member, load)]      = [(joint, [FX FY FZ MX MY MZ]) at the start, the same at the end], local axes
      sections[(member, load)]  = {0.1: [AXIAL SHEAR-Y SHEAR-Z MOM-Y MOM-Z], ... 0.9: ...}
      reactions[load][joint]    = [FX FY FZ MX MY MZ], global
      elements[(plate, load)]   = (MX, MY, MXY) kNm/m at the plate centre

    STAAD's conventions, which this follows:
      - member local axes: x from start to end; a horizontal member's y up, z = x × y; a vertical member's y along
        global −X, z along global Z (PyNite's are the same);
      - end forces are the forces the joints exert on the member, in local axes (PyNite's Member3D.f());
      - section forces are those at the start of the part of the member beyond the section, so they continue the
        start's signs: S(x) = F1 + q·x for forces, Mz(x) = Mz1 − Vy1·x − qy·x²/2, My(x) = My1 + Vz1·x + qz·x²/2;
      - member offsets are rigid links (here short, very stiff members with no weight);
      - plate moments are per unit width, MX bending the plate along its local x.

Role in Oracle:
    design.run uses it when no STAAD.Pro engine is found (the hosted Studio always). The results are checked
    against STAAD's own on the same model in tests/test_studio_frame.py.

Dependencies:
    PyNiteFEA (MIT licence), numpy.
"""

from __future__ import annotations

from typing import Callable, Optional

import numpy as np

ENGINE = "Oracle frame analysis (PyNite)"
SECTION_FRACTIONS = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
# an offset's rigid link: a 1 m square of concrete (A 1 m², I 0.083 m⁴), hundreds of times stiffer than any member over
# the 0.1-0.3 m of an offset, yet not so stiff that the stiffness matrix loses its accuracy (1e3 m⁴ did)
RIGID = {"A": 1.0, "I": 1.0 / 12, "J": 0.141}


class FrameError(Exception):
    pass


def _rect(yd: float, zd: float) -> dict:
    """A rectangular (PRIS) section: depth yd along local y, width zd along local z (m)."""
    a, b = max(yd, zd), min(yd, zd)
    j = a * b ** 3 * (1 / 3 - 0.21 * (b / a) * (1 - b ** 4 / (12 * a ** 4)))
    return {"A": yd * zd, "Iz": zd * yd ** 3 / 12, "Iy": yd * zd ** 3 / 12, "J": j}


def cases_and_combos(model: dict, basis) -> tuple:
    """The load cases (as write_std numbers them) and the ULS combinations {number: {case: factor}}."""
    from .codes import code_of, info
    c = info(code_of(basis))
    gg, gq, off = c["gamma_g"], c["gamma_q"], c["pattern_off"]
    patterns = model.get("patterns") or []
    combos = {100: {1: gg, 2: gq, 3: gq}}
    for n, _pat in enumerate(patterns, start=1):
        back = round(off - gg, 3)
        combos[100 + n] = {1: gg, 20 + n: gq, 3: gq, **({10 + n: back} if back else {})}
    cases = [1, 2, 3] + [k for n in range(1, len(patterns) + 1) for k in (10 + n, 20 + n)]
    return cases, combos


def analyse(model: dict, basis, progress: Optional[Callable] = None) -> dict:
    try:
        from Pynite import FEModel3D
    except ImportError as exc:                          # pragma: no cover - a packaging fault
        raise FrameError("Oracle's frame analysis needs the PyNiteFEA package (pip install PyNiteFEA).") from exc
    say = progress or (lambda *a: None)
    nodes = model["nodes"]
    fem = FEModel3D()
    E = 5700 * (basis.fcu ** 0.5) * 1000                # kN/m², as write_std gives STAAD
    fem.add_material("concrete", E, E / (2 * 1.2), 0.2, basis.concrete_density)
    fem.add_material("rigid", E, E / (2 * 1.2), 0.2, 0.0)
    fem.add_section("rigid", RIGID["A"], RIGID["I"], RIGID["I"], RIGID["J"])
    for n, (x, y, z) in enumerate(nodes, start=1):
        fem.add_node(str(n), x, y, z)

    # members (an offset member runs between its offset ends, tied to its joints by rigid links)
    released = {}
    for mid, end in model.get("releases") or []:
        released.setdefault(mid, set()).add(end)
    member_ends = {}                                    # member id -> (start node name, end node name) of the member
    for m in model["members"]:
        a, b = m["section"][0] / 1000, m["section"][1] / 1000
        yd, zd = (a, b) if m["kind"] == "column" else (b, a)
        sec = f"s{yd:g}x{zd:g}"
        if sec not in fem.sections:
            p = _rect(yd, zd)
            fem.add_section(sec, p["A"], p["Iy"], p["Iz"], p["J"])
        n1, n2 = str(m["n1"]), str(m["n2"])
        off = m.get("offset")
        if off and any(off):
            dx, dz = off
            for k, nn in ((1, n1), (2, n2)):
                x, y, z = nodes[int(nn) - 1]
                name = f"o{m['id']}_{k}"
                fem.add_node(name, x + dx, y, z + dz)
                fem.add_member(f"L{m['id']}_{k}", nn, name, "rigid", "rigid")
            n1, n2 = f"o{m['id']}_1", f"o{m['id']}_2"
        fem.add_member(str(m["id"]), n1, n2, "concrete", sec)
        member_ends[m["id"]] = (int(m["n1"]), int(m["n2"]))
        rel = released.get(m["id"], set())
        if rel:
            fem.def_releases(str(m["id"]), Rzi="START" in rel, Rzj="END" in rel)

    # plates (STAAD SHELL), with the sign that makes a pressure act downwards
    down = {}
    for pl in model.get("plates") or []:
        names = [str(n) for n in pl["nodes"]]
        fem.add_quad(f"P{pl['id']}", names[0], names[1], names[2], names[3], pl["t"], "concrete")
        pi, pj, pn = (np.array(nodes[n - 1], float) for n in (pl["nodes"][0], pl["nodes"][1], pl["nodes"][3]))
        normal_up = np.cross(pj - pi, pn - pi)[1] > 0
        down[pl["id"]] = -1.0 if normal_up else 1.0     # checked against STAAD: the sign that loads the plate downwards

    for s in model["supports"]:
        fem.def_support(str(s), True, True, True, False, False, False)

    # load cases, as write_std writes them
    def case(n):
        return str(n)
    plates = model.get("plates") or []
    plate_dead, plate_live = model.get("plate_dead") or {}, model.get("plate_live") or {}
    pd = {int(k): float(v) for k, v in plate_dead.items()}
    pq = {int(k): float(v) for k, v in plate_live.items()}
    concrete_members = [str(m["id"]) for m in model["members"]]
    for mid in concrete_members:                        # SELFWEIGHT Y -1 (members only; links weigh nothing)
        mem = fem.members[mid]
        w = mem.section.A * basis.concrete_density
        fem.add_member_dist_load(mid, "FY", -w, -w, case=case(1))
    member_q = {}                                       # (member id, case) -> global uniform load (kN/m, −Y down)
    for mid, ls in (model.get("dead") or {}).items():
        w = sum(v for v, _ in ls)
        fem.add_member_dist_load(str(mid), "FY", -w, -w, case=case(1))
        member_q[(int(mid), 1)] = member_q.get((int(mid), 1), 0.0) - w
    for mid, ls in (model.get("live") or {}).items():
        w = sum(v for v, _ in ls)
        fem.add_member_dist_load(str(mid), "FY", -w, -w, case=case(3))
        member_q[(int(mid), 3)] = member_q.get((int(mid), 3), 0.0) - w
    for pid, w in pd.items():
        fem.add_quad_surface_pressure(f"P{pid}", down[pid] * w, case=case(1))
    for pid, w in pq.items():
        fem.add_quad_surface_pressure(f"P{pid}", down[pid] * w, case=case(2))
    for n, pat in enumerate(model.get("patterns") or [], start=1):
        on = set(int(x) for x in pat["loaded"])
        for pid, w in pd.items():
            if pid not in on:
                fem.add_quad_surface_pressure(f"P{pid}", down[pid] * w, case=case(10 + n))
        for pid, w in pq.items():
            if pid in on:
                fem.add_quad_surface_pressure(f"P{pid}", down[pid] * w, case=case(20 + n))
    for m in model["members"]:                          # self weight, for the section forces
        member_q[(m["id"], 1)] = member_q.get((m["id"], 1), 0.0) - fem.members[str(m["id"])].section.A * basis.concrete_density

    cases, combos = cases_and_combos(model, basis)
    wanted = {**{c: {c: 1.0} for c in (1, 2, 3)}, **combos}
    for num, factors in wanted.items():
        fem.add_load_combo(str(num), {case(c): f for c, f in factors.items()})
    say("Oracle's frame analysis is solving", f"{len(model['members'])} members, {len(plates)} plates, "
                                               f"{len(wanted)} load combinations")
    try:
        fem.analyze_linear(check_stability=True, sparse=True)
    except Exception as exc:                            # noqa: BLE001 - PyNite reports instability as a plain Exception
        raise FrameError(f"The frame could not be analysed: {exc}") from exc

    say("Reading the frame analysis", "member forces and support reactions")
    ends, sections, reactions, elements = {}, {}, {}, {}
    for m in model["members"]:
        mem = fem.members[str(m["id"])]
        L = mem.L()
        R = mem.T()[:3, :3]                             # rows: local x, y, z in global terms
        j1, j2 = member_ends[m["id"]]
        for num, factors in wanted.items():
            if num < 100:
                continue
            f = np.asarray(mem.f(str(num))).ravel()
            ends[(m["id"], num)] = [(j1, [float(v) for v in f[0:6]]), (j2, [float(v) for v in f[6:12]])]
            wy = sum(fac * member_q.get((m["id"], c), 0.0) for c, fac in factors.items())
            q = R @ np.array([0.0, wy, 0.0])            # the uniform load in local axes (kN/m)
            secs = {}
            for frac in SECTION_FRACTIONS:
                x = frac * L
                N, Vy, Vz = f[0] + q[0] * x, f[1] + q[1] * x, f[2] + q[2] * x
                My = f[4] + f[2] * x + q[2] * x * x / 2
                Mz = f[5] - f[1] * x - q[1] * x * x / 2
                secs[round(frac, 3)] = [float(N), float(Vy), float(Vz), float(My), float(Mz)]
            sections[(m["id"], num)] = secs
    for s in model["supports"]:
        node = fem.nodes[str(s)]
        for num in wanted:
            key = str(num)
            reactions.setdefault(num, {})[int(s)] = [float(node.RxnFX[key]), float(node.RxnFY[key]), float(node.RxnFZ[key]),
                                                    float(node.RxnMX[key]), float(node.RxnMY[key]), float(node.RxnMZ[key])]
    for pl in plates:
        quad = fem.quads[f"P{pl['id']}"]
        for num in combos:
            mx, my, mxy = (float(v) for v in np.asarray(quad.moment(0.0, 0.0, True, str(num))).ravel())
            elements[(pl["id"], num)] = (PLATE_SIGN * mx, PLATE_SIGN * my, PLATE_SIGN * mxy)
    return {"errors": [], "warnings": [], "ends": ends, "sections": sections, "reactions": reactions,
            "elements": elements, "engine": ENGINE}


PLATE_SIGN = 1.0                    # PyNite's plate moments to STAAD's (checked against STAAD in the tests)
