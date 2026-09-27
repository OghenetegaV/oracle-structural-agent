"""Oracle Studio — House Style of the Detail Drawings

Purpose:
    The office's drawing conventions, taken from its own sample drawings (sample_details_dwg): layer names,
    colours, lineweights and linetypes; text styles and fonts; the dimension style; and the sizes of text and
    symbols on the printed sheet. Every detail drawing installs these and draws with them, so Oracle's drawings
    look like the office's.

    Source so far: "slab-reinforcement-detail-and-BBS.dwg" (slab plan with top and bottom bars together, the
    sections, and the "QUANTITY TABLE" bar bending schedule). Sizes there are model millimetres for a 1:100
    print; here they are stored as printed millimetres (model / 100).

Role in Oracle:
    Shared by oracle.studio.detailing.sheet and the drawing modules.

Dependencies:
    None (ezdxf through sheet).

Consumers:
    oracle.studio.detailing.sheet, slab (and the other detail drawings as their samples arrive).

Status:
    Oracle Studio (detailing).
"""

from __future__ import annotations

# name: (ACI colour, lineweight in 1/100 mm (-3 = default), linetype)
LAYERS = {
    "Axis Line(Dir 1)": (8, -3, "CENTER2"),         # grid lines
    "S-GRID-IDEN": (1, 9, "CONTINUOUS"),            # grid bubbles and their labels
    "Columns": (3, -3, "CONTINUOUS"),               # columns: outline and solid fill
    "Beam Line": (2, -3, "HIDDEN2"),                # beam edges below the slab
    "SLAB OUTLINE": (7, 15, "CONTINUOUS"),          # free slab edges, voids
    "S-STRS": (31, 9, "CONTINUOUS"),                # stairs
    "BOTTOM BAR": (1, -3, "CONTINUOUS"),            # bottom bars (red)
    "TOP BARS": (3, -3, "CONTINUOUS"),              # top bars (green)
    "RBarSpanLines": (250, 5, "CONTINUOUS"),        # span (distribution) lines, which are also the label leaders
    "RBar_TOP": (96, 30, "CONTINUOUS"),             # the dot where a span line meets its bar
    "RBarLabel_BOT": (7, 9, "CONTINUOUS"),          # bar labels and bar counts
    "G-ANNO-TEXT": (231, 9, "CONTINUOUS"),          # drawing titles
    "text": (7, -3, "CONTINUOUS"),                  # section marks
    "CALLOUT TEXT": (7, 15, "CONTINUOUS"),          # section labels and dimensions
    "Section Small Text": (5, -3, "CONTINUOUS"),    # bar marks in sections
    "REINFORCEMENT": (1, 30, "CONTINUOUS"),         # bars in sections
    # beams (from the office's beam sample)
    "Front Elevation Line": (40, -3, "CONTINUOUS"),     # beam and column outline in elevation
    "Beam Line(D)": (2, -3, "CONTINUOUS"),              # concrete in section
    "Rebar Line": (1, -3, "CONTINUOUS"),                # main bars (red)
    "Link Line": (3, -3, "CONTINUOUS"),                 # links (green)
    "Leader Line": (5, -3, "CONTINUOUS"),               # leaders and their solid arrows
    "Rebar Label": (6, -3, "CONTINUOUS"),               # bar labels (magenta) "2Y16-10"
    "Top Rebar Label": (6, -3, "CONTINUOUS"),
    "Link Label": (3, -3, "CONTINUOUS"),                # link labels (green) "22x1Y10-3-200"
    "Dimension Line": (5, -3, "CONTINUOUS"),            # dimensions (blue)
    "Break Line": (5, -3, "CONTINUOUS"),
    "Axis Line(Dir 2)": (150, -3, "CENTER2"),           # grid lines in elevation (blue)
    "Axis Circle(Dir 2)": (150, -3, "CONTINUOUS"),
    "Axis Label(Dir 1)": (7, -3, "CONTINUOUS"),
    "Section Line": (1, -3, "CONTINUOUS"),              # section flags (red)
    "Section Label": (1, -3, "CONTINUOUS"),
    "beam name": (7, -3, "CONTINUOUS"),
    "Quantity Table Line": (161, -3, "CONTINUOUS"),
    "Quantity Table Title": (1, -3, "CONTINUOUS"),
    "Quantity Table Text": (250, -3, "CONTINUOUS"),
    "Quantity Table Header": (1, -3, "CONTINUOUS"),
    "Quantity Table Rebar Line": (112, -3, "CONTINUOUS"),
}

# name: (font file, width factor)
TEXT_STYLES = {
    "RBarLabel_BOT": ("isocp.shx", 0.8),            # bar labels "24Y12-25-200-(B1)" and counts "(24)"
    "Arial_1": ("arial.ttf", 1.0),                  # grid labels
    "Arial_B": ("arialbd.ttf", 1.0),                # titles
    "Times New Roman": ("times.ttf", 1.0),          # column marks "C1"
    "Century Gothic_2": ("GOTHIC.TTF", 0.8),        # dimension text
    "Quantity Table Title": ("ARIALN.TTF", 1.0),
    "Quantity Table Text": ("ARIALN.TTF", 1.0),
    "Quantity Table Header": ("ARIALN.TTF", 1.0),
    "Section Small Text": ("ARIALN.TTF", 1.0),
    "Rebar Label": ("ARIALN.TTF", 1.0),             # section titles
    "PDF Stylus BT": ("stylu.ttf", 0.8),            # bar labels in sections
    "TEXT": ("bgothl.ttf", 1.0),                    # section marks "A"
    "Rebar Label ARIALN": ("ARIALN.TTF", 1.0),      # beam bar, link and section labels
    "Axis Label(Dir 1)": ("ARIALNB.TTF", 1.0),      # grid labels in elevation
    "Beam Label": ("ARIALN.TTF", 1.0),              # beam titles "F.F BEAM 01 (225x450)"
}

# beams, printed mm at 1:50 (the sample's model sizes / 50)
BEAM_SIZE = {"label": 2.0, "grid_text": 1.25, "grid_bubble_r": 1.5, "dim_text": 2.0, "beam_name": 4.0, "group_title": 10.0,
             "section_label": 2.0, "arrow": 1.2}

DIMSTYLE = "Linear_-_2_25mm_Trebuchet_MS"          # oblique ticks, Century Gothic text

# printed sizes, mm (the sample's model sizes / 100)
SIZE = {
    "bar_label": 1.40, "bar_count": 1.75, "grid_text": 2.40, "grid_bubble_r": 2.25, "column_mark": 1.50,
    "dim_text": 2.35, "dot_r": 0.45, "tick_stop": 1.75, "tick_arm": 0.98, "sheet_title": 20.0, "plan_title": 7.29,
    "section_mark": 3.58, "section_title": 3.0, "section_label": 2.2, "section_mark_no": 1.8, "section_dim": 1.8,
    "table_title": 2.6, "table_header": 2.2, "table_text": 2.0, "table_small": 1.4,
}

COLOUR = {"bottom": 1, "top": 3, "title": 3, "plan_title": 1, "table_value": 4, "table_label": 1}

UNIT_WEIGHT = {10: 0.617, 12: 0.888, 16: 1.58, 20: 2.47, 25: 3.85, 32: 6.31}      # kg/m, as in the office's table
