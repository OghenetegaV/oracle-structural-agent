---
name: foundation-detailing
description: How Oracle Studio designs and details isolated pad footings under columns, from the STAAD.Pro support reactions, to BS 8110-1:1997 and the Standard Method of Detailing Structural Concrete. Use when producing, checking or changing foundation (pad footing) design, the foundation layout, footing details or their bar bending schedule.
---

# Foundation detailing: pad footings

Implemented in `oracle/studio/detailing/foundation.py`. The loads are STAAD's support reactions from the Design step: dead (Gk), imposed (Qk) and ultimate (1.4Gk + 1.6Qk). The soil is the allowable bearing pressure in the design basis.

**Shared rules.** This drawing also follows the detailing-conventions skill (`oracle/studio/skills/detailing-conventions/SKILL.md`): drawn full size, no bar longer than 11.5 m (longer runs lapped), identical bars share one mark and one callout line with the summed count, callouts clear of axes, beams and one another, sections only at the critical places and showing what is attached, and every cut marked.

## Design (BS 8110-1)

1. **Plan size from the service load.** N = Gk + Qk, plus 10% for the footing and backfill. Area = N / allowable bearing. The footing is always square, side B, at least 1000 mm and rounded up to the next 50 mm (1000, 1050, 1100, …).
2. **Thickness.** Start at h = 300 mm, then 350, 400, 450 and 500 mm only if needed, until all of the following pass (d = h − cover − one bar). A footing that fails at 500 mm is reported for the engineer:
   - bending at the column face, cl 3.11.2.2: M = p·B·a²/2, with p = N_ult / B² and a = (B − c)/2. K ≤ 0.156, so no compression steel.
   - shear across the full width at d from the column face, cl 3.11.3.3: v ≤ vc (Table 3.8, with the steel provided).
   - punching at 1.5d from the column face, cl 3.7.7: v = V / (u·d), with u = 4(c + 3d), and v ≤ vc.
   - the column face, cl 3.7.7.2: N_ult / (4c·d) ≤ 0.8√fcu and 5 N/mm².
3. **Bottom steel.** As = M / (0.87 fy z), and at least 0.13% bh. The same both ways. Y10 or Y12 only, at 200, 175, 150 or 125 mm: Y10 before Y12, and the widest spacing that gives enough steel. The bars are straight (shape 00) and run the full width less cover. Where 1.5d is more than a, the bars are checked for anchorage beyond the column face (cl 3.11.2.2). Where the check fails, they are bent up at the ends (shape 21).
4. **Starter bars.** The ground-storey column bars, as L-bars (shape 11) standing on the bottom mat. The foot is 200 mm, turned in, as the office draws it. They run up through the footing, a 50 mm kicker, and a compression lap (Table 3.27) above the kicker. Three R10 links hold them in the footing. The starters and these links are scheduled on the column drawing (S-301), under their column type; the foundation drawing shows them and refers to it.
5. **Types.** One type per footing size (F1, F2, … from the smallest). Every footing of a size is built with the deepest thickness and the heaviest mat any of them needs, which is conservative and keeps the setting-out simple. Each footing's calculation says when it was built as its type's governing footing.
6. **Blinding.** 50 mm of C15 blinding under every footing. The cover to the footing steel is the foundation cover in the design basis (50 mm, cast against blinding).

Where two footings would overlap or come within 300 mm of each other, the design says so. They should be a combined footing, which the engineer designs.

## What is drawn

- **Foundation layout**, at the largest of 1:100, 1:125, 1:150 or 1:200 that fits the sheet: the building grid with its bubbles, every footing drawn to size at its column and labelled with its type, and the columns.
- **A detail of each footing type**, 1:25: a plan with the bottom bars both ways and the column; a section through the footing showing the blinding, the bars, the starters with their foot, the kicker and the lap, the ground level, the founding level and every dimension.
- **A schedule of footing types**: type, how many, size, thickness, bars both ways, the column refs they sit under, and the design pressure.
- The bar bending schedule.

## Labels

As in the beam skill: `9Y12-01-200 B1` for the bottom mat in one direction and `9Y12-02-200 B2` for the other (B2 on top of B1); starters `4Y16-05`.
