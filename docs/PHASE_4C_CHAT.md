# Phase 4C: AI-Backed Framing + the Structural Chat

A response to specific feedback on Phase 4B: the mechanical grid-crossing GA engine was judged too noisy and too mechanical, and the
row-list-plus-card review screen too much to work through. This phase adds a real AI provider and makes a conversational review the
default way to work through structural intent, replacing the list+card layout for the Structural tab (Evidence & Details is unchanged
and still holds the full technical picture).

## Real AI, wired in

`oracle/adapters/claude_client.py` is a thin wrapper around the `anthropic` SDK (`claude-sonnet-5`), reading `ANTHROPIC_API_KEY` from the
environment or `.env` **read-only** — this code never writes to `.env`. It mirrors the existing legacy `claude_ga_generator.py` pattern
(JSON-only replies, a corrective follow-up when a reply doesn't parse, one clear error when no key is configured) rather than inventing a
new one. No other part of Oracle requires a key: every call site here is optional and reports `ClaudeUnavailable` plainly when there isn't one.

Two things now use it:

1. **`ClaudeGAProvider`** (`oracle/adapters/claude_structural_provider.py`) — an AI-backed implementation of
   `StructuralProposalProvider` (the abstraction Phase 4B already defined), used in place of the mechanical grid-crossing/wall-intersection
   heuristic. It sends Claude the SAME data the deterministic engine reads (walls, grid axes, footprint, exclusion zones, levels, and any
   columns already found) and asks for one well-reasoned preliminary framing, with a plain-English sentence of reasoning per column, beam and
   slab panel — not "the intersection of grid crossing coordinates". **Nothing from Claude is trusted blindly**: every evidence id it cites is
   checked against the real ids Oracle gave it (an unknown id drops that one item, never the whole response); every candidate goes through
   the exact same `StructuralCandidate` validation and the exact same `add_structural_proposals()`/`decide_candidate()` engineer-authority
   gate as any other proposal in Oracle. `session.generate_ai_structural_framing()` is the entry point; it refuses (does not silently
   overwrite) if the source already has any framing proposal on record, exactly like Phase 4B's deterministic path.
2. **"Ask Oracle"**, the chat's always-available free-text question box — a grounded, read-only question answered from the current
   project's own summary and the item currently being discussed. It never changes the project; with no API key it says so plainly instead
   of failing silently.

The deterministic engine (`oracle.structural_intent.ga`) is untouched and still available (`session.generate_preliminary_ga()`) for when no
key is configured, or when a mechanical, fully-offline reading is wanted; the chat's "propose a framing" prompt offers both.

## The structural chat

`oracle/application/chat.py` (`StructuralChat`) is a presentation layer, not a new source of truth: it asks the project, fresh, what still
needs a decision (reusing `structural_review.build_rows`/`build_card`, unchanged), and turns the next one into a single plain-language
message instead of a list to scan. Every answer — a quick reply or free text — is routed through the *same* session methods Evidence &
Details already uses (`decide_structural`, `decide_structural_relationship`, `ask_engineer_structural`), so the two views can never
disagree: whichever one an engineer used is what's on record, and reopening the chat reflects it immediately (nothing is cached).

- **Quick replies** under Oracle's latest message: Accept (asks for the condition, same dialog as before), Modify… (same dialog as
  before), Reject (same reason prompt as before), "Tell Oracle something else" (opens the same Ask-Engineer dialog as before — a
  structured statement attached to that proposal, kept verbatim), and "Show the evidence" (opens Evidence & Details on that item).
- **The free-text box at the bottom** is always "Ask Oracle" — a live, grounded, read-only question, never a decision and never an
  engineer statement on a proposal (that's what the "Tell Oracle something else" quick reply is for, kept deliberately separate so casual
  chat and a recorded engineering statement are never confused with each other).
- **Nothing is persisted about the chat itself** — the transcript lives in memory and starts fresh for a new or reopened project; the
  project's decisions are the only thing that matters and are exactly as an engineer left them.
- The row list still exists (the left-hand tree in Structural mode) for a quick overview/count; it is not wired to jump the chat to a
  specific row in this pass — see Limitations.

## Verified manually

Both paths were exercised end to end with a live API key (screenshots) rather than the automated suite, per this phase's instruction not
to run tests: a synthetic drawing through Structural mode showed the Oracle-voice question bubble, quick replies and free-text box
rendering correctly; a real "Ask Oracle" question got a genuine, grounded, accurate plain-English answer back; `ClaudeGAProvider` was
exercised directly and produced valid `StructuralCandidate`s that registered through the ordinary gate.

## Known limitations

- **No automated tests were added or run for this phase**, per the explicit instruction it was built under. It needs a proper test pass
  (chat state transitions, the evidence-allowlist rejection logic in `ClaudeGAProvider`, a mocked-client test of `claude_client.py`'s retry
  behaviour) before it should be considered hardened.
- **No toggle back to the old list+card structural view.** The code for it is untouched and still there (`ReviewScreen.show_card`,
  `fill_structural`'s tree), just not reachable while `chat_mode` is on; adding a visible switch is a small follow-up if it's wanted.
- **`ClaudeGAProvider` proposes one option, not two**, and no support/continuity/transfer relationships yet — it focuses on the columns,
  beams and slab panels that were the specific complaint. The deterministic engine still owns two-option and continuity/transfer reasoning
  if that's wanted for a given source (they can both be generated for the same source, one at a time, since the "already has a framing"
  refusal is a per-invocation check, not a lock against ever combining the two).
- **Selecting a tree row while the chat is open does not jump the chat to that row** yet; the chat always shows whatever is next by
  priority (required items first). The tree is still useful as a read-only overview/count.
- **Claude's confidence numbers are self-reported** (clipped to 0.05-0.85 server-side) — read them as Claude's own hedge, not a calibrated
  probability, exactly like the deterministic engine's pinned heuristic confidences.
