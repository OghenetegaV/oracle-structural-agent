# Phase 4B: Structural Intent + Preliminary GA Generation

Builds on [PHASE_4_STRUCTURAL_INTENT.md](PHASE_4_STRUCTURAL_INTENT.md) and [PHASE_4A_OBSERVATION_RECOGNITION.md](PHASE_4A_OBSERVATION_RECOGNITION.md).
Phase 4 already let Oracle propose structural candidates *read from what is drawn* (a column symbol, a measured wall). Phase 4B adds a second kind of
proposal: a **preliminary General Arrangement**, *synthesised* from the approved architecture where nothing is drawn to read — most plans have no
column or beam layer at all. It never designs anything; it never becomes ready merely by being generated; every value it suggests is explicitly a
suggestion until an engineer confirms it.

## What's new

- **`proposed_attributes`** (`oracle/core/structural.py`): a candidate now carries two attribute maps. `attributes` is unchanged from Phase 4 — the
  engineer's own confirmed value, and the only thing the BuildingModel builder ever reads. `proposed_attributes` is Oracle's *suggestion* — a default
  section, a proposed slab classification, a proposed support condition — on any candidate, of either origin, but never authoritative and never built
  from directly. The two fields share one vocabulary (`ATTRIBUTE_KEYS`): a section, a thickness, a load-transfer case, a load direction, a live load,
  an additional dead load, a support condition. Oracle proposing a value and an engineer confirming it are the same vocabulary, different fields.
- **`ga_group`** (candidates and relationships): which preliminary framing option ("A" or "B") a proposal belongs to. `None` for everything else,
  including slab panels, which are shared across options (see below).
- **`LOAD_TRANSFER_CASES`**, **`SUPPORT_CONDITIONS`**: the vocabulary a slab panel or a support proposal is read against.
- **Schema 0.7.0**: adds these two optional fields to structural candidates and relationships. A 0.6.0 project loads with both simply absent
  (`{}`/`None`); nothing is invented. No top-level key changed, so the migration (`_0_6_0_to_0_7_0`) is a version stamp only.

## The GA engine (`oracle/structural_intent/ga.py`)

Reads one source's approved architecture and proposes, for every approved plan level:

1. **Column sites.** Every column symbol the base engine already proposed (never re-proposed — GA only *completes* a framing), every point where
   two walls Oracle reads as likely structural cross, and every crossing of the labelled structural grid within the building's footprint. A point
   inside a void, shaft, stair or lift opening is never proposed.
2. **Two options**, built from the SAME site set: **Option A** keeps every site (more columns, shorter spans); **Option B** keeps the building's
   perimeter and every pre-existing or wall-intersection site, but thins plain grid crossings so no two interior points are closer than 6 m (fewer
   columns, longer spans). When thinning changes nothing (a small or sparse grid), Option B is not offered separately, and the reason is in
   `GAResult.notes` — two options are never fabricated to make a pair.
3. **Beams**, connecting sites that share a grid line, per option. **Support conditions** follow from position along that line: the end of a run is
   proposed PINNED, an intermediate column FIXED — always informational (`required=False`), always reviewable, never asserted as more than a
   preliminary reading.
