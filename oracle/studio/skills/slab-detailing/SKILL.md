---
name: slab-detailing
description: How Oracle Studio designs and details suspended reinforced concrete floor and roof slabs, panel by panel, to BS 8110-1:1997 (Tables 3.12 and 3.14), BS 8666:2005 and the Standard Method of Detailing Structural Concrete. Use when producing, checking or changing slab design, slab reinforcement plans (bottom and top), slab panel schedules or the slab bar bending schedule.
---

# Slab detailing

Implemented in `oracle/studio/detailing/slab.py`. The panels come from the GA. Each panel is a rectangle of bays bounded by beams, with its short span lx, its long span ly and its thickness. The slabs are designed here, not in STAAD: STAAD carries the slab loads onto the beams (Table 3.15), and the slab moments come from the BS 8110 coefficients.

**Shared rules.** This drawing also follows the detailing-conventions skill (`oracle/studio/skills/detailing-conventions/SKILL.md`): drawn full size, no bar longer than 11.5 m (longer runs lapped), identical bars share one mark and one callout line with the summed count, callouts clear of axes, beams and one another, sections only at the critical places and showing what is attached, and every cut marked.

## Loads

- **What each panel is used for.** Each bay of slab takes its use from the room names on the architectural plan of the floor it carries (the plan above the framing level): "Bedroom", "Dormitory" → bedrooms; "Bath", "WC", "Conv." → toilets; "Corridor", "Foyer", "Lobby", "Porch", a stair → circulation; "Common room", "Lounge", "Kitchen", "Laundry" → communal; "Office", "Porter" → offices; "Store" → stores; "Plant", "Tank" → plant. A room's name is written once, so a bay with no name in it takes the nearest name that can be seen from its centre without crossing a wall on the plan (within 12 m); the GA marks these "nearby" so the engineer can check them. The engineer can set any panel's use on the GA step, and that choice wins. A panel with several uses is designed for the heaviest, and the GA says so. A panel with no room name takes the design basis imposed load; a roof slab takes the roof's.
- **Imposed load, BS 6399-1 Table 1** (in `oracle/studio/loads.py`): bedrooms and dormitories 1.5; toilets and bathrooms 2.0; offices 2.5; corridors, stairs, landings, foyers 3.0; communal rooms, dining, kitchens, laundries 3.0; balconies 3.0; stores 5.0 (2.4 per metre of storage height, 2.1 m); plant 7.5 kN/m².
- **Dead:** self-weight (24 kN/m³ × h) + finishes + partitions (no partitions on a roof slab).
- n = 1.4gk + 1.6qk, per m², for each panel with its own qk.

## In the STAAD model

The slabs are plates (about 1 m square) sharing nodes with the beams. Each plate carries its own panel's dead and imposed loads as pressures. Pattern loading (BS 8110 cl 3.2.1.2.2) uses six arrangements, with members designed for the envelope of all of them:
- all bays at 1.4Gk + 1.6Qk;
- alternate bays across x, twice (odd and even);
- alternate bays across y, twice;
- the two chequerboards.

In each alternate-bay arrangement, the loaded bays are at 1.4Gk + 1.6Qk and the others at 1.0Gk. STAAD prints the plate moments for every arrangement. Studio turns them into Wood-Armer design moments per panel:
- **sagging:** M + |Mxy|, for bars along x and along y;
- **hogging:** M − |Mxy|, at each edge, from the plates next to it.

## Coefficients or plates

The Table 3.14 / 3.12 coefficients assume neighbouring panels carry about the same load. A panel is designed from STAAD's plate moments (scaled with its load if its thickness has to grow) where any of these holds:
- a neighbour's imposed load is more than twice its own, or less than half;
- Qk > 1.25Gk;
- Qk > 5 kN/m².

Otherwise the coefficients are used, and the plate moments are shown beside them in the calculation for comparison. The panel schedule on the drawing says which method each panel used.

## Edges

Each panel edge is one of three kinds:
- **continuous**, where another slab panel lies across it;
- **discontinuous**, where the edge sits on a beam with no slab beyond;
- **free**, where it has no beam under it. At a free edge (a cantilever) the bottom bars run to the edge less cover, turn up (h − 2c − φ, at least 12φ) and return along the top over the cantilever to its support and on into the span behind by the greatest of **1.5k, 0.3l and 45φ** (k the cantilever, l the span behind it; IStructE Detailing Manual, cantilever slabs). This return is the cantilever's top steel.

