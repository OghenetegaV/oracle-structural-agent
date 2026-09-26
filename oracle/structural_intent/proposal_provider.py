"""Oracle — Structural Proposal Provider (pluggable GA sources)

Purpose:
    The seam between "how a preliminary GA is proposed" and "what a GA proposal is", exactly as oracle.interpretation.recognizers is for
    architectural observations. `oracle.structural_intent.ga` defines the shape of a GA proposal (GAResult, GAOption, StructuralCandidate); this
    module defines who gets to propose one. Today that is the DETERMINISTIC geometry engine only (generate_ga_options); the abstraction exists so a
    computational or AI-backed provider can be added later without changing the orchestrator, the domain records, or the engineer-review mechanism.

Role in Oracle:
    Phase 4B. A provider never writes to the project and never decides anything; generate_preliminary_ga() (in oracle.structural_intent.ga) is what
    registers a provider's candidates, and it does so through the SAME add_structural_proposals()/decide_candidate() gate as everything else in
    Phase 4: a candidate a provider proposes is PROPOSED and Oracle-origin, and it moves only under a recorded ENGINEER decision. Nothing here makes
    that gate aware that a proposal came from an AI provider rather than the deterministic engine.

    No AI provider is called from here, imported here, or assumed to exist. generate_preliminary_ga() uses the deterministic engine alone unless the
    caller passes a configured `ai=`; NullAIProposalProvider (the default) always proposes nothing, so Oracle's behaviour with no `ai=` argument is
    exactly the deterministic behaviour it has always had -- no API key, no network call. A real provider (an HTTP call, an API key) belongs in a
    future adapter that implements StructuralProposalProvider and is wired in by whoever configures Oracle (oracle.application, not this package).

Dependencies:
    oracle.structural_intent.ga (GAResult) only.

Consumers:
    oracle.application.session (generate_preliminary_ga's `ai=` argument), tests.

Status:
    Phase 4B.

Migration/Notes:
    Mirrors oracle.interpretation.recognizers.ObservationRecognizer/NullAIRecognizer exactly, one level up (GA proposals instead of observations).
"""

from __future__ import annotations

from typing import Optional, Protocol, runtime_checkable

from .ga import GAResult


@runtime_checkable
class StructuralProposalProvider(Protocol):
    """Anything that can propose a preliminary GA for one source. Structural typing: any object with a matching `propose` method satisfies this
    without inheriting from it."""

    def propose(self, approved, source_id: str, level_key: Optional[str] = None) -> GAResult:
        ...


class DeterministicGAProvider:
    """The geometry-driven engine (oracle.structural_intent.ga.generate_ga_options): always available, needs no API key and no network access."""

    def propose(self, approved, source_id: str, level_key: Optional[str] = None) -> GAResult:
        from .ga import generate_ga_options
        return generate_ga_options(approved, source_id)


class NullAIProposalProvider:
    """The default when no AI provider is configured: proposes nothing. This is what keeps generate_preliminary_ga()'s default behaviour
    deterministic and independent of any API key or network access."""

    def propose(self, approved, source_id: str, level_key: Optional[str] = None) -> GAResult:
        return GAResult(notes=["No AI provider is configured: this option set is empty. The deterministic engine's proposals stand on their own."])
