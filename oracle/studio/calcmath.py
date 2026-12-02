"""Oracle Studio — Calculation Lines as Mathematics

Purpose:
    Turns a line of the design's calculation ("K = M/(fcu b d²) = 0.104 ≤ 0.156, z = 481 mm") into typeset
    mathematics for the calculation sheets: symbols in italic with their subscripts (f_cu, A_s,req, l_e, β_sx),
    fractions stacked, relations and operators as mathematical signs (≤, ×, →), units upright and set off by a thin
    space, the words around the working left as words. matplotlib's own mathematics typesetter draws the result
    (the TeX notation it reads), so nothing beyond matplotlib is needed.

Role in Oracle:
    Used by oracle.studio.calcsheets for every calculation line.

Dependencies:
    None (the result is a string for matplotlib's mathtext).

Consumers:
    oracle.studio.calcsheets, tests.

Status:
    Oracle Studio.

Migration/Notes:
    A line is cut into clauses at ", ", "; " and ": "; a clause holding a relation (=, ≤, ≥, <, >, →) is typeset from
    its first symbol on, the words before it kept as words; anything in brackets that reads as words (three letters
    or more) stays words. A clause that cannot be read as mathematics stays as it is: the sheets never fail on a
    line, at worst a line is set as plain text.
"""

from __future__ import annotations

import re

