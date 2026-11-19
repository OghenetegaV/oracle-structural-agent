---
name: foundation-detailing
description: How Oracle Studio chooses, designs and details a building's foundations from the STAAD.Pro support reactions, to BS 8110-1:1997, in the office's order (square pads with strips, rectangular pads, combined footings, strap footings on a boundary, a raft thickened under the columns where needed, then piles), and draws them as the office's own foundation drawing. Use when producing, checking or changing the foundation design, the foundation layout, the footing details or their quantity table.
---

# Foundation design and detailing

The design is in `oracle/studio/detailing/foundation_design.py`. The drawing (S-101) is in `oracle/studio/detailing/foundation.py`.

The loads are STAAD's support reactions from the Design step: dead (Gk), imposed (Qk) and ultimate (1.4Gk + 1.6Qk). The column bases are pinned, so a footing carries vertical load only. The soil is the allowable bearing pressure in the design basis; for piles, the pile diameter and the working load of one pile.

**Shared rules.** This drawing also follows the detailing-conventions skill (`oracle/studio/skills/detailing-conventions/SKILL.md`):

- everything is drawn full size;
- no bar is longer than 11.5 m (longer runs are lapped a full tension lap);
- identical bars share one mark;
- labels are kept clear of one another.

Footings carry no links. The concrete shear stress vc (Table 3.8) therefore takes the depth factor (400/d)^¼ down to 0.67, not 1.

## Choosing the system (the office's order)

1. **Square pads with strips.** A square pad under every column, and a plain strip footing under every ground-floor wall. There are no plinth beams unless something needs them.
2. **Rectangular pads.** A square pad that would come within 300 mm of a neighbour along one axis only is narrowed towards it and lengthened the other way, no longer than twice its width. This is cheaper than combining.
3. **Combined footings.** Pads that still crowd one another share one footing, square or rectangular, whichever is smaller.
4. **Strap footings.** These go on the grid lines the engineer marks as the **site boundary**.
5. **A raft.** Studio switches to a raft when the columns' footings would cover more than half the building's footprint. Strips are not counted in that share; they are wanted under a raft's walls anyway.
6. **Piles with pile caps.** Studio uses piles when even the raft would press the ground harder than the allowable bearing pressure.

The engineer can fix the system instead on the Design step: pads, raft or piles. The choice is kept with the project.

## Walls and strips

**The office's rule is a wall under every first-floor beam,** unless the engineer unticks the beam on the Design step ("Walls under the first-floor beams"). This applies in GA mode and in architecture mode. In architecture mode the ground floor plan's walls on the grid lines are added as well. A wall standing on a strap beam bears on the strap, not on a strip.

**Strip design:**

- The office's strip is 675 × 225 mm in **plain concrete**. Its width grows in 50 mm steps where the soil needs it, with the strip's own weight counted at the depth it then needs.
- A plain strip keeps its projection beyond the 225 wall no more than its depth: the 45° spread of BS 8004. This holds up to 450 mm deep.
- A wider strip is **reinforced**:
  - bent across as a cantilever from the wall's faces;
  - shear checked at d;
  - 0.13% bh each way at least.
- The wall load is the design basis's wall load × (ground storey height + foundation depth − 0.45 m).

## Pads (BS 8110 cl 3.11.2–3.11.3, 3.7.7)

1. **Plan size.** N = Gk + Qk, plus 10% for the footing and backfill.
   - Square pad: side B, at least 1000 mm, rounded up to the next 50 mm.
   - Rectangular pad: the narrowed side (at least 1000 mm and the column + 300 mm) by the length the soil needs.
2. **Thickness.** Start at h = 300 mm and go up in 50 mm steps to 750 mm, until all of the following pass (d = h − cover − one bar):
   - **Bending** at the column (or strap) face each way. The pad is a cantilever of length a from the face: M = p·L·a²/2, K ≤ 0.156.
   - **Shear** across the full width at d from the face, v ≤ vc.
   - **Punching** at 1.5d from the column faces, on a rectangular perimeter clipped to the footing (a column at an edge has a shorter perimeter): v ≤ vc.
   - **The column face**, N_ult / (u₀·d) ≤ 0.8√fcu and 5 N/mm².

   A footing that fails at 750 mm is reported to the engineer.
3. **Bars.** The office's U-bars (shape 21), legs turned up the sides to the top cover: leg = h − 2 covers.
   - Y10, Y12 or Y16, the office's 200 mm spacing first, then 175, 150, 125.
   - The count across a side is (side − 2 covers)/spacing, rounded up, plus one.
   - At least 0.13% bh.
4. **Eccentric pads.** The ground pressure is trapezoidal: p = N/A (1 + 6ex/Lx + 6ey/Ly). The load must stay inside the middle third, so no part of the base lifts.
5. **Strap footings.** These go on a site boundary.
   - A column on a boundary grid line stands on a pad set flush with its outer face. The pad's centre is then e off the column.
   - A strap beam to the next column in balances the eccentricity. The pad then has a uniform pressure under R = N(1 + e/(l − e)).
   - The strap is designed for M = Nu·e (hogging, top bars) and V = Nu·e/(l − e). It has R10 links (fyv 250) to Table 3.7.
   - If a wall stands on it, add 1.4wl²/8 sagging (bottom bars) and 1.4wl/2 shear.
   - The strap is cast on 50 mm compressible board: it must not bear on the ground.
   - The relief to the inner footing is not counted, which is on the safe side.
   - A boundary column with no column to strap to is reported for the engineer.
