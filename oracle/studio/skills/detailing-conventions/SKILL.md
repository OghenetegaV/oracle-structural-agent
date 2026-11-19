---
name: detailing-conventions
description: The office's rules that every Oracle Studio detail drawing follows (slab, beam, column, foundation, staircase), covering true-size drawing, the 11.5 m bar limit, neat callouts that share lines and keep off axes and beams, section marks, and which sections to draw. Use with any of the *-detailing skills, whenever a detail drawing is produced, checked or changed.
---

# Detailing conventions (every drawing)

These rules come from the office's own drawings and the engineer's instructions. They apply to every detail drawing. Each drawing's own skill adds its specifics. The shared code is in `oracle/studio/detailing/rules.py` (bars) and `sheet.py` (sheets).

## The office's sheets

Every drawing's sheets are paper-space layouts on the office's A3 sheet template. The template holds the frame, notes strip, legend, revisions and title block, copied exactly from the office's own drawing. Each layout has a viewport onto the full-size model at twice the A1 scale (1:100 on A3 for 1:50 on A1). The set opens with the starter pages (drawing list and general note) and the general arrangement of every level. See the starter-pages and general-arrangement skills.

## Drawn full size

- Everything is drawn at its true size in millimetres (1:1 in the DXF). Nothing is scaled.
- Each sheet has a plot scale (1:50, 1:100 …). Only text, symbols, dimension styles, the frame and the title block are sized for it.
- A section is drawn full size on the same sheet as the elevation or plan it belongs to. It is never enlarged onto a sheet of its own.

## Bars no longer than 11.5 m

- No bar is longer than **11.5 m** (`rules.MAX_BAR`). A longer run is broken into lengths lapped a full tension lap (BS 8110 Table 3.27) at each joint (`rules.lapped_lengths`).
- A bar bent at its ends keeps the bend on the first or last length only. The length of the bends counts against the 11.5 m.
- Each length is scheduled, and the drawing shows every lap: the second length is drawn beside the first where they overlap.

## Callouts: shared, neat, clear

- **Identical bars share one mark.** The same size, shape, lengths, spacing and layer is one mark wherever it occurs.
- **Similar bars share one callout line.** Where one leader or span line can cross several sets of the same mark, draw one line through them all:
  - each set keeps its own arrows, dot and count `(9)`;
  - the label gives the **sum of every set on the line**, e.g. `56Y12-21-175-(T1)`.
  - Sets share a line only where their bars overlap along their length and their spreads do not overlap.
- **Bars in a section** are each led straight (vertically) to one shelf per row of bars, with the label on the shelf beside the member, never on it. A link is labelled on its own shelf, with a leader and solid arrow to the link's side.
- **Keep clear.** A callout line and its text never run along a grid axis or a beam, and never sit on a column stub. They also keep off one another and off the section marks:
  - on a slab plan, a span line keeps at least half the beam width + 2 mm (on paper) off every grid axis;
  - on an elevation, a label, its shelf and its leader keep off every grid line and column stub, moving along the bar or to the next row until they are clear.
  - Where nothing is fully clear, take the place farthest from the axes.
- Labels are placed round the outside of a plan in bands. Their marks run in order round the drawing (clockwise), so a reader can find each one.

## Sections

- **Only the critical places.** Draw one, two or at most three sections per member:
  - where the top steel is heaviest (over a support);
  - where the bottom steel is heaviest (midspan);
  - where the member changes size.
  - Identical sections are drawn once and named once.
- **Show what is attached.** A beam section shows the slab it carries on each side, as deep as the slab, ended with break (continuity) lines. A side with no slab is drawn plain.
- **Mark every cut.** Every section is marked where it is cut:
  - on elevations, with the office's flags;
  - on plans, with a short thick bar on the cut line beyond each end of the section, with the section's letter beside it.
  - The marks are clear of labels.

## When unsure, ask

If a rule here cannot be met (for example, bars that do not fit, or a label that cannot be placed clear), the drawing notes it. The engineer is asked; Oracle does not quietly break the rule.

## The bars in 3D

Every detail drawing hands back the bars it has just placed and scheduled (`oracle/studio/detailing/rebar3d.py`). The detail run saves them beside the drawings (`rebar3d.json`), and the 3D model step shows them. When you add or change a bar on a drawing, give it to the 3D set as well, from the same numbers:

- its centre line, with every bend at the BS 8666 minimum radius;
- the offset of every bar of the set;
- the mark, shape and dimensions the schedule gives it.

The 3D bars must stay the drawings' bars. Never work them out a second time for the 3D view.

Corner bars sit in their link's bend (`corner_inset`), not against straight legs. Links are drawn with both ends hooked 135° round the corner bar, 10 dia ends, as long as the schedule's 2(A + B) + 20 dia.

The clash check (`rebar3d.clashes`) runs with the drawings and lists the places where two bars would occupy the same space. Touching bars, laps side by side and the layers of a mat are not clashes.