# symbols as the design writes them -> TeX (longest first)
SYMBOLS = [
    ("As,req", r"A_{s,req}"), ("As,min", r"A_{s,min}"), ("As,max", r"A_{s,max}"), ("As,prov", r"A_{s,prov}"),
    ("Asv/sv", r"A_{sv}/s_{v}"), ("Asc", r"A_{sc}"), ("Asv", r"A_{sv}"), ("As", r"A_{s}"),
    ("fcu", r"f_{cu}"), ("fyv", r"f_{yv}"), ("fy", r"f_{y}"), ("fs", r"f_{s}"),
    ("βsx", r"\beta_{sx}"), ("βsy", r"\beta_{sy}"), ("βvx", r"\beta_{vx}"), ("βvy", r"\beta_{vy}"),
    ("emin", r"e_{min}"), ("lex", r"l_{ex}"), ("ley", r"l_{ey}"), ("le", r"l_{e}"), ("lo", r"l_{o}"),
    ("lx", r"l_{x}"), ("ly", r"l_{y}"), ("Mx'", r"M_{x}'"), ("My'", r"M_{y}'"), ("Mx", r"M_{x}"), ("My", r"M_{y}"),
    ("Gk", r"G_{k}"), ("Qk", r"Q_{k}"), ("gk", r"g_{k}"), ("qk", r"q_{k}"), ("Nu", r"N_{u}"), ("sv", r"s_{v}"),
    ("vc", r"v_{c}"), ("p_ult", r"p_{ult}"), ("p_serv", r"p_{serv}"), ("pLy", r"p\,L_{y}"), ("pLx", r"p\,L_{x}"),
]
# Eurocode 2's symbols (ec2, ec2_slab, ec2_foundation, ec2_stair): matched longest first with the others
SYMBOLS += [
    ("VRd,max", r"V_{Rd,max}"), ("vRd,max", r"v_{Rd,max}"), ("VRd,c", r"V_{Rd,c}"), ("vRd,c", r"v_{Rd,c}"),
    ("VEd", r"V_{Ed}"), ("vEd", r"v_{Ed}"), ("NEd", r"N_{Ed}"), ("MEdx", r"M_{Ed,x}"), ("MEdy", r"M_{Ed,y}"),
    ("MRdx", r"M_{Rd,x}"), ("MRdy", r"M_{Rd,y}"), ("MEd", r"M_{Ed}"), ("M0Ed,x", r"M_{0Ed,x}"), ("M0Ed,y", r"M_{0Ed,y}"),
    ("M0Ed", r"M_{0Ed}"), ("M02", r"M_{02}"), ("M2", r"M_{2}"), ("fck", r"f_{ck}"), ("fcd", r"f_{cd}"),
    ("fctm", r"f_{ctm}"), ("fctd", r"f_{ctd}"), ("fyk", r"f_{yk}"), ("fywd", r"f_{ywd}"), ("fyd", r"f_{yd}"),
    ("fbd", r"f_{bd}"), ("αcc", r"\alpha_{cc}"), ("γc", r"\gamma_{c}"), ("γs", r"\gamma_{s}"), ("ρl", r"\rho_{l}"),
    ("λlim", r"\lambda_{lim}"), ("εyd", r"\varepsilon_{yd}"), ("φef", r"\phi_{ef}"), ("θi", r"\theta_{i}"),
    ("Kφ", r"K_{\phi}"), ("Kr", r"K_{r}"), ("Asw/s", r"A_{sw}/s"), ("Asw", r"A_{sw}"), ("Ac", r"A_{c}"),
    ("l0", r"l_{0}"), ("e0", r"e_{0}"), ("e2", r"e_{2}"), ("ei", r"e_{i}"), ("u0", r"u_{0}"), ("lb,rqd", r"l_{b,rqd}"),
    ("leff", r"l_{eff}"), ("ρw,min", r"\rho_{w,min}"), ("fywk", r"f_{ywk}"), ("σgd", r"\sigma_{gd}"),
    ("fctd,pl", r"f_{ctd,pl}"), ("αct,pl", r"\alpha_{ct,pl}"), ("fctk,0.05", r"f_{ctk,0.05}"), ("hF", r"h_{F}"),
]
# ACI 318's symbols (aci318, aci_slab, aci_foundation, aci_stair)
SYMBOLS += [
    ("f'c", r"{f_{c}^{\prime}}"), ("fyt", r"f_{yt}"), ("Rn", r"R_{n}"), ("Vu", r"V_{u}"), ("Vc", r"V_{c}"), ("Vs", r"V_{s}"),
    ("Vn", r"V_{n}"), ("vu", r"v_{u}"), ("φvc", r"\phi v_{c}"), ("φVc", r"\phi V_{c}"), ("φVn", r"\phi V_{n}"),
    ("φMn", r"\phi M_{n}"), ("φPo", r"\phi P_{o}"), ("φBn", r"\phi B_{n}"), ("Av,min/s", r"A_{v,min}/s"),
    ("Av/s", r"A_{v}/s"), ("Av,min", r"A_{v,min}"), ("Pu", r"P_{u}"), ("Pc", r"P_{c}"), ("Po", r"P_{o}"),
    ("Pn", r"P_{n}"), ("Pnx", r"P_{nx}"), ("Pny", r"P_{ny}"), ("Mu,x", r"M_{u,x}"), ("Mu,y", r"M_{u,y}"),
    ("Mu", r"M_{u}"), ("Mn", r"M_{n}"), ("Mc", r"M_{c}"), ("Ma", r"M_{a}"), ("Mcr", r"M_{cr}"), ("Mm", r"M_{m}"),
    ("M2,min", r"M_{2,min}"), ("M1/M2", r"M_{1}/M_{2}"), ("M0", r"M_{0}"), ("Ec", r"E_{c}"), ("Ig", r"I_{g}"),
    ("Icr", r"I_{cr}"), ("Ie", r"I_{e}"), ("β1", r"\beta_{1}"), ("εty", r"\varepsilon_{ty}"),
    ("εcu", r"\varepsilon_{cu}"), ("εt", r"\varepsilon_{t}"), ("λs", r"\lambda_{s}"), ("λΔ", r"\lambda_{\Delta}"),
    ("Δi", r"\Delta_{i}"), ("ρw", r"\rho_{w}"), ("Cm", r"C_{m}"), ("βdns", r"\beta_{dns}"),
    ("(EI)eff", r"(EI)_{eff}"), ("klu/r", r"kl_{u}/r"), ("klu", r"kl_{u}"), ("lu", r"l_{u}"), ("bo", r"b_{o}"),
    ("bw", r"b_{w}"), ("wu", r"w_{u}"), ("qu", r"q_{u}"), ("ld", r"l_{d}"), ("ln", r"l_{n}"), ("Ag", r"A_{g}"),
    ("Ast,min", r"A_{st,min}"), ("Ast", r"A_{st}"), ("fr", r"f_{r}"), ("dtie", r"d_{tie}"), ("db", r"d_{b}"),
    ("A1", r"A_{1}"), ("A2", r"A_{2}"), ("Sm", r"S_{m}"), ("hmin", r"h_{min}"),
]
SYMBOLS.sort(key=lambda st: -len(st[0]))               # the longest first ("VRd,max" before "VRd,c", "As,req" before "As")
SYMBOL_WORDS = {w for w, _t in SYMBOLS}
GREEK = {"β": r"\beta", "φ": r"\phi", "γ": r"\gamma", "θ": r"\theta", "α": r"\alpha", "ρ": r"\rho", "λ": r"\lambda",
         "δ": r"\delta", "σ": r"\sigma", "τ": r"\tau", "μ": r"\mu", "Δ": r"\Delta", "ε": r"\varepsilon", "ν": r"\nu",
         "η": r"\eta"}
