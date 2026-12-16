"""Oracle Studio — Analysis and Design Run

Purpose:
    One "analyse and design" run for a Studio project: build the STAAD model from the GA, run STAAD.Pro,
    read the forces back, and design every beam and column to BS 8110 from them. Beams: the moment
    along each Oracle beam member (a span between supports, made of several STAAD members) is rebuilt
    from STAAD's forces at the ends and at nine points along every member, giving the hogging moment
    at each support, the sagging moment in the span and the largest shear. Columns: axial load and the
    two end moments of each storey's column. Keeps the support reactions (dead, imposed, ultimate) for
    the foundation design that follows.

Role in Oracle:
    Oracle Studio's design phase. The result (with every calculation line) is saved beside the project and
    is what the detail drawings are made from.

Dependencies:
    oracle.studio.staad, bs8110, project.

Consumers:
    oracle.studio.server, tests.

Status:
    Oracle Studio (design phase 1: beams and columns).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

from .bs8110 import LINK_EXCEPTION_SPACING, LINK_MIN_SPACING, beam_sizes, bars_text
from . import codes


def _engine(mat):
    """The engine of the code the materials are for (oracle.studio.codes): Eurocode 2's, ACI 318's, else BS 8110's."""
    from . import aci318, ec2
    if isinstance(mat, ec2.Materials):
        return ec2
    if isinstance(mat, aci318.Materials):
        return aci318
    from . import bs8110
    return bs8110


def design_beam(*a, **k):
    return _engine(a[7] if len(a) > 7 else k["m"]).design_beam(*a, **k)


def design_column(*a, **k):
    return _engine(a[6] if len(a) > 6 else k["m"]).design_column(*a, **k)
from .staad import DesignBasis, ModelError, StaadError, build_model, find_engine, parse_anl, run_engine, write_std

FORMAT = "oracle-studio-design/1"


def work_dir(project) -> Path:
    from .project import home_of
    d = home_of(project) / "staad" / project.sheet.source.stem
    d.mkdir(parents=True, exist_ok=True)
    return d


def _plain(v):
    """numpy numbers and true/false (from a drawing's geometry or a numpy calculation) as plain ones."""
    item = getattr(v, "item", None)
    if callable(item):
        return item()
    raise TypeError(f"Object of type {type(v).__name__} is not JSON serializable")


def to_json(obj, indent: int = 1) -> str:
    """The design results as JSON, whatever kind of number got into them."""
    return json.dumps(obj, indent=indent, default=_plain)


def results_path(project) -> Path:
    from .project import home_of
    return home_of(project) / (project.sheet.source.stem + ".design.json")


def load_results(project) -> Optional[dict]:
    p = results_path(project)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except ValueError:
            return None
    return None


def design_elements(project, basis: DesignBasis, out: dict) -> dict:
    """The slabs (by panel, BS 8110 Tables 3.12 / 3.14, or STAAD's plates where the loads are uneven), the pad
    footings (from STAAD's reactions and the bearing pressure) and the stairs (BS 8110 section 3.10), designed with
    the frame so the Design step shows them; the Details step details the same designs."""
    elements = {"slabs": [], "footings": [], "stairs": []}
    code = codes.code_of(basis)
    # parts not yet available to this code are not designed at all (never to another code in their place)
    waiting = [codes.not_ready(code, part) for part in ("slabs", "foundations", "stairs") if not codes.ready(code, part)]
    if waiting:
        elements["errors"] = list(waiting)
    try:
        if not codes.ready(code, "slabs"):
            raise _Skip
        from .detailing.slab import design_slabs
        names = [lv.ga.name for lv in project.levels]
        for k, panels in design_slabs(project, out, basis):
            elements["slabs"].append({"level": k, "name": names[k] if k < len(names) else f"Level {k + 1}", "panels": [{
                "id": p.id, "use": getattr(p, "use", ""), "qk": round(p.qk, 2), "lx": round(p.lx), "ly": round(p.ly),
                "h": p.h, "case": "1-way" if p.one_way else p.case, "method": p.method,
                "n": round(p.n, 2), "msx": round(p.moments.get("sx_pos", 0.0), 1), "msy": round(p.moments.get("sy_pos", 0.0), 1),
                "b1": _mesh(p.bottom.get(p.short)), "b2": _mesh(p.bottom.get("y" if p.short == "x" else "x")),
                "deflection": list(p.deflection), "ok": p.ok, "calc": list(p.calc), "problems": list(p.notes)}
                for p in panels]})
    except _Skip:
        pass
    except Exception as exc:                                    # noqa: BLE001 - the frame's design stands without them
        elements.setdefault("errors", []).append(f"Slabs: {exc}")
    try:
        if not codes.ready(code, "foundations"):
            raise _Skip
        elements["foundation"], elements["footings"] = foundation_elements(project, out, basis)
    except _Skip:
        pass
    except Exception as exc:                                    # noqa: BLE001
        elements.setdefault("errors", []).append(f"Footings: {exc}")
    try:
        if not codes.ready(code, "stairs"):
            raise _Skip
        elements["stairs"] = stair_elements(project, out, basis)
    except _Skip:
        pass
    except Exception as exc:                                    # noqa: BLE001
        elements.setdefault("errors", []).append(f"Stairs: {exc}")
    return elements


