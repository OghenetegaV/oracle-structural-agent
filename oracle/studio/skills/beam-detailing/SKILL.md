---
name: beam-detailing
description: How Oracle Studio details reinforced concrete beams to BS 8110-1:1997, BS 8666:2005 and the Standard Method of Detailing Structural Concrete (IStructE/Concrete Society). Use when producing, checking or changing beam detail drawings, beam bar curtailment, laps, links or the beam bar bending schedule.
---

# Beam detailing

Implemented in `oracle/studio/detailing/beam.py`. The design (bars at each support and in each span, links) comes from the BS 8110 design on the Design step (`oracle/studio/bs8110.py`). This skill turns it into bars that can be cut, bent and fixed, and draws them.

**Shared rules.** This drawing also follows the detailing-conventions skill (`oracle/studio/skills/detailing-conventions/SKILL.md`): drawn full size, no bar longer than 11.5 m (longer runs lapped), identical bars share one mark and one callout line with the summed count, callouts clear of axes, beams and one another, sections only at the critical places and showing what is attached, and every cut marked.

## What is drawn (the office's house style)

This follows the office's own sample, `sample_details_dwg/beam-reinforcement-detail-and-BBS.dwg`. The layers, fonts and sizes are in `oracle/studio/detailing/style.py`.

- **The sheet** is titled **BEAM REINFORCEMENT DETAIL**. Each floor then has:
  - its title ("FIRST FLOOR BEAMS", "ROOF BEAMS");
  - a row of the floor's cross-sections;
  - an elevation of every beam;
  - its own quantity table.
