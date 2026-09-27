# Oracle Studio

Oracle Studio is the application `Launch Oracle.bat` starts: a local web app (`python -m oracle.studio`,
served on 127.0.0.1 only) that turns an architectural DWG/DXF into a structural General Arrangement.
This document is for developers. End users should read [HOW TO USE.md](../HOW%20TO%20USE.md).

## Why it is built this way

The earlier Phase 3–4 workflow asked the engineer to approve every view, level, observation and
proposal one at a time before any structure appeared, and its deterministic proposals were mechanical
(a column at every wall crossing). Engineers could not see a GA at all. Studio inverts that:

1. Produce a complete, sensible GA quickly, and show it straight away on the drawing.
2. Let the engineer correct it the way they would correct a junior's sketch: by pointing and clicking,
   or by saying what they want.
3. Keep the numbers honest: a model decides *where*, code decides *how big* and *whether it works*.

## The split of work

| Concern | Who | Where |
|---|---|---|
| Read the file, find the plans, units, layer meanings | code (existing interpretation layer) | `sheet.py` reusing `oracle.interpretation` |
| Read the structural grid and bubble labels, or derive one from the walls | code | `grid.py` |
| Line storeys up on one building grid | code (shared labels, else best axis overlap) | `grid.align_to`, `project.setup` |
| Measure walls along each grid segment, stairs, room names | code | `grid.plan_facts` |
| Decide where columns, beams and slabs go | **Claude** (vision + measured facts) | `ai.py`, `prompts/ga_engineer.md` |
| Beam members, spans, slab panels, sizes, loads, numbering | code | `ga.py` |
| Engineering checks | code | `ga.analyse_level` |
| Edits by the engineer | code, same operations Claude's answers go through | `ga.LevelGA`, `server.py` |

## The GA model

A GA lives entirely on the building grid, per framing level (`ga.LevelGA`):

- `columns`: grid intersections, e.g. `"B/3"`
- `beams`: grid **segments** between neighbouring intersections, e.g. `"B/3~B/4"`
- `slabs`: grid **bays**, e.g. `"B-C/3-4"`
- `sizes`: engineer overrides, keyed `col:B/3`, `beam:B/3-B/7`, `slab:1S4`

Everything else is derived by `analyse_level` on every request: a run of beam segments is split into
members at supports (a column, or a perpendicular beam passing through); slab bays merge into a panel
across any edge with no beam; spans, panel type (one-way when ly/lx > 2) and preliminary sizes follow
(BS 8110 span/depth rules of thumb; columns from a 12 kN/m² tributary load per floor, accumulated from the
top level down). Because the stored model is only three sets on the grid, an AI answer, a click and an undo
all produce the same kind of change, and nothing can drift off the grid.

**Framing levels.** Framing level *k* sits on top of framed storey *k*. Its columns rise through that
storey, and its beams and slab make the floor above. It is checked against the walls of the storey above
(walls with no beam under them are reported). The top storey's framing is the roof.

## The AI call

`ai.build_request` sends one message: an image of every framed storey plus the roof plan (rendered by
`raster.py` with Studio's own grid bubbles, so the labels Claude reads are exactly the references it may
use), the grid spacings, the measured facts per storey, and the task. The system prompt is
`prompts/ga_engineer.md`. The answer is structured output (`output_config.format`) with every reference an
`enum` of the grid's intersections.

- **Generate** returns the full layout (`_schema`), applied with `apply_layout`.
- **Revise** returns only edits (`_edit_schema`: add/remove column, beam run or slab rectangle), applied with
  `apply_edits`, so a change like "remove the column at N/6" takes well under a minute. Claude is shown the
  current GA, with element numbers and Oracle's checks, drawn on the images.

Model `claude-opus-5`, adaptive thinking with summarised display (streamed to the UI as "Claude's notes"),
effort `medium` for drafts and revisions and `high` for "Take extra care", with the server-side refusal
fallback enabled. On the 300-capacity dormitory, a draft took about 3 minutes and a revision about 45 seconds.

## Files

```
oracle/studio/
  __main__.py      launcher: picks a free port, opens the browser
  server.py        FastAPI app: JSON API + background jobs (open, generate, revise) + static web/
  project.py       project state, building grid, levels, analysis across levels, undo/redo, save/open
  sheet.py         open a drawing: views, plans pre-selected, per-plan linework in plan-local mm
  grid.py          grid extraction and labelling, derived grids, alignment, wall/stair/room facts
  ga.py            the GA model, analysis, preliminary sizing, checks
  ai.py            Claude request, schemas, applying answers
  raster.py        PNG of a plan (with or without the GA) for Claude and for export
  export.py        layered DXF of every framing level with a schedule
  settings.py      save the API key to .env after checking it
  roof.py          roof framing: perimeter beams, water-flow zones, supports across the flow, gap beams
  ga_import.py     read a GA drawing that already exists into the GA model
  staad.py         design basis, STAAD.Pro model writer, headless engine run, report parser
  bs8110.py        BS 8110 beam and column design, Table 3.15 slab loads
  design.py        analyse (STAAD) and design (BS 8110) the whole GA; results in projects/<drawing>.design.json
  detailing/       the five detail drawings (see below)
  prompts/ga_engineer.md   the engineering guidance Claude follows (editable by an office)
  skills/          the detailing rules, one skill per drawing, in plain English
  web/             index.html, style.css, app.js, design.js, details.js, tour.js: the interface (no build step)
oracle/ingestion/render.py   one ezdxf read -> DrawingDocument + visible linework (blocks expanded)
```