4. **Continuity and transfer** between consecutive levels, within one option: a column within 250 mm of one below is proposed CONTINUITY; one with
   nothing below is a REQUIRED possible-transfer question (the same ERROR issue and free-text path as the base engine's, not a separate mechanism).
5. **Slab panels**, once per level (not once per option — the panel grid comes from the structural axes, not from which column layout is eventually
   chosen): one panel per grid cell, its four edges read mechanically as continuous (another panel, or a genuine overhang, continues past it) or
   discontinuous (nothing does), into the nine two-way cases, a one-way direction (aspect ratio 2:1 or more, spanning the short way), or a cantilever
   strip where the wall genuinely extends past the outermost grid line. **No live load or additional dead load is ever proposed** — the drawing
   cannot say what a room is used for, so `proposed_attributes` never carries one; the engineer states it when deciding the panel.

Every GA candidate's confidence (0.35) is deliberately lower than an observed reading's (0.4–0.9): it is a synthesised suggestion, not read from a
drawn symbol, and its reason always says so.

### The nine two-way cases

`interior_panel`, `one_short_edge_discontinuous`, `one_long_edge_discontinuous`, `two_adjacent_edges_discontinuous`, `two_short_edges_discontinuous`,
`two_long_edges_discontinuous`, `one_long_edge_continuous`, `one_short_edge_continuous`, `four_edges_discontinuous`. A panel's "short edges" are
defined here, once, as the pair whose own length is the shorter of the panel's two edge-lengths — stated explicitly because this is not itself in
the approved architecture and different references state it differently. The plain geometry (which of the four compass edges is continuous) is
always in the proposal's reason too, so the case name is never the only way to check it.

### Default dimensions

Columns 225×225 mm, non-roof beams 225×450 mm, roof beams 225×300 mm, slabs 150 mm — `DEFAULT_COLUMN_SECTION` etc. in `ga.py`, one place, reviewable.
They are proposed values (`proposed_attributes["section"]` / `["thickness_mm"]`), never `attributes`, never SOURCE. **Accept** takes a proposal as it
is and leaves `attributes` empty — a GA candidate accepted this way can never be built (the builder explains why). **Modify**, with the proposed
default (confirming it) or a different value (departing from it), is what an engineer actually uses to bring a GA member into the model; the UI
should pre-fill Modify's dialog from `proposed_attributes` accordingly (not built in this phase — see Remaining decisions below).

## Engineer authority, unchanged

A GA candidate is a `StructuralCandidate` like any other: `add_structural_proposals()` only accepts PROPOSED, Oracle-origin records; `decide_candidate`
/`decide_relationship` are the only way out of PROPOSED, and each needs a recorded ENGINEER decision about that very proposal; `check_all()` verifies
every GA record on load exactly as it does every other one (an Oracle-origin candidate cannot carry `attributes`; an unknown `proposed_attributes`
key is refused; an accepted candidate without a decision cannot be loaded). Nothing in `ga.py` writes to the project directly except through this
gate. **Regeneration is refused, not silently applied**: `generate_preliminary_ga()` raises if the source already has any `ga_group`-tagged proposal
on record, so an engineer's decisions are never at risk of being overwritten; reject the existing proposals first (or wait for the interactive
editing phase, which will surface a genuine conflict instead of a blanket refusal).

## The proposal-provider boundary

`oracle/structural_intent/proposal_provider.py` mirrors `oracle.interpretation.recognizers` exactly, one level up: `StructuralProposalProvider` is a
structural-typing protocol (`propose(approved, source_id, level_key=None) -> GAResult`); `DeterministicGAProvider` wraps `generate_ga_options`;
`NullAIProposalProvider` is the default when no `ai=` argument is given and always proposes nothing. No AI provider is called, imported or assumed to
exist anywhere in `oracle.core`, `oracle.structural_intent` or the default application flow; a real provider is a future adapter, and whatever it
proposes still goes through the exact same `add_structural_proposals()`/`decide_candidate()` gate — it cannot bypass validation, evidence, engineer
decision or readiness, and its output is exactly as reviewable, and exactly as inert until accepted, as the deterministic engine's.

## Readiness

GA candidates and relationships are ordinary entries in `project.readiness().by_kind(BlockerKind.STRUCTURAL_DECISION)` — no new readiness code was
needed. A GA proposal being *generated* changes nothing about whether the project is ready; only an engineer's decision does.

## Known limitations

- **Column counts scale with the structural grid.** A building with many grid lines (the real dormitory drawing has 87) produces a proportionally
  large candidate set (171 in Option A, 122 in Option B, on that drawing) — Oracle proposes every crossing within the footprint, and does not yet
  group or bulk-decide them for the engineer. Reviewing one option's rows in bulk (as the existing "Accept Oracle's reading for all" pattern already
  does for walls) is the natural next step, deferred to the interactive-canvas phase.
- **Two options are geometry-driven, not doctrine-driven**: "fewer columns, longer spans" is a real difference in which points survive thinning, not
  a simulated design philosophy. On a small or grid-sparse level they can legitimately collapse to one option; Oracle says so rather than fabricate
  a second.
- **Panel edges rest on the grid alone.** A panel whose grid-adjacent neighbour was never framed by beams (e.g. Option B skipped an interior column)
  is still read as bounded by that grid line; the panel classification does not vary between GA options.
- **No interactive editing yet** (move/resize/add/delete, visual load-transfer arrows, undo/redo): out of scope for this phase by design (see the
  non-goals in the implementation brief). The domain already supports it without a model change: every future edit is an ordinary engineer decision
  on a candidate or relationship that already exists.
- **No AI provider is implemented**, only the abstraction and its inert default.
- **No conversational review UI**: also deferred by design; GA is reachable today only through `session.generate_preliminary_ga()`, not yet wired
  into the Tk review screen (unlike Phase 4's candidate review, which is).

## Remaining decisions for an engineer / the next phase

- Whether 6 m is the right minimum span for Option B's thinning, and whether the two-way/one-way threshold (2:1) matches house practice.
- Whether GA should be reachable from the UI in this phase or wait for the interactive canvas (a design call, not a technical blocker).
- Whether "accept as-is" should be disabled entirely for GA candidates in the UI (since it can never be built), leaving only Modify and Reject as
  live actions — a presentation choice, not a domain one.