class _Skip(Exception):
    """A part not yet available to the project's code: left undesigned (oracle.studio.codes)."""


def foundation_elements(project, results: dict, basis) -> tuple:
    """The foundation for the Design step: (the system and why, a row for every footing of every kind)."""
    from .detailing.foundation_design import SYSTEMS, design_foundations, wall_beams
    fd = design_foundations(project, results, basis)
    rows = []
    if fd.system == "pads":
        for pd in fd.pads:
            if pd.kind == "pad":
                kind = {"square": "pad", "rectangular": "rectangular pad", "eccentric": "eccentric pad",
                        "strap": "strap footing"}.get(pd.shape, "pad")
                rows.append({"ref": pd.ref, "kind": kind, "type": pd.type, "size": f"{pd.B} × {pd.Ly or pd.B}", "B": pd.B,
                             "h": pd.h, "bars": (f"Y{pd.dia}-{pd.spacing} each way" if pd.n else ""), "under": pd.ref,
                             "gk": round(pd.gk), "qk": round(pd.qk), "nu": round(pd.nu), "p_serv": round(pd.p_serv, 1),
                             "ok": pd.ok, "calc": list(pd.calc), "problems": list(pd.problems)})
        for cf in fd.combined:
            rows.append({"ref": cf.name, "kind": "combined", "type": cf.name, "size": f"{cf.Lx:.0f} × {cf.Ly:.0f} ({cf.shape})",
                         "B": round(min(cf.Lx, cf.Ly)), "h": cf.h, "bars": f"B Y{cf.bottom[0]}-{cf.bottom[1]} / Y{cf.trans[0]}-{cf.trans[1]}"
                         + (f", T Y{cf.top[0]}-{cf.top[1]}" if cf.top else ""),
                         "under": ", ".join(p.ref for p in cf.pads), "p_serv": cf.p_serv, "ok": cf.ok,
                         "calc": list(cf.calc), "problems": list(cf.problems)})
        seen = {}
        for st in fd.strips:
            seen.setdefault(st.type, []).append(st)
        for t, group in seen.items():
            st = group[0]
            rows.append({"ref": t, "kind": "strip", "type": t, "size": f"{st.B} wide, {sum(x.length for x in group) / 1000:.1f} m",
                         "B": st.B, "h": st.h, "bars": (f"Y{st.trans[0]}-{st.trans[1]}, {st.long[0]}Y{st.long[1]} along"
                                                        if st.trans else "plain concrete"),
                         "under": f"{len(group)} wall run{'s' if len(group) != 1 else ''}", "p_serv": st.p_serv,
                         "ok": all(x.ok for x in group), "calc": list(st.calc), "problems": [q for x in group for q in x.problems]})
    elif fd.system == "raft":
        r = fd.raft
        rows.append({"ref": "RAFT", "kind": "raft", "type": "RAFT", "size": f"{r.x1 - r.x0:.0f} × {r.y1 - r.y0:.0f}"
                     + (f", {r.drop_h} thick {r.drop} square under the columns" if r.drop else ""), "B": round(r.x1 - r.x0),
                     "h": r.h, "bars": f"B Y{r.bottom[0]}-{r.bottom[1]}, T Y{r.top[0]}-{r.top[1]} each way", "under": "the whole building",
                     "p_serv": r.p_serv, "ok": r.ok, "calc": list(r.calc), "problems": list(r.problems)})
    else:
        for c in fd.caps:
            p = c.pads[0]
            rows.append({"ref": p.ref, "kind": "pile cap", "type": c.type, "size": f"{c.x1 - c.x0:.0f} × {c.y1 - c.y0:.0f}",
                         "B": round(c.x1 - c.x0), "h": c.h, "bars": f"{c.n} pile{'s' if c.n > 1 else ''}; Y{c.bars[0]}-{c.bars[1]}", "under": p.ref,
                         "p_serv": round(p.gk + p.qk), "ok": c.ok, "calc": list(c.calc), "problems": list(c.problems)})
    for gb in fd.beams:
        rows.append({"ref": gb.name, "kind": "strap beam" if gb.kind == "strap" else "ground beam", "type": gb.type,
                     "size": f"{gb.width} × {gb.h}, {gb.length / 1000:.1f} m", "B": gb.width, "h": gb.h,
                     "bars": f"T {gb.top[0]}Y{gb.top[1]}, B {gb.bottom[0]}Y{gb.bottom[1]}, Y{gb.links[0]}-{gb.links[1]} links",
                     "under": "", "p_serv": 0, "ok": gb.ok, "calc": list(gb.calc), "problems": list(gb.problems)})
    dec = getattr(project, "decisions", None) or {}
    g = project.grid
    summary = {"boundary": list(dec.get("foundation_boundary") or []),
               "grid": [a.label for a in g.v] + [a.label for a in g.h] if g is not None else [],
               "walls": wall_beams(project),
               "system": fd.system, "chosen_by": fd.chosen_by, "choice": (getattr(project, "decisions", None) or {}).get("foundation_system", "auto"),
               "systems": [{"key": k, "label": v} for k, v in SYSTEMS.items()], "calc": list(fd.calc),
               "notes": list(dict.fromkeys(fd.notes)), "footprint": round(fd.footprint, 1), "covered": round(fd.covered, 1)}
    return summary, rows


