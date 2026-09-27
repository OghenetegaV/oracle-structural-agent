---
name: staircase-detailing
description: How Oracle Studio lays out, designs and details reinforced concrete dog-leg staircases (two flights and a half landing, spanning longitudinally between a landing beam and a floor beam) to BS 8110-1:1997 section 3.10, BS 8666:2005 and the Standard Method of Detailing Structural Concrete. Use when producing, checking or changing staircase design, stair plans and flight sections, or the staircase bar bending schedule.
---

# Staircase detailing

Implemented in `oracle/studio/detailing/stair.py`. The stairs are the stair zones the architectural plan shows (the stair, lift and ramp layers). A stair is detailed in each zone of the plan under a level that has a floor slab: that floor is the one the stair climbs to. Stairs up to a sheeted roof are not detailed.

## Layout (a dog-leg in the zone)

- The zone's long side is the direction of travel. Two flights run side by side across the short side, each (short side − 100)/2 wide, with a 100 mm gap between them. Where the flights would be narrower than 900 mm, the stair is reported: a zone that narrow is not a dog-leg, and the engineer lays it out.
- **Risers:** n = ⌈H/175⌉ for the storey height H. R = H/n. The first flight has ⌈n/2⌉ risers and the second the rest.
- **Going:** the zone's length less the half landing, over the treads of the longer flight. It lies between 250 and 300 mm. Where the zone is short, the going is 250 mm and the stair is reported as longer than the zone. Where the zone is long, the going is 300 mm and the spare length goes to the floor landing.
- **Check:** 2R + G between 550 and 700 mm (Approved Document K). The pitch is reported and should be no more than 42°.
- **The half landing** is as deep as a flight is wide, and not less than 1000 mm.

## Structure

- Each flight spans longitudinally with its half landing, as one member:
  - flight 1 runs from the floor beam at its foot to the landing beam at the far edge of the half landing;
  - flight 2 runs from the landing beam up to the floor beam at its head.
- The effective span L is the half landing plus the flight's run. The flight is simply supported (BS 8110 cl 3.10.1).
- **Loads per m² on plan (cl 3.10.1.2).**
  - Flight: gk = 24 × (waist / cos θ + R/2)/1000 + finishes.
  - Landing: gk = 24 × thickness/1000 + finishes.
  - qk = 3.0 kN/m² (BS 6399-1, stairs in residential and communal buildings).
  - n = 1.4gk + 1.6qk.
  - The bending moment and shear come from the actual load on each part, not a single average.
- **Waist.** 150 mm; if that fails, 175 mm; then 200 mm. A flight that fails at 200 mm is reported. The landing is as thick as the waist.
  - **Bending:** As = M/(0.87 fy z), with K ≤ 0.156, and at least 0.13% bh.
  - **Shear:** v = V/(bd) ≤ vc (Table 3.8).
  - **Deflection:**
    - basic span/d is 20 (simply supported);
    - × 1.15 where the flight occupies at least 60% of the span (cl 3.10.2.2);
    - × the Table 3.10 modification factor.
    - As in the slab skill, more steel is tried before a thicker waist.
- **Main bars** are Y12, Y16 or Y20 only, at 200, 175 or 150 mm (never more than 200): the lightest bar and widest spacing that are enough. Top bars at the supports follow the same rule. **Distribution bars** follow the slab rule (Y10 or Y12 at 125–200 mm).

## Bars (Standard Method of Detailing)

A re-entrant corner is one where a bar that followed the face would pull out of the concrete. At a re-entrant corner the bars **cross and anchor**; they never follow the corner round.
- **The soffit kink where a flight meets a landing above it (flight 1).**
  - The flight's bottom bars run straight up past the kink into the landing, to its top cover, and then along the top for the rest of a full tension anchorage (Table 3.27).
  - The landing's bottom bars run straight past the kink until they meet the flight's top layer, then turn down the flight for a full anchorage.
- **The soffit kink where a landing meets the flight above it (flight 2)** is not re-entrant, so one bar follows the soffit through it.
- **Top bars at the supports** give half the main steel and extend 0.15L into the span:
  - at a landing beam, an L-bar turned down into the beam;
  - at a floor beam, a bar bent to the pitch that runs into the floor slab.
- Bars bent to the pitch are BS 8666 shape 99 (a dimensioned special). Their dimensions are in the schedule and on the section.
- **Distribution bars** run across the flight under the main bars, at the bottom over the whole length and at the top under the top bars.

## What is drawn, for each stair type

Stairs of the same zone size and storey height are one type (ST1, ST2, …).

- **A plan, 1:50:** the zone, both flights with every tread line and the riser numbers, the arrow up, the half landing and its level, the landing beam, the floor beam, the dimensions, and the section marks.
- **Section A–A (flight 1) and section B–B (flight 2), 1:25:**
  - the steps, the waist and the landing, with the beams in section;
  - every bar with its callout and the anchorages at the kinks;
  - the levels, the riser and going, and the waist.
- **The design summary:** R, G, n, pitch, L, the loads, M, the bars, and the deflection check.
- The bar bending schedule.
