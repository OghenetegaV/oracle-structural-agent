---
name: column-detailing
description: How Oracle Studio details reinforced concrete columns to BS 8110-1:1997, BS 8666:2005 and the Standard Method of Detailing Structural Concrete, from the footing starters to the roof. Use when producing, checking or changing column detail drawings, column laps, kickers, links, column types or the column bar bending schedule.
---

# Column detailing

Implemented in `oracle/studio/detailing/column.py`. The bars and links in each storey come from the BS 8110 column design on the Design step. The footing depth comes from the foundation design (the foundation-detailing skill).

## Column types

A **column stack** is one column position followed up through the building: every storey it rises through, from its footing (or from the beam it starts on) to where it stops. Stacks with the same section in every storey are one **column type** (C1, C2, …, as the office marks them). Each storey of a type is built with the heaviest bars and the closest links that any of its columns needs in that storey, which is conservative and keeps the number of types small. One detail is drawn for each type, listing the grid positions it applies to. Types are numbered in the order of the grid.

## Sections and position

- Columns are the office's standard sections: 225 × 225, 225 × 300, 225 × 350, 225 × 450, then wider (250, 300, …) with the long side in 50 mm steps. The long side is never more than four times the short side (BS 8110 cl 1.2.4.1); beyond that it is a wall.
- A rectangular column lies along its wall. Where it is longer than the 225 mm wall, or stands at a wall end or corner, it stands off the grid node so that its faces are flush with the wall faces: an eccentric column. The GA, the STAAD model (member offsets) and every drawing show it at its true position. The footing is centred under the column, not under the grid node.
- The column types are grouped by these sections, storey by storey, including which way the long side lies.

## What is drawn for each type

- **An elevation, 1:50**, from the top of the footing to the top of the stack:
  - each floor level as a line with its level in metres (the ground floor is ±0.000);
  - the beams at each floor as stubs on both sides, as deep as the deepest beam framing into the column there;
  - the 75 mm kicker above the footing and above every floor;
  - the main bars, with the lap above each kicker dimensioned;
  - the link zones labelled with their number, mark and spacing;
  - the storey heights dimensioned.
- **A cross-section of each storey, 1:25**, marked on the elevation: the concrete, the link, every bar in its true place, and the callouts.
- The bar bending schedule for all columns.

## Bars

- **Starters** come from the footing (see foundation-detailing). They are scheduled with the footing.
- **Main bars** in each storey run from the kicker at the bottom of the storey, through the floor above, and lap the next storey's bars above that floor's kicker. The lap is the compression lap from Table 3.27 (40φ at C25). The bars of the storey below are cranked 1 in 10 at the lap so the upper bars sit in the corners. The cranks are not scheduled separately; their extra length is negligible.
- **At the top of a stack** the bars stop at the top of the floor (roof) level less cover and are turned into the beam, with a 12φ leg (shape 11).
- **Where a storey has fewer or smaller bars than the storey below**, the bars of the storey below still lap into it for the full lap length.
- **Main bars** are Y16, Y20 or Y25 only.
- **Links** are closed links (shape 51), R10, at the design spacing: no more than 12φ of the smallest main bar or the column's width (cl 3.12.7), and never closer than 175 mm. They continue through the beam–column joint at the same spacing, and the first link sits 50 mm above the kicker. Where a bar is more than 150 mm from a restrained bar, an extra link or a tie restrains it (cl 3.12.7.2). With 225 and 300 mm columns this does not arise, and the drawing says so when it does.

## Labels

As in the beam skill: `4Y16-03`, `24R10-07-175`. A section is lettered by its column type and storey, for example `C3-1` for the ground storey of type C3.