SIGNS = {"≤": r" \leq ", "≥": r" \geq ", "×": r" \times ", "·": r" \cdot ", "−": "-", "→": r" \rightarrow ",
         "->": r" \rightarrow ", "<=": r" \leq ", ">=": r" \geq ", "√": r"\sqrt", "±": r"\pm ", "½": r"\frac{1}{2}",
         "¼": r"\frac{1}{4}", "°": r"^{\circ}", "⁴": r"^{4}", "⁶": r"^{6}"}
UNITS = ["MPa", "kNm/m", "kN/m²", "kN/m³", "kN/m", "kNm", "kN", "N/mm²", "mm²/mm", "mm²/m", "mm²", "m²", "mm", "m"]
_UNIT_RE = re.compile(r"(?<=\d)\s?(" + "|".join(re.escape(u) for u in UNITS) + r")(?![\w²³])")
_REL = re.compile(r"(=|≤|≥|<|>|→|->)")


def _unit(u: str) -> str:
    return r"\,\mathrm{" + u.replace("²", "^{2}").replace("³", "^{3}") + "}"


def _symbols(s: str) -> str:
    """The design's symbols as TeX: a symbol on its own or straight after a number ("1.4gk", "0.5vc"), never the
    letters inside a longer word (fy, not the fy of fyv)."""
    out, i = [], 0
    while i < len(s):
        for word, tex in SYMBOLS:
            if s.startswith(word, i):
                before = s[i - 1] if i else " "
                after = s[i + len(word)] if i + len(word) < len(s) else " "
                if not (before.isalpha() or before == "_") and not (after.isalpha() or after == "_"):
                    out.append(tex)
                    i += len(word)
                    break
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def to_tex(expr: str) -> str:
    """One piece of working as TeX (without the dollar signs)."""
    t = expr.strip()
    t = t.replace("u₀", "u_{0}").replace("^¼", "^{1/4}").replace("^½", "^{1/2}")
    t = t.replace("%", r"\%")
    t = re.sub(r"√\(([^()]+)\)", r"\\sqrt{\1}", t)
    t = re.sub(r"\^\(([^()]+)\)", r"^{\1}", t)                  # a power over a bracket: "^(1/3)"       # a root over a bracket: "√(3σgd/fctd,pl)"
    t = _UNIT_RE.sub(lambda m: _unit(m.group(1)), t)
    # fractions: X/(Y) and (X)/(Y)
    t = re.sub(r"\(([^()]+)\)/\(([^()]+)\)", r"\\frac{\1}{\2}", t)
    t = re.sub(r"([A-Za-zβφγεσλρθαν_'\d.]+)/\(([^()]+)\)", r"\\frac{\1}{\2}", t)
    t = _symbols(t)
    # a root over the term after it ("√fck", "√12", "√n"): the term in braces
    t = re.sub(r"√((?:\\[a-z]+\s?)?[A-Za-z0-9.]+(?:_\{[^}]*\})?)", r"\\sqrt{\1}", t)
    for k, v in GREEK.items():
        t = t.replace(k, v + " ")
    for k, v in sorted(SIGNS.items(), key=lambda kv: -len(kv[0])):
        t = t.replace(k, v)
    t = t.replace("²", "^{2}").replace("³", "^{3}").replace("⁴", "^{4}")
    # words of three letters or more left inside the working stay upright (not italic letters multiplied)
    t = re.sub(r"(?<![\\{_^A-Za-z])([A-Za-z]{3,}|at|of|to|in|on|or|by|is|as)(?![A-Za-z}])", r"\\mathrm{\1}", t)
    # a thin space where two terms meet ("0.87 f_y z")
    t = re.sub(r"(?<=[\w}])\s+(?=[\w\\])", r"\\,", t)
    t = re.sub(r"\s+", " ", t)
    return t


