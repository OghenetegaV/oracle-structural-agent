"""Oracle Studio — Imposed Loads by Use

Purpose:
    The imposed floor load of every slab panel from what the floor is used for, to BS 6399-1:1996 Table 1.
    Each bay of slab takes its use from the room names written on the architectural plan of that floor
    (a "Bathroom" is a toilet area, a "Corridor" a communal circulation area, and so on), or from the
    engineer's choice; a panel spanning several uses is designed for the heaviest.

Role in Oracle:
    Feeds the GA analysis (oracle.studio.ga: each slab panel's use), the STAAD model (oracle.studio.staad:
    the plate pressures and the pattern load cases) and the slab design (oracle.studio.detailing.slab).

Dependencies:
    None.

Consumers:
    oracle.studio.ga, staad, detailing.slab, server, web (through the project snapshot).

Status:
    Oracle Studio (design).
"""

from __future__ import annotations

import re
from typing import Optional

# key: (label, qk kN/m² or None for "from the design basis", the words in a room name that mean it, BS 6399-1 note)
USES = {
    "bedroom": ("Bedrooms and dormitories", 1.5, ("bedroom", "bed room", "dormitor", "dorm", "sleeping", "hostel room",
                                                  "master", "guest room", "room "), "Table 1 A2"),
    "toilet": ("Toilets and bathrooms", 2.0, ("toilet", "wc", "w.c", "w/c", "bath", "shower", "conv", "lavator", "ensuite",
                                             "en-suite", "en suite", "urinal", "wash"), "Table 1 A4"),
    "circulation": ("Corridors, stairs, landings, foyers", 3.0, ("corridor", "passage", "lobby", "foyer", "hall", "landing",
                                                                "stair", "porch", "entrance", "circulation", "walkway"),
                    "Table 1 A (communal areas)"),
    "communal": ("Common rooms, lounges, dining, kitchens, laundries", 3.0, ("common", "lounge", "dining", "kitchen",
                                                                            "laundry", "canteen", "cafeteria", "recreation",
                                                                            "tv room", "reading", "study", "prayer", "gym"),
                 "Table 1 A6 / C1"),
    "office": ("Offices", 2.5, ("office", "porter", "reception", "admin", "warden", "matron", "security"), "Table 1 B1"),
    "store": ("Stores", 5.0, ("store", "storage", "archive", "pantry"), "Table 1 E (2.4 per metre of height, 2.1 m)"),
    "plant": ("Plant rooms and tanks", 7.5, ("plant", "tank", "generator", "pump", "boiler", "switch"), "Table 1 E"),
    "balcony": ("Balconies and terraces", 3.0, ("balcony", "veranda", "verandah", "terrace"), "Table 1 A7 (communal)"),
    "roof": ("Roof slab", None, (), "BS 6399-3"),
    "default": ("Not labelled (design basis imposed load)", None, (), ""),
}
ORDER = ["bedroom", "toilet", "office", "circulation", "communal", "balcony", "store", "plant", "roof", "default"]


def classify(text: str) -> Optional[str]:
    """The use a room name stands for, or None when it names nothing Studio knows."""
    t = " " + re.sub(r"[^a-z0-9./ -]", " ", text.lower()) + " "
    best = None
    for key in ORDER:
        for word in USES[key][2]:
            if word in t:
                if best is None or (USES[key][1] or 0) > (USES[best][1] or 0):
                    best = key
                break
    return best


def qk(use: str, basis) -> float:
    """The characteristic imposed load of a use, kN/m²."""
    if use == "roof":
        return float(basis.roof_imposed)
    value = USES.get(use, USES["default"])[1]
    return float(basis.imposed if value is None else value)


def heaviest(uses, basis=None) -> str:
    """The use with the largest imposed load (the one a panel spanning several is designed for)."""
    uses = [u for u in uses if u]
    if not uses:
        return "default"

    def load(u):
        v = USES.get(u, USES["default"])[1]
        return v if v is not None else (qk(u, basis) if basis is not None else 1.5)
    return max(uses, key=lambda u: (load(u), -ORDER.index(u) if u in ORDER else 0))


def label(use: str) -> str:
    return USES.get(use, USES["default"])[0]


def table() -> list:
    """For the interface: [{key, label, qk, note}], qk None where it comes from the design basis."""
    return [{"key": k, "label": USES[k][0], "qk": USES[k][1], "note": USES[k][3]} for k in ORDER]