def stair_elements(project, results: Optional[dict], basis) -> list:
    """Every stair type, read from the plans and designed in its scheme (BS 8110 section 3.10), for the Design step."""
    out_ = []
    from .detailing.stair import SCHEMES, find_stairs
    for st in find_stairs(project, results, basis):
        out_.append({
            "type": st.name, "kind": st.kind, "scheme": st.scheme, "key": st.key, "read": st.read,
            "schemes": [{"key": k, "label": v} for k, v in SCHEMES.items()], "spiral": st.spiral,
            "flights": [{"n": f.n, "risers": f.risers, "width": round(f.width), "span": f.span, "L": round(f.L),
                         "M": round(f.M, 1), "main": f"Y{f.main[0]}-{f.main[1]}" if f.main else "", "ok": f.ok,
                         "foot": f.foot.kind, "head": f.head.kind} for f in st.flights],
            "landings": [{"n": q["n"], "L": round(q["L"]), "M": round(q["M"], 1), "main": f"Y{q['main'][0]}-{q['main'][1]}"}
                         for q in st.landings],
            "count": len(st.zones), "at": [z[2] for z in st.zones], "waist": st.waist,
            "risers": st.n, "R": round(st.R, 1), "G": st.G, "pitch": round(st.pitch, 1), "L": round(st.L),
            "M": round(st.M, 1), "main": f"Y{st.main[0]}-{st.main[1]}" if st.main else "",
            "top": f"Y{st.top[0]}-{st.top[1]}" if st.top else "", "dist": f"Y{st.dist[0]}-{st.dist[1]}" if st.dist else "",
            "deflection": list(st.deflection), "ok": st.ok, "calc": list(st.calc), "problems": list(st.notes)})
    return out_


def _mesh(b) -> str:
    return f"Y{b[0]}-{b[1]}" if b else ""