Free edges are reported: the GA should put a beam there. Where two panels of an L-shaped or ring slab meet with no beam between them, the edge counts as continuous.

## Design (BS 8110-1)

1. **Two-way panels (ly/lx ≤ 2)** are restrained panels, designed with the Table 3.14 coefficients.
   - The case (1–9) follows from which edges are continuous.
   - Short-span moments: msx = βsx·n·lx², at midspan and at the continuous long edges.
   - Long-span moments: msy = βsy·n·lx², at midspan and at the continuous short edges.
   - Interpolate between the ly/lx values in the table.
2. **One-way panels (ly/lx > 2)** span lx, and each is treated as a strip in a run of spans (Table 3.12, per m width, F = n·lx):
   - both long edges discontinuous: 0.125 F·lx at midspan;
   - one long edge continuous: 0.086 F·lx at midspan and over the continuous edge;
   - both long edges continuous: 0.063 F·lx at midspan and over both supports.
   - The long direction gets minimum steel.
3. **Effective depths.**
   - Short-span bottom bars are the outer layer (B1), with d = h − cover − φ/2.
   - Long-span bottom bars go on top of them (B2), with d = h − cover − 3φ/2.
   - Top bars follow the same pattern (T1 and T2).
4. **Steel.**
   - As = M / (0.87 fy z), with z = d(0.5 + √(0.25 − K/0.9)) ≤ 0.95d.
   - Never less than 0.13% bh (high-yield steel).
   - Bars are **Y10 or Y12 only, at 200, 175, 150 or 125 mm**: Y10 before Y12, and the widest spacing that gives enough steel (never more than 3d, cl 3.12.11.2.7). The same rule is used for the top bars.
   - Where even Y12 at 125 (905 mm²/m) is not enough, the slab is made thicker.
5. **Deflection (cl 3.5.7 and Table 3.9).** Span/d on the short span, with d the effective depth of the B1 bars.
   - The basic ratio is 26 for a panel continuous in the short-span direction, and 20 where it is simply supported both ways (case 9, or a one-way panel with both long edges discontinuous).
   - The modification factor comes from Table 3.10, with fs = 2/3·fy·As,req/As,prov.
   - Where the check fails at the GA thickness, the slab is detailed at the next thickness that passes (in 25 mm steps), and the Design step writes that thickness into the GA and analyses again.
6. **Shear.** v = V/(bd), with V = the largest Table 3.15 edge coefficient × n·lx. It must not exceed vc (Table 3.8). Slabs this size rarely need shear links; where one would, the result says so.

## Bars (Standard Method of Detailing)

