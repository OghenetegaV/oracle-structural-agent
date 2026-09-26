# Phase 4A: Architectural Observation Recognition

The first stage of the larger Phase 4 plan (AI-assisted structural intent, GA generation, conversational review). It
touches only how architectural observations are proposed; nothing about structural intent, the engineer-decision
mechanism, or the approved projections changed.

## What this stage was for

Oracle already turns raw CAD linework into architectural OBSERVATIONS (walls, doors, grid axes, ...), kept apart
from raw CAD entities and from structural fact. What it did not have was a distinct, swappable RECOGNITION layer:
the rules that decide what counts as one observation were fused into a single function.

## What changed

**A recognizer abstraction** (`oracle/interpretation/recognizers.py`): `ObservationRecognizer` (structural typing —
anything with a matching `propose(region, layer_class, layer_conf, unit_factor, *, plan) -> list[ObservationSpec]`
satisfies it, no inheritance required). `DeterministicRecognizer` wraps the existing rule-based reading unchanged.
`AIObservationRecognizer` is the same shape for a future computational or AI-backed reader; `NullAIRecognizer` is the
default and always proposes nothing, so passing no `ai=` argument runs Oracle exactly as the deterministic rules
alone always have — no API key, no network call, no dependency on an external provider anywhere in `oracle.core` or
`oracle.interpretation`. `default_recognizers(ai=None)` and `recognize_plan(...)` (which simply concatenates every
recognizer's proposals) replace the direct call to `plan_observations` in the pipeline.

**Stair and handrail linework is not proposed at all.** An earlier version of this stage grouped stair-layer lines
into per-stair `stair_opening` observations (their treads and stringers, one group per stair). On review that
turned out not to be needed: a "STAIR" text label (with its enclosure) is still observed — that is a labelled
space — but raw stair-layer and handrail-layer linework is skipped before it ever becomes a proposal
(`plan_observations` in `oracle/interpretation/observations.py`). Neither carries a structural reading worth an
engineer's time, so neither is reviewed, approved, or offered as a structural candidate. On the real dormitory
drawing this removed 7 whole-floor stair-layer lumps and every handrail observation from the review queue entirely.

## What did not change

The observation vocabulary (minus the retired `stair_linework`/`handrail`/`stair_opening` kinds), review mechanism,
decision authority, and schema are unchanged. No schema version bump was needed either way:
`ArchitecturalObservation.kind` is an open, checked-format vocabulary (lower_snake_case), not a fixed enum.

## Limitations

- No AI or computational recognizer is implemented yet, only the abstraction and its null default.
- Wall, door, window, opening and grid recognition were not restructured in this stage.
- If stair or handrail linework ever needs to be reviewed again (for example, a stair landing that doubles as a
  slab opening), it returns through the same seam: a new recognizer, or a narrower condition than "any stair-layer
  line", not a revert of this change.