def prepare(project, basis: DesignBasis) -> tuple:
    """(model, .std path) without running anything: for 'download the model' and 'open in STAAD'."""
    model = build_model(project, basis)
    text = write_std(model, basis, project.sheet.source.stem)
    base = project.sheet.source.stem.replace(" ", "_")
    # STAAD.Pro locks a model it has open: if the engineer has this one open there, write the model beside it under
    # another name rather than fail (the open copy is left as it is)
    for n in range(0, 50):
        std = work_dir(project) / (base + (f"_{n + 1}" if n else "") + ".std")
        try:
            std.write_text(text, encoding="ascii", errors="replace")
            return model, std
        except PermissionError:
            continue
    raise PermissionError(f"Could not write the STAAD model in {work_dir(project)}: every name is locked. Close the "
                          "models open in STAAD.Pro and try again.")


def analysis_choice() -> str:
    """ORACLE_ANALYSIS: "auto" (STAAD.Pro where installed, else a saved STAAD report of the same model, else Oracle's
    own frame analysis), "staad" (STAAD only) or "frame" (Oracle's own, even where STAAD is installed)."""
    v = os.environ.get("ORACLE_ANALYSIS", "auto").strip().lower()
    return v if v in ("auto", "staad", "frame") else "auto"


def saved_report(project, basis: DesignBasis) -> Optional[str]:
    """STAAD's report of a model identical to the one this design would analyse, if one was kept beside its .std."""
    try:
        text = write_std(build_model(project, basis), basis, project.sheet.source.stem)
    except ModelError:
        return None
    base = project.sheet.source.stem.replace(" ", "_")
    folder = work_dir(project)
    for std in sorted(folder.glob(base + "*.std")):
        anl = next((p for p in (std.with_suffix(".ANL"), std.with_suffix(".anl")) if p.exists()), None)
        try:
            if anl is not None and std.read_text(encoding="ascii", errors="replace") == text \
                    and anl.stat().st_mtime >= std.stat().st_mtime - 1:
                report = anl.read_text(encoding="latin-1", errors="replace")
                if "END OF THE STAAD.Pro RUN" in report:
                    return report
        except OSError:
            continue
    return None


def run(project, basis: DesignBasis, progress: Optional[Callable] = None, anl_text: Optional[str] = None) -> dict:
    """Analyse in STAAD and design. `anl_text` lets tests supply a report instead of running STAAD."""
    say = progress or (lambda *a: None)
    say("Building the analysis model", "")
    saved = None if anl_text is not None else saved_report(project, basis)
    model, std = prepare(project, basis)
    engine = "STAAD.Pro (report supplied)" if anl_text is not None else "STAAD.Pro"
    choice = analysis_choice()
    results = None
    if anl_text is None:
        if choice != "frame" and find_engine():
            say("STAAD.Pro is analysing the frame", f"{len(model['members'])} members, {len(model['nodes'])} joints")
            anl_text = run_engine(std, progress=lambda s: say("STAAD.Pro is analysing the frame", f"{s} s"))
        elif choice != "frame" and saved is not None:
            # no STAAD here, but STAAD has analysed exactly this model before: its report stands
            anl_text, engine = saved, "STAAD.Pro (saved report of this exact model)"
        elif choice == "staad":
            raise StaadError("STAAD.Pro was not found, and ORACLE_ANALYSIS asks for it.")
        else:
            from . import frame
            try:
                results = frame.analyse(model, basis, progress=say)
            except frame.FrameError as exc:
                raise ModelError(str(exc)) from exc
            engine = frame.ENGINE
    if results is None:
        say("Reading STAAD's results", "member forces and support reactions")
        results = parse_anl(anl_text)
    if results["errors"]:
        raise StaadError("STAAD reported errors: " + " | ".join(results["errors"][:3]))
    short = codes.info(codes.code_of(basis))["short"]
    say(f"Designing to {short}", "")
    out = design_all(project, basis, model, results)
    say("Designing the slabs, footings and stairs", short)
    out["elements"] = design_elements(project, basis, out)
    out["std"] = str(std)
    out["analysis_engine"] = engine
    results_path(project).write_text(to_json(out), encoding="utf-8")
    return out


