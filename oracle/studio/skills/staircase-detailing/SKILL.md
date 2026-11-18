---
name: staircase-detailing
description: How Oracle Studio reads, designs and details reinforced concrete staircases of every common kind (straight, straight with a landing, dog-leg, half-turn round a spine wall, open-well half-turn, quarter-turn, three-flight, three-quarter turn, any of them with winders) to BS 8110-1:1997 section 3.10, BS 8666:2005 and the Standard Method of Detailing Structural Concrete, in the scheme the engineer chooses. Use when producing, checking or changing staircase design, stair plans and flight sections, or the staircase bar bending schedule.
---

# Staircase detailing

Implemented in `oracle/studio/detailing/stair_read.py` (reading the stair from the plan) and `oracle/studio/detailing/stair.py` (the design and the drawing). The stairs are the stair zones the architectural plan shows (the stair, lift and ramp layers). A stair is detailed in each zone of the plan under a level that has a floor slab: that floor is the one the stair climbs to. Stairs up to a sheeted roof are not detailed.

**Shared rules.** This drawing also follows the detailing-conventions skill (`oracle/studio/skills/detailing-conventions/SKILL.md`): drawn full size, no bar longer than 11.5 m (longer runs lapped), identical bars share one mark and one callout line with the summed count, callouts clear of axes, beams and one another, sections only at the critical places and showing what is attached, and every cut marked.

## Reading the stair from the plan

Every riser drawn is one line.