6. **Base types.** BT1, BT2, … smallest first, one per size and shape (a rectangular pad turned round is the same type). Every pad of a type is built with the deepest thickness and the heaviest mat any of them needs. Each pad's calculation says when it was built to its type.

## Combined footings

- **Plan:** centred on the columns' resultant, so the pressure is uniform. It reaches 300 mm beyond the columns' faces and is no narrower than 1000 mm. It is the square or the rectangle the soil needs, whichever is smaller.
- **Along its length:** designed as a beam under the columns' loads and the ground's pressure. Sagging needs bottom bars; hogging between the columns needs top bars.
- **Across:** a cantilever from the columns.
- **Checks:** shear at d from the columns' faces, punching and the column faces.

## The raft (BS 8110 cl 3.7)

- **Plan and pressure:** the raft reaches 500 mm beyond the outer columns' faces. The service pressure includes its own weight.
- **Bending:** an inverted flat slab under the net upward pressure. The Table 3.12 moment (0.086 p l²) is split by Table 3.18:
  - column strips take 75% of the moment over the columns (bottom bars) and 55% of the span moment (top bars);
  - per metre these are ×1.5 and ×1.1.
- **Span/d:** checked against 26 × 0.9.
- **Punching:** checked at the heaviest column. Where punching fails, the raft is **thickened under every column** before the whole raft is thickened:
  - the thickening is at least a third of the shorter span square (cl 3.7.1.5);
  - punching is checked at 1.5d inside the thickening and at 1.5d beyond its edge;
  - the thickening has its own bottom bars.
- **Bars:** in stock lengths lapped a full lap.

## Piles and pile caps (BS 8110 cl 3.11.4)

**Number of piles:** 1.1N / the working load of one pile, rounded up. They are set at 3φ centres, and the cap reaches 150 mm beyond the piles.

**Design of the cap:**

- **2 to 6 piles:** the truss method. The tie force is T = Nl/(4d) for two piles, Nl/(9d) for three, and Nl/(8d) each way for four or more. Shear is checked at the column face with vc enhanced by 2d/av.
- **7 to 25 piles:** a rectangular grid, as near square as possible, designed by bending theory (cl 3.11.4.1):
  - each pile carries Nu/n;
  - the moment at the column face each way is that of the piles beyond it;
  - shear is checked at each row of piles, 20% of φ inside their faces, with the 2d/av enhancement.
- **Over 25 piles:** reported. Use larger piles or a piled raft.

**Ground beams:** a cap on one or two piles is tied with ground beams to its neighbours: both ways for one pile, across the pile line for two. Each tie is designed both faces for Nu × 75 mm, a pile out of position, plus its own weight.

## What is drawn (as the office's sample)

**FOUNDATION DETAILS** is in large green letters across the top.

**FOUNDATION LAYOUT** shows:

- the grid, with bubbles at both ends and bay dimensions all round;
- every pad drawn to size, with its base type BT1 in the corner and its size dimensioned;
- the columns, hatched green with their marks;
- the strips under the walls (green edges) with the walls on them (yellow);
- the BRC mesh mark in each bay of the ground floor slab;
- the section marks;
- as the design needs them: combined footings, strap and ground beams, the raft with its thickenings, and the pile caps with their piles.

**SECTION A-A** (B-B, … one per strip type) shows:

- the strip on its 50 mm blinding;
- the 225 blockwall up to the ground floor;
- the ground floor slab (150 mm, BRC mesh A142) on 150 mm hardcore on well compacted earth filling;
- the levels from NGL 0.00;
- the grid bubble over the wall.

**Each base type**, at 1:25, has:

- **a plan:** the pad with the column, one bar drawn each way with its distribution line (arrows, stops and a circle where it crosses the bar), and its label `6Y10-01-200B`;
- **chained dimensions:** projection, column, projection, then the overall, under and to the right;
- **a section under the plan:** the U-bars, the bars across cut, the column stub with its starter and break line, "see column details for starter bars", and the depth and the 50 mm blinding dimensioned;
- **its title:** "BASE TYPE 1," and "6 No thus".

Combined footings, pile caps, ground beams and the raft are drawn in the same way.

**PAD FOOTINGS QUANTITY** (RAFT QUANTITY, PILE CAPS QUANTITY) has:

- the columns NO, SIZE, QUA, LENGTH (mm), TOTAL (m), FORM, where FORM is the bar's shape with its lengths;
- for each size, SIZE, UNIT WEIGHT (Kg/m), LENGTH (m) and T.WEIGHT (Kg);
- the total weight.

## Labels

`6Y10-01-200B`: number, Y and size, mark, spacing, face (B bottom, T top).

A square base has one mark: the same bar both ways, its QUA counting both. A rectangular base has two marks.

Column starters are on the column drawing (S-301).