def run_until_settled(project, progress: Optional[Callable] = None, rounds_max: int = 6) -> dict:
    """Analyse and design, then put the sizes the design needs into the GA and run again, until nothing changes (at
    most six rounds). The Design step's "Run" and the agent's run_design both come here."""
    say = progress or (lambda *a: None)
    out, changes, rounds = None, [], 0
    for rounds in range(1, rounds_max + 1):
        tag = f" (round {rounds})" if rounds > 1 else ""
        basis = DesignBasis.from_dict(project.basis)
        out = run(project, basis, progress=lambda st, d="": say(st + tag, d))
        say("Updating the GA" + tag, "the sizes the design needs")
        project.checkpoint()
        changed = update_ga(project, out, basis)
        if not changed:
            project.history.pop()                       # nothing to undo
            break
        changes += changed
        project.save()
    out["rounds"] = rounds
    out["ga_changes"] = changes
    return out


ALL_BAYS = 100                  # the ULS combination with every bay loaded; 101... are the pattern arrangements


def combinations(results: dict) -> list:
    """The ULS combinations in a report: 100 (all bays) and the patterns 101..., or 3 in a report written before
    pattern loading."""
    loads = sorted({load for _, load in results["ends"]})
    uls = [c for c in loads if c >= ALL_BAYS]
    return uls or [3]


def _moment_profile(member: dict, results: dict, reverse: bool, load: int = ALL_BAYS) -> list:
    """Sagging-positive moment (kNm) and |shear| (kN) at 0, 0.1 ... 0.9, 1 along a STAAD beam member, in the
    Oracle direction. STAAD's MOM-Z at the start and along the member is hogging-positive; at the end,
    sagging-positive."""
    mid = member["id"]
    ends = results["ends"].get((mid, load), [])
    secs = results["sections"].get((mid, load), {})
    if len(ends) < 2:
        return []
    (j1, f1), (j2, f2) = ends[0], ends[1]
    pts = [(0.0, -f1[5], abs(f1[1]))]
    for frac in sorted(secs):
        v = secs[frac]
        pts.append((frac, -v[4], abs(v[1])))
    pts.append((1.0, f2[5], abs(f2[1])))
    if reverse:
        pts = [(1.0 - f, m, v) for f, m, v in reversed(pts)]
    return pts