- **Beam names** are `F.F BEAM 01 (225x450)`, with the floor's initials (R. for the roof) and numbered in grid order per floor. `(225x450/600)` shows a depth change, `Cont'd` a continuation of a long run, and `2 NO. THUS` a beam drawn once for identical runs.
- **Elevation, 1:50 (drawn full size):**
  - the beam outline in orange (`Front Elevation Line`) and column stubs with blue break lines;
  - small blue grid bubbles over the supports, with the span dimensions above;
  - bars in red with rounded bends;
  - curtailment of the top bars over each support, dimensioned under the beam from the support face.
- **Labels:**
  - Bar labels are magenta `2Y16-10` (number, size, mark) on a shelf. The leader ends in a solid arrow at the bar; top bars are labelled above the beam, bottom bars below.
  - Links: only the first and last link of each zone is drawn (green). The label `22x1R10-3-200` (number × sets, size, mark, spacing) sits at mid-depth, with arrows out to them.
- **Section marks** are red `(A) 1` with an open triangle and stop line, above and below the beam at the cut. The letter is the beam's grid line, the number the cut along it. Identical sections are drawn once.
- **Which sections.** At most three per beam, at its critical places:
  - the support with the heaviest top steel;
  - the midspan with the heaviest bottom steel;
  - a span of another size, if there is one.
- **Sections**, drawn full size on the 1:50 sheet with the elevations, titled `(A) 1 - 1`, show:
  - the concrete (yellow) with the **slab it carries either side** (450 mm of it, as thick as the slab), ended with break lines; a side with no slab is plain;
  - the link (red, rounded, with its 135° hook), and the bars as circles;
  - the depth dimensioned on the left (to the top of the slab) and the width under the beam.
  - **Callouts:** every top bar is led straight up to one shelf above the beam, labelled `3Y16-19` on it. Every bottom bar is led straight down to a shelf under the beam, labelled beside the beam. The link's label `25Y10-3-200` sits on a shelf under the top bars' label, with a leader and solid arrow down to the link's side. Labels are never on the concrete.
- **Elevation labels** keep clear of the grid lines and column stubs. A label moves along its bar, or to a second or third row, until its text, shelf and leader are clear.
- **BEAM ELEVATIONS QUANTITY TAKE OFF - {floor}**, one per floor, in a double frame:
  - a summary by size: UNIT WEIGHT (Kg/m), LENGTH (m), T.WEIGHT (Kg), then the total weight;
  - then NO, SIZE, QUA, LENGTH (mm), TOTAL (m) and FORM (the shape with its lengths, including the closed link);
  - headers red, values right-aligned, Arial Narrow.
- **Marks** start at 1 on each floor and run along the elevations in drawing order, left to right, top bars before bottom bars. Links of one size share one mark.
- The BS 8666 bar schedule is also written as a CSV.

## Bars

Use `c` for the nominal cover to the links, and `φl` for the link diameter.

1. **Top bars over supports.** At each support, the bars the design needs there, in one layer (T1). Two of them sit in the link's corners. Where two spans meet, use the larger design value, and never less than 2Y16. The bars are Y16, Y20 or Y25 only, and give at least 100 mm² more than the steel required (an extra margin of safety). They extend **0.25 × the clear span** beyond the support face into each adjacent span: the simplified curtailment rule of BS 8110 Fig 3.25, rounded up to 25 mm. At an end support they run 0.25 × clear span into the span and are bent down into the support (shape 11, leg = depth − 2c − 2φl). The curtailment is dimensioned from the support face.
2. **Hangers.** Two corner bars, Y16, through the middle of each span. They hold the links, and at each end they lap onto the support bars with the compression lap from Table 3.27; the top of a continuous beam at midspan is in compression. The laps are dimensioned. Where the support bars of a span nearly meet, the hangers are left out.
3. **Bottom bars.** The design's span bars in layer B1, straight, over the full clear span. At an interior support they continue past the support centreline by the greater of 12φ and half the tension lap, so the bars of neighbouring spans overlap over the support (BS 8110 cl 3.12.10.2). At an end support they run to the far face of the support less cover and turn up (shape 11, leg 12φ, but no more than depth − 2c).
4. **Links.** Closed links, shape 51, **R10** (mild steel, fyv 250) always, **never closer than 175 mm**. Where the shear would need them closer, the beam is made deeper or wider. **Only where no standard section works (even 350 × 900) is 150 mm possible, and only if the engineer allows it for that beam**: the Design step asks, naming the section the beam would then be, and the answer is kept with the project. Oracle never takes that decision itself. At the design spacing over **0.25 × clear span** from each support face, where the shear is highest. In the middle half, the nominal spacing: the larger spacing that gives Asv/sv = 0.4b/(0.87 fyv), but not more than 0.75d and not more than 300 mm. The first link is 50 mm from the support face. Each zone is dimensioned and labelled with the number of links and their spacing. On a span with less than 2.5 m clear, the design spacing runs throughout, with one label.
5. **Lengths.** No bar is longer than 11.5 m. A longer bar is made of lengths lapped a full tension lap; the first length keeps the start's bend and the last the end's, and the laps are drawn with the lengths side by side.
6. **Bars, minimum and maximum.** Longitudinal bars are Y16, Y20 or Y25 only (the design picks from these), with at least 100 mm² over the steel required. Clear spacing between bars of at least the bar size and 25 mm (aggregate + 5 mm). Where the design's bars do not fit in one layer, the drawing notes it for the engineer. Studio never puts bars in a second layer without being told.

## When nothing standard works, ask

When a member cannot be made to work within the office's sections and bars, the design does not decide. It asks the engineer on the Design step, with what each answer would mean. The answers are:
- allow the exception, such as R10 links at 150 mm for that beam;
- change the GA, such as a column to shorten the span;
- leave it failing for now.

The answer is kept with the project and applied on the next run.

## Laps and anchorage

From `oracle/studio/detailing/rules.py`, BS 8110 Table 3.27 at the design's concrete grade:

- Tension anchorage 40φ and tension lap 40φ (C25); top bars ×1.4 (cl 3.12.8.13).
- Compression lap 40φ (C25).
- Standard bends to BS 8666: minimum radius 2φ up to Y16 and 3.5φ from Y20.

## Labels (Standard Method of Detailing)

- A bar callout reads *number, type and size, mark, layer*: `2Y16-03 T1`. For links: `24R10-07-175`, where 175 is the spacing.
- Bar marks are numbered on each drawing from 01, and every distinct bar has one mark.
- Callouts sit on leaders from the bar, with the text on a horizontal shelf, never over a bar or a dimension.
- Section marks are a heavy line with the letter at each end and the arrows showing the direction of view.

## Neatness

- Concrete outlines at 0.35 mm, main bars at 0.5 mm (red), links at 0.3 mm (green), text 0.18 mm, dimensions 0.13 mm.
- Text 2.5 mm on paper for callouts, 4 mm for view titles, 3.5 mm for section letters.
- Views are laid out left to right, top to bottom, with at least 22 mm of paper between them. The notes and title block are always in the same place on every sheet.
