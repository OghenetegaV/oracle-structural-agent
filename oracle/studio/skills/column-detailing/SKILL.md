---
name: column-detailing
description: How Oracle Studio details reinforced concrete columns to BS 8110-1:1997, BS 8666:2005 and the Standard Method of Detailing Structural Concrete, from the footing starters to the roof. Use when producing, checking or changing column detail drawings, column laps, kickers, links, column types or the column bar bending schedule.
---

# Column detailing

Implemented in `oracle/studio/detailing/column.py`. The bars and links in each storey come from the BS 8110 column design on the Design step. The footing depth comes from the foundation design (the foundation-detailing skill).

**Shared rules.** This drawing also follows the detailing-conventions skill (`oracle/studio/skills/detailing-conventions/SKILL.md`): drawn full size, no bar longer than 11.5 m (longer runs lapped), identical bars share one mark and one callout line with the summed count, callouts clear of axes, beams and one another, sections only at the critical places and showing what is attached, and every cut marked.

## Column types

A **column stack** is one column position followed up through the building: every storey it rises through, from its footing (or from the beam it starts on) to where it stops. Stacks with the same section in every storey are one **column type** (C1, C2, …, as the office marks them). Each storey of a type is built with the heaviest bars and the closest links that any of its columns needs in that storey, which is conservative and keeps the number of types small. One detail is drawn for each type, listing the grid positions it applies to. Types are numbered in the order of the grid.

## Sections and position

- Columns are the office's standard sections: 225 × 225, 225 × 300, 225 × 350, 225 × 450, then wider (250, 300, …) with the long side in 50 mm steps. The long side is never more than four times the short side (BS 8110 cl 1.2.4.1); beyond that it is a wall.
- A rectangular column lies along its wall. Where it is longer than the 225 mm wall, or stands at a wall end or corner, it stands off the grid node so that its faces are flush with the wall faces: an eccentric column. The GA, the STAAD model (member offsets) and every drawing show it at its true position. The footing is centred under the column, not under the grid node.
- The column types are grouped by these sections, storey by storey, including which way the long side lies.

## What is drawn: the office's house style

The drawing follows the office's sample `sample_details_dwg/column-reinforcement-detail-and-BBS.dwg`. It is one A1 sheet (more if needed) at 1:50, with everything drawn at its true size in millimetres. Its layers, text styles and printed sizes are set in `detailing/style.py` (`COLUMN_SIZE`, and the layers `COLUMN OUTLINE`, `REINFORCEMENT`, `DIMENSION`, `SECTION TEXT`, `Call out`, `CALLOUT TEXT`).

- **The title** "COLUMN DETAILS" in large green bold capitals (Arial Bold, 40 mm on paper), centred across the top.
- **The schedule** on the left, headed in red: COLUMNS | BM | SIZE | No. of bars | No. Thus | Total No. | Length (mm) | FORM | TOTAL LENGTH (m) for Y8 to Y25 as needed.
  - Rows are grouped under a blue "COLUMN C1" label, and bar marks restart at 01 in each type.
  - FORM shows each bar's shape with its lengths: a closed link, a single-leg tie with its hooks, a starter with its 200 mm foot, a bar turned at its top, or a straight bar.
  - Red footer rows give TOTAL LENGTH (m), UNIT WEIGHT (kg/m), WEIGHT (kg) and TOTAL WEIGHT (kg).
- **An elevation of each type**, side by side, drawn on the column's narrow face and titled "Column 1 / 8 No Thus" (Times New Roman) with the grid positions under it. Levels are from natural ground (NGL +0.00); the ground floor slab is at the DPC, `ground_above_ngl` above it (0.60 m by default, set on the Design step). Each elevation shows:
  - the pad footing on 50 mm blinding (hatched, "50mm Blinding"), its depth dimensioned, and its top level;
  - natural ground "NGL +0.00", with hardcore (gravel) over earth fill under the ground floor slab beside the column;
  - the ground floor slab at the DPC as a band with closed ends and its mat, levelled "DPC +0.60";
  - every floor as a band across the column, either side, ended with break lines, with its level in green over an open triangle;
  - the column's faces in cyan, continuous from the footing to the top;
  - a hatched "50mm Kicker" on the ground floor slab and on every floor;
  - on the left, the storey dimensions: the footing, footing to the ground slab's soffit, then floor to floor.
  - **Main bars:** one line of bars near the face. The lower bar is cranked through the floor over it and runs up a lap beside the next storey's bar, with the lap dimensioned from the floor. The starters stand on the footing's mat with a 200 mm foot and lap at the ground floor. The top storey's bars are turned in at the top.
  - **Bar labels:** each segment's bars are labelled once, `6T1605`, on a call-out line across the column to the far face's bars (a short red tick), with arrows at both.
  - **Links:** the first (50 mm above the kicker, or the footing) and the last (50 mm under the floor's soffit) are drawn. The zone between is dimensioned right of the column, one dimension line per mark: `17R10-01-175` for the closed link, then `17R10-02-175` for the tie.
  - **Section marks:** a pair per storey, one either side of the column, as solid triangles on a shelf with the section's name in TechnicLite bold (`1A`, `1B`, … from the bottom).
  - The size is written up the column: "225 x 450 mm".
- **The sections**, drawn full size under the column, lowest storey first, titled `1A - 1A` (TechnicLite bold). Each shows:
  - the cyan outline, with the long side across;
  - the closed link, rounded, with its two 135° hooks into the core at a corner;
  - a U-tie round each pair of middle bars more than 150 mm from a restrained bar;
  - the bars as circles, with their mark over and under each column of bars;
  - the link's mark on a diagonal arrow from corner to corner, and the tie's on an arrow to its leg;
  - both sides dimensioned (the office's D25).

## Bars

- **Starters** stand on the footing's mat with a 200 mm foot and rise through the 50 mm kicker to lap the first storey's bars. Three links hold them in the footing. Both the starters and these links are scheduled **on the column drawing**, under their column type; the foundation drawing refers to it.
- **Main bars** in each storey run from the kicker at the bottom of the storey, through the floor above, and lap the next storey's bars above that floor's kicker. The lap is the compression lap from Table 3.27 (40φ at C25). The bars of the storey below are cranked 1 in 10 at the lap so the upper bars sit in the corners. The cranks are not scheduled separately; their extra length is negligible.
- **At the top of a stack** the bars stop at the top of the floor (roof) level less cover and are turned into the beam, with a 12φ leg (shape 11).
- **Where a storey has fewer or smaller bars than the storey below**, the bars of the storey below still lap into it for the full lap length.
- **Main bars** are Y16, Y20 or Y25 only.
- **Links** are closed links (shape 51), R10 (mild steel, fyv 250), at the design spacing: no more than 12φ of the smallest main bar or the column's width (cl 3.12.7), and never closer than 175 mm. They continue through the beam–column joint at the same spacing, and the first link sits 50 mm above the kicker. Where a bar is more than 150 mm from a restrained bar, a single-leg tie with 135° hooks restrains the middle bars (cl 3.12.7.2). The tie is scheduled as its own mark and shown in the section and as its own zone on the elevation.

## Labels

As the office writes them: main bars and starters `6T1605`, links and ties `17R10-01-175`. Marks are two figures and restart at 01 in each column type, links first, then ties, starters and main bars from the bottom up. Sections are named by type number and storey letter: `3A` is the lowest storey of type C3.