def design_all(project, basis: DesignBasis, model: dict, results: dict) -> dict:
    mat = basis.materials()
    res = project.analysis()
    by_oracle: dict = {}
    for m in model["members"]:
        by_oracle.setdefault((m["level"], m["kind"], m["oracle"]), []).append(m)
    levels_out = []
    counts = {"beams": 0, "columns": 0, "failed": 0}
    combos = combinations(results)
    decisions = getattr(project, "decisions", None) or {}
    for k, (lv, r) in enumerate(zip(project.levels, res)):
        beams_out, cols_out = [], []
        for b in r["beams"]:
            segs = by_oracle.get((k, "beam", b["id"]), [])
            profiles = {}
            for c in combos:                                # every ULS arrangement, for the envelope
                profile, offset = [], 0.0
                for seg in segs:
                    pts = _moment_profile(seg, results, False, c)
                    length = _length(model, seg)
                    profile += [(offset + f * length, mm, v) for f, mm, v in pts]
                    offset += length
                if profile:
                    profiles[c] = profile
            if not profiles:
                continue
            profile = profiles.get(ALL_BAYS) or profiles[min(profiles)]
            m_start = max(max(0.0, -pr[0][1]) for pr in profiles.values())
            m_end = max(max(0.0, -pr[-1][1]) for pr in profiles.values())
            m_span = max(max(0.0, max(q[1] for q in pr)) for pr in profiles.values())
            v_max = max(max(q[2] for q in pr) for pr in profiles.values())
            governs = {what: max(profiles, key=lambda c: fn(profiles[c])) for what, fn in (
                ("m_start", lambda pr: -pr[0][1]), ("m_span", lambda pr: max(q[1] for q in pr)),
                ("m_end", lambda pr: -pr[-1][1]))}
            envelope = [[round(x, 3), round(max(pr[n][1] for pr in profiles.values()), 1),
                         round(min(pr[n][1] for pr in profiles.values()), 1)]
                        for n, (x, _, _) in enumerate(profile) if all(len(pr) == len(profile) for pr in profiles.values())]
            allowed = b["key"] in decisions.get("links_150", [])
            link_min = LINK_EXCEPTION_SPACING if allowed else LINK_MIN_SPACING
            d = design_beam(b["span"], b["section"][0], b["section"][1], m_start, m_span, m_end, v_max, mat, b["continuous"],
                            link_min=link_min)
            question = None
            if not d.ok and not d.suggest:
                question = _beam_question(b, d, (m_start, m_span, m_end, v_max), mat, allowed,
                                          b["key"] in decisions.get("dismissed", []))
            beams_out.append({
                "id": b["id"], "key": b["key"], "from": b["from"], "to": b["to"], "span": b["span"], "section": b["section"],
                "forces": {"m_start": round(m_start, 1), "m_span": round(m_span, 1), "m_end": round(m_end, 1), "v": round(v_max, 1)},
                "diagram": [[round(x, 3), round(mm, 1)] for x, mm, _ in profile], "envelope": envelope,
                "shear": [[round(x, 3), round(v, 1)] for x, _, v in profile],
                "governs": governs if len(profiles) > 1 else None,
                "top_start": _bars(d.top_start), "bottom": _bars(d.bottom), "top_end": _bars(d.top_end),
                "links": {"dia": d.links[0], "spacing": d.links[1], "legs": d.links[2]} if d.links else None,
                "as_req": d.as_req, "d": round(d.d), "ok": d.ok, "ratio": d.ratio, "problems": d.problems, "calc": d.calc,
                "suggest": list(d.suggest) if d.suggest else None, "staad_members": [s["id"] for s in segs],
                "question": question, "links_allowed": LINK_EXCEPTION_SPACING if allowed else None})
            counts["beams"] += 1
            counts["failed"] += 0 if d.ok else 1
        for c in r["columns"]:
            segs = by_oracle.get((k, "column", c["id"]), [])
            if not segs:
                continue
            seg = segs[0]
            N = Mz = My = None
            curv = [1.0, 1.0]                               # M1/M2 about z and y: the least favourable of any arrangement
            for cmb in combos:                              # the largest axial load and moments of any arrangement
                ends = results["ends"].get((seg["id"], cmb), [])
                if len(ends) < 2:
                    continue
                (_, f1), (_, f2) = ends[0], ends[1]
                N = max(N or 0.0, f1[0], -f2[0])
                Mz = max(Mz or 0.0, abs(f1[5]), abs(f2[5]))
                My = max(My or 0.0, abs(f1[4]), abs(f2[4]))
                for n_, i in enumerate((5, 4)):
                    curv[n_] = min(curv[n_], _m1_m2(f1[i], f2[i]))
            if N is None:
                continue
            length = _length(model, seg) * 1000
            beam_depth = max((bb["section"][1] for bb in r["beams"] if c["ref"] in (bb["from"], bb["to"])), default=450)
            lo = max(length - beam_depth, 1000.0)
            # section = (along x, along y). STAAD's MOM-Z bends the column across its x dimension (local y is
            # global X for a vertical member), so x is the depth for Mz and y the depth for My
            sx, sy = c["section"][0], c["section"][1]
            # braced; top monolithic with the beams (end condition 2), foot pinned on the footing in the ground
            # storey (condition 3), BS 8110 Table 3.19
            beta = 0.95 if k == 0 else 0.85
            extra = {"m1m2": tuple(curv)} if _engine(mat).__name__.endswith("aci318") else {}
            d = design_column(N, Mz, My, sy, sx, lo, mat, beta_eff=beta, **extra)
            if d.suggest:
                short, long_ = d.suggest
                axis = c.get("long_axis") or ("x" if (sx > sy or (sx == sy and Mz >= My)) else "y")
                d.suggest = (long_, short) if axis == "x" else (short, long_)
            cols_out.append({
                "id": c["id"], "key": c["key"], "ref": c["ref"], "section": c["section"], "offset": c.get("offset") or [0, 0],
                "forces": {"N": round(N, 1), "Mx": round(Mz, 1), "My": round(My, 1)}, "length": round(length),
                "bars": _bars(d.bars), "links": {"dia": d.links[0], "spacing": d.links[1]} if d.links else None,
                "as_req": d.as_req, "slender": d.slender, "ok": d.ok, "ratio": d.ratio, "problems": d.problems, "calc": d.calc,
                "suggest": list(d.suggest) if d.suggest else None, "staad_member": seg["id"]})
            counts["columns"] += 1
            counts["failed"] += 0 if d.ok else 1
        plates = slab_moments(model, results, k)
        slabs_out = [{"id": sl["id"], "use": sl.get("use"), "plate": plates.get(sl["id"])} for sl in r["slabs"]]
        levels_out.append({"plan_id": lv.ga.plan_id, "name": f"{lv.ga.name} framing", "elevation": model["elevations"][k],
                           "beams": beams_out, "columns": cols_out, "slabs": slabs_out})
    reactions = []
    node_ref = {n: key for key, n in model["node_keys"].items()}
    g = project.grid
    for n in model["supports"]:
        _, i, j = node_ref[n].split("|")
        uls = results["reactions"].get(ALL_BAYS if ALL_BAYS in results["reactions"] else 3, {}).get(n)
        gk = results["reactions"].get(1, {}).get(n)
        qk = _add(results["reactions"].get(2, {}).get(n), results["reactions"].get(3, {}).get(n)) \
            if ALL_BAYS in results["reactions"] else results["reactions"].get(2, {}).get(n)
        reactions.append({"joint": n, "ref": g.ref(int(i), int(j)), "uls": _r(uls), "dead": _r(gk), "imposed": _r(qk)})
    counts["questions"] = sum(1 for lv in levels_out for x in lv["beams"] if x.get("question"))
    return {"format": FORMAT, "ran": datetime.now(timezone.utc).isoformat(timespec="seconds"), "basis": basis.to_dict(),
            "levels": levels_out, "reactions": reactions, "counts": counts, "notes": model["notes"][:20],
            "model": {"joints": len(model["nodes"]), "members": len(model["members"]), "supports": len(model["supports"]),
                      "plates": len(model.get("plates") or []), "patterns": [p_["name"] for p_ in model.get("patterns") or []]},
            "totals": {"dead": round(sum((x["dead"] or {}).get("fy", 0) for x in reactions)),
                       "imposed": round(sum((x["imposed"] or {}).get("fy", 0) for x in reactions)),
                       "uls": round(sum((x["uls"] or {}).get("fy", 0) for x in reactions))}}


