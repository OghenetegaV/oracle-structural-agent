---
name: general-arrangement
description: How Oracle Studio draws the structural general arrangement (GA) of every framing level in the office's house style: grid, columns by type, beams by their detail-drawing names, slab panels by type with span arrows and thickness, stairs and bays without a slab. Use when producing, checking or changing the GA sheets (S-010).
---

# General arrangement

Implemented in `oracle/studio/detailing/arrangement.py`. The drawing follows the office's sample `sample_details_dwg/1st-floor-and-roof-general-arrangemen-drawings.dwg`, and the detailing-conventions skill (`oracle/studio/skills/detailing-conventions/SKILL.md`).

## The sheets

- One sheet per framing level on the office's A3 sheet, titled in the title block and under the plan in red Arial Bold: "FIRST FLOOR GENERAL ARRANGEMENT", "ROOF GENERAL ARRANGEMENT".
- One scale for every level: the largest (1:100 on A3 or smaller) at which the plan, its bubbles, dimensions and title fit.

## What is drawn

- **Grid:**
  - CENTER2 grid lines beyond the plan;
  - red bubbles at both ends of every line (Arial);
  - the bay dimensions on all four sides, in the office's oblique-tick style.
- **Columns:**
  - solid green where the column rises above the level;
  - outlined where it stops at the level;
  - the column's type (C1 …, as on the column details) beside it in Times New Roman.
- **Beams:**
  - both edges at the beam's width, yellow;
  - the beam drawing's name along each run: `F.F BEAM 01 (225x450)`, with `/` for a change of depth, the level's initials first (`R.` for the roof);
  - the numbers are the beam drawing's (`beam.beam_groups`), so the GA and the details always agree;
  - where the full name is longer than the run, it shortens to `B01 (225x450)`, then `B01`.
- **Slabs:**
  - each panel is labelled by type in blue: `1 PANEL 3` (the level's number, then the type; panels of the same size, thickness and span are one type);
  - its span arrows: both ways for a two-way panel, one way for a one-way panel;
  - its thickness: `175mm`;
  - in a small panel the labels shrink to fit it.
- **Bays without a slab** are crossed (a void, a courtyard, or a roof without a slab).
- **Stairs:** the stair zone in orange, crossed, with its type (`STAIRCASE ST1`).

## Not yet drawn (the office's GA also has them)

The small slab-step sections (SECTION A-A, B-B) at the foot of the sheet, and the lintel layouts, are not drawn by Oracle yet.
