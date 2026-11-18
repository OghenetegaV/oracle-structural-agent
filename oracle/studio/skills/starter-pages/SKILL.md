---
name: starter-pages
description: How Oracle Studio makes the starter pages of the drawing set (S-001), the drawing list and the office's general note, and the office's A3 sheet template every sheet is drawn on. Use when producing, checking or changing the drawing list, the general note or the sheet template.
---

# Starter pages and the sheet template

Implemented in `oracle/studio/detailing/starter.py` and `sheet.py`. They follow the office's sample `sample_details_dwg/drawing-list-and-starter-page.dwg`.

## The sheet template (every sheet of every drawing)

- **Source:** the office's A3 sheet, taken entity for entity from the layout of its sample and kept in `detailing/templates/a3_sheet.dxf`: the frame, corner marks, the notes strip, legend, abbreviations, reference drawings, revisions, and the title block.
- **Do not edit the template's content.** A new template from the office replaces the file, made the same way.
- **Layouts:** every sheet is a paper-space layout named after the drawing (`S-301`, or `S-201 (3)` for its third sheet), with one viewport onto that sheet's part of the model. The drawing itself is full size in model space, each sheet's part outlined on the non-plotting Defpoints layer.
- **Scale:** the viewport shows the model at 1:100 on A3 for the office's 1:50 on A1 (twice the A1 scale). The title block's SCALE and the view titles quote the A3 scale.
- **The title block's fields:**
  - DRAWING TITLE, the scale and the SHEET NO. ("2 of 5") come from the drawing;
  - DRAWN / CHECKED / APPROVED with their dates, PROJECT TITLE, LOCATION and PROJECT No. come from the engineer's title block on the Details step, and are rewritten in the finished drawings when changed;
  - DRAWING CODE is the drawing's number; CAD REF is the file name; ORIGINAL SIZE is A3;
  - REV stays as the template has it;
  - the CLIENT and CONSULTANT logo boxes, and LOT No., are left for the engineer.
- **A drawing's own notes** go as a NOTES view on its last sheet, only where they fit. The office's general notes are on the template's strip and the General Note sheet.

## The drawing list (sheet 1)

- **Layout:** the office's table, at its exact geometry and fonts:
  - ITEM | DESCRIPTION | DRAWING CODE | SHEET NO.;
  - headers in Arial at width 0.8;
  - rows in Stylus BT;
  - heavy outer lines, thin row lines;
  - then the TOTAL of all sheets.
  - "STARTER PAGES" is the title over it, in green Arial Bold.
- **Order:** every drawing in the set, in the office's order:
  1. drawing list, general note;
  2. foundations, columns, staircases;
  3. each level's GA;
  4. slabs, beams.
- **Descriptions:** in the office's words, e.g. "COLUMN REINFORCEMENT DETAILS & SECTIONS", "FIRST FLOOR GENERAL ARRANGEMENT".

## The general note (sheet 2)

The office's general note, copied **exactly**, entity for entity, from its drawing (`detailing/templates/general_notes.dxf`):
- GENERAL;
- CONCRETE & REBAR;
- BLOCKWORK;
- EARTHWORKS & FOUNDATION;
- STEELWORK;
- the LINTEL SCHEDULE.

Nothing in it is changed, reworded or regenerated. It sits at the middle of its sheet, where the office's viewport shows it.