def _m1_m2(a: float, b: float) -> float:
    """M1/M2 of a column from its two end moments as STAAD gives them (both ends in the member's local axes): the
    smaller over the larger, negative in single curvature. The member is in equilibrium, so end moments of opposite
    sign bend it in single curvature and of the same sign in double (the sign convention of ACI 318-19 cl 6.2.5.1)."""
    big = max(abs(a), abs(b))
    if big < 1e-6:
        return 0.0
    return min(abs(a), abs(b)) / big * (1.0 if a * b > 0 else -1.0)


def _beam_question(b: dict, d, forces, mat, allowed: bool, dismissed: bool) -> Optional[dict]:
    """A beam no standard section can carry is the engineer's call, not Oracle's: the question to ask, with what
    each answer would mean. None when the engineer has already said to leave it."""
    if dismissed:
        return None
    m_start, m_span, m_end, v_max = forces
    options = []
    links = any("links closer than" in p for p in d.problems)
    if links and not allowed:
        for bb, hh in beam_sizes(225, 300):
            t = design_beam(b["span"], bb, hh, m_start, m_span, m_end, v_max, mat, b["continuous"], suggest=False,
                            link_min=LINK_EXCEPTION_SPACING)
            if t.ok:
                options.append({"id": "allow150", "section": [bb, hh],
                                "label": f"Allow R10 links at {LINK_EXCEPTION_SPACING} mm for this beam; it would then be {bb} × {hh}"})
                break
    options += [{"id": "ga", "label": "I'll change the GA (a column to shorten the span, or a beam to share the load)"},
                {"id": "leave", "label": "Leave it failing for now"}]
    why = d.problems[0] if d.problems else "It does not pass."
    return {"kind": "links" if links else "section", "options": options,
            "text": f"{b['id']} ({b['from']}–{b['to']}, {b['span'] / 1000:.2f} m) fails even at {b['section'][0]} × "
                    f"{b['section'][1]}, and no larger standard section works. {why}"}


def _add(a, b):
    if not a or not b:
        return a or b
    return [x + y for x, y in zip(a, b)]