- **Flights:** runs of three or more lines, all about as long as each other (the flight's width, at least 600 mm), at an even spacing between 180 and 400 mm (the going). A line cut away by the plan's break line is put back.
- **Turns:** what lies between one flight and the next.
  - **Winders:** two or more riser lines in the turn, fanning round a corner or crossing it.
  - **Landing:** no riser lines in the turn.
  - The ground before the first flight and after the last is read the same way: winders on the way to a floor.
- **The order of the flights:** the chain that joins them all most closely. A flight in line with the last is joined through a landing between them. One alongside it is joined by a half turn, which needs room beyond the flights' ends for its landing. One at right angles is joined by a quarter turn.
- **Up:** the stair rises the way its step numbers increase. With no numbers, an UP note sits at the stair's start and a DN note at its top. With neither, the direction is assumed and the engineer is told.
- **Between flights side by side** there may be:
  - a thin divider or balustrade, less than 150 mm (a dog-leg);
  - a spine (newel) wall, 150 mm or more, with both its sides drawn;
  - an open well.
- **The kind of stair**, named from how far the stair turns in all:
  - **0°:** straight, or straight with a landing.
  - **90°:** quarter-turn.
  - **180°:** dog-leg, half-turn round a spine wall, open-well half-turn, or three-flight (two quarter landings).
  - **270°:** three-quarter turn.
  - **360°:** full turn.
  - "With winders" is added where the stair has them.
- **Spiral and helical stairs:** lines fanning from one centre with no straight flight. They are reported, not designed: BS 8110 gives no simplified method for them.
- **A zone that cannot be read** is laid out as the office's dog-leg (below) and said so.

**Risers.** Where the architect numbers the steps, the plan is right:
- steps missing from the plan (for example 1–6, on the floor below) continue the first flight in a straight line, and the engineer is told;
- a storey height that gives risers outside 140–180 mm is reported for checking.

With no numbers, the risers drawn are kept if they give a riser of 140–180 mm. Otherwise the flights are adjusted to ⌈H/175⌉ risers, and the engineer is told.

**Stair types.** Stairs that are the same are one type (STAIRCASE TYPE 1, 2, …), whether turned, mirrored or read in the other direction.

## The office's dog-leg (a zone that cannot be read)

- The zone's long side is the direction of travel. Two flights run side by side across the short side, each (short side − 100)/2 wide, with a 100 mm gap.
  - Where the flights would be narrower than 900 mm, the stair is reported.
- n = ⌈H/175⌉ risers, R = H/n. The first flight has ⌈n/2⌉ risers.
- The going is the zone's length less the half landing, over the treads, between 250 and 300 mm.
- The half landing is as deep as a flight is wide, and not less than 1000 mm. It stands on a 225 mm blockwall.

## Checks (Approved Document K, BS 5395)

- 2R + G between 550 and 700 mm.
- Pitch no more than 42°.
- Risers no higher than the office's 175 mm.
- Flights at least 900 mm wide.
- No more than three winders to a quarter turn.

## Structure: the scheme (BS 8110-1 section 3.10)

The engineer chooses the scheme for each stair type on the Design step; the office's default is the first.

1. **Flights span along (default).** Each flight spans along its length, with its landings, as one simply supported member.
   - It runs from the support at its foot to the support at its head. That is the floor beam, or the thickened ground slab at a ground floor foot. At a landing, it is the wall under the landing's far edge (a 225 blockwall hollow filled with lean concrete, as the office builds it) or a beam.
   - The effective span runs between the centres of the supports.
   - A landing in line between two flights is carried on a 225 × 450 landing beam across its middle.
2. **Landings span across.** Each landing spans across on its side walls, and the flights span between the landings.
   - At a landing end the flight's span reaches half the landing, at most 1 m (cl 3.10.1.4).
   - Each landing is designed as a one-way slab over its width. It carries the flights' reactions spread over its depth.
3. **Flights span across.** Each flight spans across its width between walls on both sides: a spine wall, or the stair's walls each side.
   - It is a one-way slab of effective span = the clear width + d (cl 3.4.1.2, as for beams), basic span/d 20.
   - The waist is the depth: the steps are load, not strength.
   - Main bars run across the flight in the bottom, with half the main steel over each wall as L-bars. Distribution bars run along the flight.
   - Where a flight has no wall on both sides, the scheme is refused and the flight spans along.
4. **Cantilever steps.** Each flight cantilevers from the wall on one side.
   - L = the width + d/2, basic span/d 7.
   - Main bars are in the top, anchored a full anchorage into the wall and turned down at the free end.
   - The wall must hold the fixing moment (reinforced concrete, or masonry with enough load on it): the engineer is told to check it.

**Loads (cl 3.10.1).**
- Flight: gk = 24 × (waist / cos θ + R/2)/1000 + finishes.
- Landing: gk = 24 × thickness/1000 + finishes.
- Winders, formed in concrete on the landing slab and cast with it: their average height over the landing is added to it.
- qk = 3.0 kN/m² (BS 6399-1, stairs in residential and communal buildings).
- n = 1.4gk + 1.6qk.
- Where two flights at right angles share a landing (a quarter landing, an open well), each carries half the load on the common area (cl 3.10.1.3).
- The moment and shear come from the actual load on each part along the span, not a single average.

**Design.**
- One waist for the stair: 150 mm; if any flight or landing fails, 175 mm; then 200 mm. A stair that fails at 200 mm is reported.
- Each flight has its own bars. The landing is as thick as the waist.
- **Bending:** As = M/(0.87 fy z), with K ≤ 0.156, and at least 0.13% bh.
- **Shear:** v = V/(bd) ≤ vc (Table 3.8).
- **Deflection:**
  - basic span/d is 20 (simply supported) or 7 (cantilever);
  - × 1.15 where the flight occupies at least 60% of the span (cl 3.10.2.2);
  - × the Table 3.10 modification factor.
  - More steel is tried before a thicker waist.
- **Main bars** are Y12, Y16 or Y20 only, at 200, 175 or 150 mm (never more than 200): the lightest bar and widest spacing that are enough. Top bars at the supports follow the same rule. **Distribution bars** follow the slab rule (Y10 or Y12 at 125–200 mm).

## Bars (Standard Method of Detailing), for flights spanning along

A re-entrant corner is one where a bar that followed the face would pull out of the concrete. At a re-entrant corner the bars **cross and anchor**; they never follow the corner round.
- **The soffit kink where a flight meets a landing above it (at its head).**
  - The flight's bottom bars run straight up past the kink into the landing, to its top cover, and then along the top for the rest of a full tension anchorage (Table 3.27).
  - The landing's bottom bars run straight past the kink until they meet the flight's top layer, then turn down the flight for a full anchorage.
- **The soffit kink where a landing meets the flight above it (at its foot)** is not re-entrant, so one bar follows the soffit through it.
- **Top bars at the supports** give half the main steel and extend 0.15L into the span:
  - over a wall or beam under a landing, an L-bar turned down into it;
  - at a floor beam, a bar bent to the pitch that runs into the floor slab;
  - at a landing that spans across, a bar over the kink, along the landing and up the flight.
- Bars bent to the pitch are BS 8666 shape 99 (a dimensioned special). Their dimensions are in the schedule and on the section.
- **Distribution bars** run across the flight under the main bars, at the bottom over the whole length and at the top under the top bars.

## What is drawn: the office's house style

The drawing follows the office's sample `sample_details_dwg/staircase-reinforcement-detail-and-BBS.dwg`. It is one A1 sheet per stair type at 1:50 (more if needed), everything drawn at its true size in millimetres. The bar marks start at 01 for each type, flight 1's bars first.

- **The title** "STAIRCASE" in large green bold capitals across the top.
- **The arrangement plan**, titled "STAIRCASE TYPE 1 ARRANGEMENT / GROUND FLOOR - 1ST FLOOR / 2 NO. THUS". A read stair, or one not in the default scheme, adds "(QUARTER-TURN; FLIGHTS SPAN ALONG)". The plan shows:
  - the stair as read from the plan, on its grid: the grid lines with red bubbles beyond the columns;
  - the columns solid green with their types (C1 …);
  - the landings in yellow, and the flights and their treads and winders in orange, with one tread dimensioned;
  - the walls under the landings hatched, with the note "DOUBLE 225mm BLOCKWALL HOLLOW FILLED WITH LEAN CONCRETE" (one wall: "225mm BLOCKWALL …");
  - a spine wall hatched, with its note;
  - the plan's dimensions along the top and down the side, at every change;
  - each flight's section mark (its number) at both ends of the flight: a circle with the number and a solid triangle pointing the way the section looks.
- **The reinforcement plan**, titled "DETAILS OF STAIRCASE TYPE 1 / …", beside it:
  - each set of bars drawn once in red, along or across its flight;
  - its span line with open arrows at the first and last bar, and a dot where it crosses the bar;
  - span lines run out to the labels: bars along the plan's long side up to the top, their labels reading down; the others out to the left;
  - landings designed on their own have their bars too.
  - Labels are the office's: `8-T1611-200crs. (T)` (count, T, size, two-figure mark, spacing, layer). Distribution bars in both layers are one label: `16-T1005-200 crs. (T&B)`.
- **The quantity table** beside the plans, "Quantity Table (STAIRCASE TYPE 1)", in a double frame:
  - BM, SIZE, No. of Bars, No. Thus., Total No., Length (mm);
  - FORM: each bar's shape in red with its lengths;
  - TOTAL LENGTH (m) for T10, T12, T16 (and T20 if used);
  - then TOTAL LENGTH (m), UNIT WEIGHT (Kg/m), WEIGHT (Kg) and T. WEIGHT (kg).
- **A section along every flight**, the last flight first. Each is drawn twice side by side, with a landing on the left as the office draws them (a flight with a landing only at its head is mirrored to do so).
  - **Plain, with its dimensions:**
    - the treads and risers as "8 No Equal Threads @ 300mm" and "9 No Equal Risers @ 167mm";
    - one tread and one riser;
    - each landing's length and its thickness at the edge;
    - the slope's length along the soffit;
    - the waist on a leader: "175mm WaisT";
    - at a ground floor foot, the slab thickened 675 × 175 on the earth; otherwise the floor beam;
    - each wall under a landing, hatched and broken off, with its note; a landing that spans across is broken off with "LANDING SPANS ACROSS (SEE PLAN)";
    - winders formed on a landing, with the note "WINDERS FORMED ON THE LANDING";
    - the small levels, from natural ground.
  - **With its bars:** the same outline and slope. Each bar is drawn red at its true place, with its mark on a shelf and a leader with a solid arrow. The bars across the flight are red dots, every fourth marked along the slope.
  - The title "SECTION 1-1 (FLIGHT 1)" has a circle at its start and a double underline (black over red).
- **A section across each flight** that spans across or cantilevers, "SECTION ACROSS FLIGHT 1 (CANTILEVER)":
  - the waist and the step over it, between its walls or out from its wall;
  - the main bars into the walls and the top bars over them;
  - the distribution bars end on, and the width dimensioned.
- The BS 8666 bar schedule is also written as a CSV.