- **Lengths.** No bar is longer than 11.5 m. A longer run is made of equal lengths lapped a full tension lap (Table 3.27) at each joint; the schedule counts every length and the plan shows each lap. A bar bent up at an edge beam keeps its bend on the end length only; its lengths are separate marks, drawn side by side at the lap.
- **Bottom bars** run the full panel. Where the edge is continuous, they end 12φ past the centre line of the support, so bars from the next panel overlap them over the beam. At a discontinuous edge they run to the far face of the edge beam, less cover. All are straight (shape 00).
- **Top bars over continuous edges** are designed for the larger support moment of the two panels. They extend 0.3·lx past the beam face on both sides, taking the larger lx of the two panels so the bar is symmetrical. They are straight, on chairs (shape 00).
- **At an edge beam the bottom bars are bent up and returned along the top** (the office's detail): they run to the far face of the beam less cover, up (h − 2c − φ, at least 12φ), and back along the top 0.1 lx beyond the beam face. This gives the top steel at the discontinuous edge (the full bottom steel, more than the half cl 3.12.10.3.2 asks for), so there are no separate edge L-bars, and no separate corner mats (the office does not detail them). BS 8666 shape 99; the schedule sketches it with its lengths.
- **Layers:** B1 short span, outer; B2 long span. T1 is the top bars across long edges, outer; T2 is the top bars across short edges.

## What is drawn (the office's house style)

This follows the office's own sample, `sample_details_dwg/slab-reinforcement-detail-and-BBS.dwg`. The layers, fonts, sizes and dimension style are in `oracle/studio/detailing/style.py`.

- **The sheet** is titled **SLAB REINFORCEMENT DETAIL** in large Arial Bold.
- **One plan per floor**, with the **bottom bars (red, layer `BOTTOM BAR`)** and **top bars (green, `TOP BARS`)** together, titled "FIRST FLOOR SLAB DETAIL" (red Arial Bold) with its scale under it. The plan uses the largest of 1:100–1:250 that fits with its label bands.
- **Grid:**
  - red bubbles (r 2.25 mm) at both ends of every grid line;
  - grid lines CENTER2 in dark grey;
  - bay dimensions along all four sides, oblique ticks, Century Gothic.
- **Beams** are yellow HIDDEN2 edge lines; **columns** are solid green with their type (C1…, as on the column drawing) in Times New Roman.
- **Free slab edges** are drawn in `SLAB OUTLINE`. Panels thicker or thinner than the typical slab are marked "175 THK"; the typical thickness is in the notes.
- **Each set of bars is drawn once:**
  - the bar at its true length, with bent ends laid flat;
  - its **span line** (thin, `RBarSpanLines`) across the width the bars are spread over, with a 1.75 mm stop and an open arrow at the first and last bar;
  - a **dot** where the span line meets the bar;
  - the **count in brackets** `(24)` beside the span line;
  - the span line runs on past the slab edge as the leader to the **label** `24Y12-25-200-(B1)` (count, size, mark, spacing, layer), in `isocp.shx` at width 0.8, rotated along the span line.
  - Labels go to the nearer edge band, and each span line is placed along its bar where its label clears the others. If that band is full, the label goes to the opposite edge and the span line crosses the plan, as the office does.
  - **Clear of axes and beams.** A span line and its label never run on a grid axis or along a beam: they keep at least half the beam width + 2 mm (on paper) off every axis. They also keep off the section marks.
- **One mark for identical bars.** The same bar in any panel (size, shape, lengths, spacing, layer) is one mark.
- **Shared span lines.** Sets of the same mark that one span line can cross share it, as the office draws them. Each set keeps its arrows, dot and own count `(9)`, and the one label gives the sum, e.g. `56Y12-21-175-(T1)`.
- **Runs, not panels.** Identical top bars along one beam line are one set: one bar, one label, taking the longest bar of the run.
- **Section marks on the plan.** Where sections A-A and B-B are cut, a short thick grey bar lies on the cut line beyond each end of the section, with the letter beside it. At the slab edge they sit in the label band, which keeps that place free.
- **Sections A-A and B-B, 1:50**, through the bay column and row with the most slab, up to three bays from the edge:
  - slab and beams in outline, with grid bubbles and dimensions;
  - bars along the cut as lines, labelled on a leader;
  - bars across the cut as dots, each numbered with its mark, one row per layer.
- **The QUANTITY TABLE**, beside the plan: "SLAB REINFORCEMENT BAR BENDING SCHEDULE", in Arial Narrow.
  - Columns: BM, SIZE, QTY, NO THUS, Length (mm), FORM (the shape with its lengths, red bottom and green top), and TOTAL LENGTH (m) for Y10, Y12, Y16 and Y20.
  - It ends with the total length, unit weight (0.617, 0.888, 1.58, 2.47 kg/m) and weight of each size, and the total weight.
  - It continues on as many columns and sheets as it needs.
- **The panel schedule** gives the design of every panel: use, qk, spans, thickness, case, n, moments, method, bars, and deflection.
- The BS 8666 bar schedule is also written as a CSV.

## Bar marks

The marks run in order round the drawing, clockwise from the top left: the labels along the top band left to right, down the right band, along the bottom band right to left and up the left band. So BM 1, 2, 3 ... sit next to one another round the plan, and the QUANTITY TABLE reads in the same order.

## Labels

On the plan: `24Y12-25-200-(B1)` (the office's form: number, size, mark with two digits, spacing, layer in brackets), and `(24)` for the number of bars. The QUANTITY TABLE's BM column gives the mark without the leading zero.