def slab_moments(model: dict, results: dict, level: int) -> dict:
    """Each slab panel's plate moments from STAAD, over every ULS arrangement, as Wood-Armer design moments
    (kNm/m): the largest sagging for bars along x and along y, and the largest hogging along each of its
    edges (x-bars at the W and E edges, y-bars at S and N), taken from the plates next to that edge."""
    elements = results.get("elements") or {}
    if not elements:
        return {}
    combos = sorted({load for _, load in elements if load >= ALL_BAYS}) or sorted({load for _, load in elements})
    panels: dict = {}
    for pl in model.get("plates", []):
        if pl["level"] == level:
            panels.setdefault(pl["panel"], []).append(pl)
    out = {}
    for pid, pls in panels.items():
        xs = [pl["centre"][0] for pl in pls]
        ys = [pl["centre"][1] for pl in pls]
        x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
        sag = {"x": 0.0, "y": 0.0}
        hog = {"W": 0.0, "E": 0.0, "S": 0.0, "N": 0.0}
        for pl in pls:
            cx, cy = pl["centre"]
            for c in combos:
                v = elements.get((pl["id"], c))
                if v is None:
                    continue
                mx, my, mxy = v
                sag["x"] = max(sag["x"], mx + abs(mxy))
                sag["y"] = max(sag["y"], my + abs(mxy))
                top_x, top_y = max(0.0, -(mx - abs(mxy))), max(0.0, -(my - abs(mxy)))
                if abs(cx - x0) < 1:
                    hog["W"] = max(hog["W"], top_x)
                if abs(cx - x1) < 1:
                    hog["E"] = max(hog["E"], top_x)
                if abs(cy - y0) < 1:
                    hog["S"] = max(hog["S"], top_y)
                if abs(cy - y1) < 1:
                    hog["N"] = max(hog["N"], top_y)
        out[pid] = {"sag": {k: round(v, 2) for k, v in sag.items()}, "hog": {k: round(v, 2) for k, v in hog.items()},
                    "plates": len(pls)}
    return out


def _length(model: dict, m: dict) -> float:
    a, b = model["nodes"][m["n1"] - 1], model["nodes"][m["n2"] - 1]
    return sum((p - q) ** 2 for p, q in zip(a, b)) ** 0.5


def _bars(pick) -> Optional[dict]:
    if not pick or not pick[0]:
        return None
    return {"n": pick[0], "dia": pick[1], "area": round(pick[2]), "text": bars_text(pick[0], pick[1])}


def _r(v) -> Optional[dict]:
    if not v:
        return None
    return {"fx": round(v[0], 1), "fy": round(v[1], 1), "fz": round(v[2], 1), "mx": round(v[3], 1), "my": round(v[4], 1),
            "mz": round(v[5], 1)}


def apply_suggestions(project, results: dict) -> int:
    """Put every failed member's suggested section into the GA as an engineer size, ready to re-run."""
    n = 0
    for lvr in results.get("levels", []):
        try:
            lv = project.level(lvr["plan_id"])
        except KeyError:
            continue
        for item in lvr["beams"] + lvr["columns"]:
            if not item["ok"] and item.get("suggest"):
                lv.ga.set_size(item["key"], item["suggest"], "design")
                n += 1
    return n


def update_ga(project, results: dict, basis) -> list:
    """Put the sizes the design needs into the GA (sized by "design"): the next standard section for every
    member that fails, and the thickness every slab panel needs. Sizes only ever grow here. Returns what
    changed, as readable lines."""
    from .detailing.slab import design_slabs
    changed = []
    for lvr in results.get("levels", []):
        try:
            lv = project.level(lvr["plan_id"])
        except KeyError:
            continue
        for item in lvr["beams"] + lvr["columns"]:
            if not item["ok"] and item.get("suggest") and list(item["suggest"]) != list(item["section"]):
                lv.ga.set_size(item["key"], item["suggest"], "design")
                changed.append(f"{item['id']}: {'×'.join(map(str, item['section']))} → {'×'.join(map(str, item['suggest']))}")
    analysis = project.analysis()
    for k, panels in design_slabs(project, results, basis, analysis):
        ga = project.levels[k].ga
        for p in panels:
            if p.h > p.h_ga:
                ga.set_size(f"slab:{p.id}", [p.h, p.h], "design")
                changed.append(f"slab {p.id}: {p.h_ga} → {p.h} mm")
    return changed


__all__ = ["run", "update_ga", "prepare", "load_results", "apply_suggestions", "ModelError", "StaadError", "DesignBasis"]