def _clause(c: str) -> str:
    """A clause: its words as words, its working from the first symbol of its first relation on as mathematics."""
    m = _REL.search(c)
    if not m:
        return _plain(c)
    head = c[: m.start()].rstrip()
    # the left side of the relation: the last token before it, with a number before a unit ("90 kN/m²")
    tok = re.search(r"((?:-?\d[\d.]*\s)?[^\s]+(?:\s?\([^()]*\))?)$", head)
    lead = head[: tok.start()] if tok else ""
    if tok and tok.group(1)[:1].isalpha() and tok.group(1) not in SYMBOL_WORDS and len(tok.group(1)) > 3 \
            and not re.search(r"[_/'(]", tok.group(1)):
        # a word before the relation ("required = 1083"): take the symbol before it into the working too
        prev = re.search(r"(\S+)\s+$", lead)
        if prev and prev.group(1) in SYMBOL_WORDS:
            lead = lead[: prev.start()]
    if lead and not lead.endswith(" "):
        lead += " "
    work = c[len(lead):]
    tail = ""
    # a trailing bracket of words ("(braced, Table 3.19, pinned foot)", "(BS 6399-1)") stays words
    tm = re.search(r"\s\(([^()]*)\)\s*$", work)
    if tm and re.search(r"[A-Za-z]{2,}", tm.group(1)) and not re.search(r"[=≤≥]", tm.group(1)) \
            and not any(w in SYMBOL_WORDS for w in re.findall(r"[A-Za-z]+", tm.group(1))):
        tail = work[tm.start():]
        work = work[: tm.start()]
    # after an arrow, what is chosen ("→ Y12 at 125 (905 mm²/m)") is words
    am = re.search(r"(→|->)\s*", work)
    if am and re.match(r"\d*[YRT]\d", work[am.end():]):
        tail = " " + work[am.end():] + tail
        work = work[: am.end()]
    # words after the last number ("... ≤ 15: short", "... 1000 mm square") stay words (the design's symbols do not)
    wm = re.search(r"(\d|\})(\s+([A-Za-z][a-z]{2,})\b.*)$", work)
    if wm and wm.group(3) not in SYMBOL_WORDS:
        tail = wm.group(2) + tail
        work = work[: wm.start(2)]
    if not work.strip() or not _REL.search(work):
        return _plain(c)
    return _plain(lead) + "$" + to_tex(work) + "$" + _plain(tail)


def _plain(s: str) -> str:
    """Words for mathtext: outside the dollar signs everything is set as it is, but a dollar sign."""
    return s.replace("$", r"\$")


def _split(line: str) -> list:
    """The line's clauses with the separator after each, cut at ", ", "; " and ": " outside brackets only."""
    out, depth, start, i = [], 0, 0, 0
    while i < len(line):
        ch = line[i]
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        if depth == 0 and ch in ",;:" and i + 1 < len(line) and line[i + 1] == " ":
            out.append((line[start:i], ch + " "))
            start = i + 2
            i += 2
            continue
        i += 1
    out.append((line[start:], ""))
    return out


def line_to_math(line: str) -> str:
    """A calculation line as a string for matplotlib's mathtext: words and $mathematics$ together."""
    out = []
    for part, sep in _split(line):
        out.append(_clause(part) if part else "")
        out.append(sep)
    return "".join(out).replace("$$", "")


def check(s: str) -> bool:
    """Whether matplotlib can typeset the string."""
    try:
        from matplotlib.font_manager import FontProperties
        from matplotlib.textpath import TextToPath
        TextToPath().get_text_width_height_descent(s, FontProperties(size=8), ismath=True)
        return True
    except Exception:                                   # noqa: BLE001 - any failure: set as words
        return False
