# Phase 4: Structural Intent

Oracle now sits one layer above the drawing: between the **approved architectural model** and the **BuildingModel** there is a layer of **structural intent**.
It records what Oracle believes may be structurally relevant, without pretending any of it is fact. Phase 4 ends at *approved structural intent*. It does not
design anything.

```
DWG/DXF -> ingestion -> architectural interpretation -> engineer review -> APPROVED ARCHITECTURE
   -> structural intent engine -> structural CANDIDATES (proposals) -> engineer review -> APPROVED STRUCTURAL INTENT
   -> structural model builder -> BuildingModel -> (future) design and analysis
```

Two boundaries hold everywhere: **an architectural observation is not a structural element**, and **an Oracle candidate is not an engineer decision**.

## 1. Purpose
An engineer can review what the drawing might mean structurally (a possible column, a possible structural wall, a possible slab panel, a possible transfer) and
approve, reject, modify or comment on each proposal, with the evidence one click away and the original drawing never touched.

## 2. Architecture
| Layer | Package | Role |
|---|---|---|
| Domain | `oracle/core/structural.py`, `structural_ops.py`, `approved_intent.py` | records, lifecycle, validation, read-only projection (no CAD, no Tk) |
| Reasoning | `oracle/structural_intent/generate.py` | proposes from `approved_architecture()` only; imports `oracle.core` only |
| Transition | `oracle/structural_intent/builder.py` | the only path into the BuildingModel; reads `approved_structural_intent()` only |
| Application | `oracle/application/structural_review.py`, session methods | rows, cards, overlay, decisions |
| Interface | `oracle/ui/review_screen.py` (Structural mode) | candidate review inside the existing workspace |

Structural reasoning runs on a saved project in a fresh process with no CAD reader imported (tested by importing nothing but `oracle.core` and `oracle.structural_intent`).

## 3. Candidate model
`StructuralCandidate`: id (`SC-0001`), `kind`, `source_id` (a candidate never floats between sources), proposed `role`, `condition`, `reason`, `confidence`,
typed `evidence`, levels (`level_key`, `level_to_key`, `level_id`), `geometry_mm` and its `frame`, `group_id` (alternatives), `required`, `origin`
(`oracle` or `engineer`), `status`, `decision_id`, `modified_from`, `superseded_by`, engineer-supplied `attributes`, `clarification_ids`, `realised_as`.
Kinds: column, beam, wall, slab panel, stair, opening, grid reference, support, transfer, foundation candidates.

## 4. Structural roles
`ROLES` (module data, extensible): column, beam, slab, wall, foundation, stair, ramp, opening, support, transfer, brace, non_structural, unknown. A candidate may
start as `unknown` and ask the engineer.

## 5. Conditions
`existing`, `retained`, `new`, `demolished`, `unknown` (default). They are stated by the engineer, never inferred from the drawing. A `demolished` item is the
engineer's decision but inactive: it is not in the active model.

## 6. Evidence
Every candidate cites typed `EvidenceRef`s (`observation`, `view` or `clarification`) with an **exactness**: `exact` (one source entity) or `aggregated` (many
entities in one observation, traceable only to a sample). Claiming `exact` for an aggregated observation is refused on load. Accepting a proposal creates typed
`EvidenceLink`s to its approved observations and `trace(Target.structural(id))` walks: candidate -> proposal provenance -> decision -> evidence link ->
observation -> provenance -> source (file, revision, sha256) -> original entity. Evidence must itself be engineer-approved: an unapproved reading supports nothing.