Projects are saved to `projects/<drawing>.studio.json` (gitignored) after every change and restored when
the same drawing is opened again.

## The STAAD model

`staad.build_model` writes a 3D model of the GA with the following features:
- **Slabs as plates.** Each slab bay is meshed into shells of 1 m or less, which share nodes with the beams. The beams are split at the mesh nodes, and the design stitches the pieces back into one profile per beam.
- **Plate loads.** Each plate carries its own weight, finishes and partitions (dead), and its panel's imposed load (by use, `loads.py`, BS 6399-1 Table 1), as element pressures. SELFWEIGHT is listed for the members only.
- **Load cases and combinations:**
  - 1: dead;
  - 2: imposed on the plates;
  - 3: imposed on members (the roof);
  - 10+p: the plate dead load that arrangement p leaves unloaded;
  - 20+p: the imposed load of the bays arrangement p loads.
- **Combination 100** is 1.4·1 + 1.6·2 + 1.6·3. **Combination 100+p** is 1.4·1 − 0.4·(10+p) + 1.6·(20+p) + 1.6·3: the loaded bays at 1.4Gk + 1.6Qk and the others at 1.0Gk (BS 8110 cl 3.2.1.2.2).
- **Results.** The report prints member forces, section forces and plate moments (PRINT ELEMENT STRESSES) for every combination. `design.design_all` designs from the envelope, and `design.slab_moments` turns the plate moments into Wood-Armer design moments per panel.
- **Pinned foundations.**
- **Beam ends.** The moment (MZ) is released at every discontinuous beam end, where no beam carries on along the grid line. Beams are continuous over interior supports.
- **Columns.** Sections are (along x, along y), with YD as the x dimension for a vertical member. MEMBER OFFSETS model columns that stand off the grid to be flush with the walls (`ga.column_offset`). In design, the ground-storey effective height uses β = 0.95 (pinned foot, Table 3.19).
- **Roofs without a slab** keep the load-line / Table 3.15 loading on the roof beams.

Sizes follow `bs8110.beam_sizes` and `bs8110.column_sizes` (the office's standard sections). Hand-set sizes are checked against them by `server.check_size`.

## Detail drawings

`oracle/studio/detailing/` turns the GA and its BS 8110 design into five working drawings, in the order a
detailer works. `run.py` orchestrates them and writes the DXFs, BBS CSVs, a manifest and a ZIP to
`projects/details/<drawing>/`. It refuses to run when the GA has changed since the design.

| Module | Drawing | Skill (the rules it follows) |
| --- | --- | --- |
| `foundation.py` | S-101 pad footings: designed from the reactions, grouped into types by size | `skills/foundation-detailing` |
| `beam.py` | S-201 continuous beams: elevations and sections; identical runs drawn once | `skills/beam-detailing` |
| `column.py` | S-301 column types (same sections storey by storey, governing bars and links) | `skills/column-detailing` |
| `slab.py` | S-401 slabs: Table 3.14 / 3.12 design, bottom and top plans, typical details, schedule | `skills/slab-detailing` |
| `stair.py` | S-501 dog-leg staircases: layout, section 3.10 design, plan and flight sections | `skills/staircase-detailing` |

These modules share some common pieces:
- `rules.py`: Table 3.27 anchorage and laps, BS 8666 shapes and cutting lengths, bar marks and callouts.
- `sheet.py`: A1 sheets, views at their own scales, layers, and the title block and notes.
- `bbs.py`: the bar bending schedule, drawn and as CSV.
- `preview.py`: sheet PNGs for the Details step, rendered on demand.

A skill and its module must agree. Change the rule in the skill, then the code.

## Tests

`tests/test_studio.py` covers the GA rules on hand-built grids (unit), and the whole pipeline on a
synthetic two-storey DXF built in memory, the AI layer with a fake Claude client, and the web API through
FastAPI's `TestClient` (integration). No API key, network or ODA converter is needed. `test_studio_design.py` covers the
BS 8110 design and the STAAD model and report parser, and `test_studio_roof.py` and `test_studio_existing_ga.py`
cover the roof framing and GA import. `test_studio_detailing.py` covers the detailing rules, the pad, slab and
stair designs against hand calculations, and all five drawings built from a real STAAD report.

## Limits

- Orthogonal grids only. Skewed or radial grid lines are reported and ignored.
- Columns sit on grid intersections and beams on grid lines. Off-grid members, cantilevers and transfer
  structures are reported, not modelled.
- The analysis covers dead and imposed load. It has no pattern loading and no wind yet.
- Detailing assumes the following:
  - pad footings, not combined footings or rafts (combined footings are flagged);
  - dog-leg stairs that fit the stair zone;
  - slabs supported on beams, with no flat slabs.

  An engineer checks every drawing before issue.
- View segmentation comes from the Phase 3 interpretation layer. On a sparse or unusual sheet the engineer
  may need to tick the right plan by hand on the Plans step.