## 7. Engineer authority
`add_structural_proposals` accepts only PROPOSED, Oracle-origin records. `decide_candidate` / `decide_relationship` are the only ways out of PROPOSED and each needs
an accepted **engineer** decision about that very proposal. An Oracle or AI decision, a proposed decision, or a decision about something else is refused. Outcomes:
**accept** (may state the condition; competing alternatives are SUPERSEDED, kept), **reject** (kept; dependent relationships set aside), **modify** (Oracle's
proposal becomes OVERRIDDEN and unchanged; the engineer's version is a new candidate with `modified_from`, role, condition and any values they supply).
**Ask Engineer** keeps the engineer's words verbatim (author, time, target, decision, provenance) as a clarification attached to the proposal; it does not change
the proposal or become a classification. The engineer can also state intent Oracle never proposed (`add_engineer_candidate`); it rests on their recorded words.
Everything is re-verified on load (`structural_ops.check_all`): an accepted candidate without a decision, evidence that does not exist, an Oracle-signed decision,
another source's evidence without a decision, an unlinked acceptance, two accepted alternatives, or a size on an Oracle proposal cannot be loaded.

## 8-10. Support, continuity, transfer
`StructuralRelationship` (`support`, `continuity`, `transfer`) between candidates of one source. The engine proposes: a beam end near a column symbol (support);
column symbols on consecutive levels within 250 mm (continuity; "the same position does not prove the same column"); and an upper column with no column below
(`possible_transfer`, with the beam beneath it if one exists). A possible transfer is a **required** decision and raises an ERROR issue (`discontinuous_column`);
Oracle never repairs it or declares it a transfer: the engineer decides whether it is a transfer, a modelling error, a drawing ambiguity or an intentional offset.
Accepting a relationship needs its candidates accepted first and closes the question it raised.

## 11. Levels
Candidates carry the drawing's own level keys; `level_id` is set only when an engineer established that level. Otherwise `level_id` is None (unresolved): no
elevation is invented and the builder will not build it. A finished level is never turned into a structural one.

## 12. Multiple sources
Nothing is chosen silently. `project.architecture` refuses when there are several sources; generation and the projection require a named source; no proposal or
decision is carried between revisions; storey heights that the sources give differently are exposed as an ERROR issue and neither is chosen.

## 13. Approved projection
`project.approved_structural_intent(source_id)` returns frozen dataclasses of only ACCEPTED, engineer-approved records (items, relations, engineer guidance) plus the
required decisions still open. Immutable (frozen dataclasses, tuples, read-only mappings), no CAD vocabulary, no handles.

## 14. BuildingModel transition
`build_structural_model(project, source_id)` reads the projection and creates an element only where the intent carries everything the model requires from the
engineer: an established level, real geometry, and an engineer-supplied section (column, beam) or thickness (slab). Otherwise it reports why not: demolished,
architectural-only, aggregated linework, unresolved level, missing section. Elements keep typed evidence (EvidenceLinks under the accepting decision, and
`candidate.realised_as`), so `trace(element)` reaches the source. No candidate can reach the model any other way.

## 15. UI workflow
Inside the existing workspace: `Drawing > Architectural review > Structural review > Structural intent`. The **Structural** tab lists what to decide (grouped;
competing readings are one row); a card shows WHAT ORACLE SEES, WHY, EVIDENCE and the actions Accept, Modify..., Reject, Ask Engineer, Review evidence. Proposals
are drawn dashed amber on the reserved structural overlay; approved intent is solid green; the drawing stays the clean structural rendering with Original Drawing
one click away. Continuity and support suggestions are informational and live in Evidence & Details.

## 15b. Reading the plan: measured walls and grid axes
A layer name alone gives one lump of linework per floor, so Oracle also measures the plan (`oracle/interpretation/structure_geometry.py`, architectural facts only):
- **Wall segments** (`wall_segment` observation): two straight lines parallel to a drawing axis, 75-600 mm apart, facing each other for at least 150 mm, nothing between
  them, each the nearest to the other. The observation is the wall's rectangle, so its centre line, thickness and length; it lists every line it was measured from.
  Walls drawn in pieces are joined; diagonal and curved walls and plans drawn rotated in the sheet stay as the aggregated layer observation.
- **Grid axes** (`grid_axis` observation): a long grid line (at least 40% of the longest) with the nearest short label near an end.
- **Measured evidence** is a third honest kind beside exact (one entity) and aggregated (many, traced to a sample): every source line of the measurement is listed and
  traceable, so a measured wall can be located, unlike a layer lump. A claim of `measured` for an observation whose lines are not all listed is refused on load.

The engine then speaks in the drawing's own grid names ("Wall along grid B, from 3 to 5", "Column or wall at grid B/3") and gives each wall a plain, reviewable
likelihood from stated cues: thickness, lying on a grid line, being on the outer edge of the plan, a wall directly above or below (needs aligned plans and
established levels), and enclosing a stair, lift or shaft (`WALL_BASE` and the weights in `_wall_score`). Every cue is listed in the proposal's reason; none is proof.
A wall with no cue for a structural role leans "architectural partition" and is informational (not a required decision). A squat, roughly square block is also
offered as a column (higher where two grid lines cross), beside the short-wall and partition readings. Oracle never supplies a size.

In the review list walls are grouped by the reading Oracle finds more likely ("Walls likely structural", "Walls likely partitions"). Selecting a group shows what
it is and offers **Accept Oracle's reading for all**: one question (the condition), then one recorded engineer decision PER proposal (never one decision for
many), each still changeable.

## 16. Limitations
- Grid names and positions are used to describe and score proposals, but grid-cell slab panels are not proposed yet (a slab panel is the whole footprint, low confidence).
- Walls are measured only when drawn as two parallel lines along the drawing axes; other walls remain layer linework with competing readings and no per-wall geometry.
- Wall likelihoods are stated heuristics (`generate.py`), not calibrated: on a drawing where every partition stacks and is 225 mm, thickness and stacking alone do not tip it.
- Beams in most drawings are aggregated: supports and spans cannot be inferred until an engineer separates them.
- Continuity and transfer need plans aligned to the building frame and established levels.
- The engine's confidences are pinned heuristics (documented constants in `generate.py`), not statistics.
- The builder creates columns, beams, slabs, stairs and openings; walls and foundations are not built in this phase.
- Free text is preserved, never interpreted.

## 17. Future design-engine lifecycle
`approved_structural_intent()` is the input a design engine consumes; sizing, loads, materials, analysis, reinforcement and drawings are later phases and will
need their own decisions, evidence and readiness rules on top of this.

## Schema
0.6.0 adds the top-level `structural_candidates` and `structural_relationships`, the `structural` target scope and the readiness blocker `structural_decision`.
The existing 0.5.0 (engineer clarifications, decision reason codes) was already in use, so structural intent is 0.6.0 rather than a second, incompatible 0.5.0.
A 0.5.0 file migrates with empty registries; nothing is migrated into a structural conclusion; unknown fields and future versions are refused.

## Phase 3.5 bypasses closed first
`resolve_issue` needs an engineer decision for ERROR/BLOCKING (also verified on load); `set_value_status` cannot relabel ASSUMED/INFERRED as SOURCE/DERIVED/
CALCULATED without provenance or a decision; `save()` validates; `establish_levels` requires an engineer decision; `project.architecture` and `render_report` no longer
silently use the first source; level keys are validated and unique.
