"""Oracle — Observation Recognizers (pluggable proposal sources)

Purpose:
    The seam between "how an observation is proposed" and "what an observation is". `oracle.interpretation.observations`
    defines the vocabulary and the shape of a proposal (ObservationSpec); this module defines who gets to propose one.
    Today that is DETERMINISTIC rules only (layer classification, blocks, labels, and the wall/grid geometry of
    structure_geometry.py). The abstraction exists so a computational or AI recognizer can be
    added later without changing the pipeline, the observation vocabulary, or the engineer-review mechanism: every
    recognizer, deterministic or not, returns PROPOSALS and nothing else.

Role in Oracle:
    Interpretation (Stage 6). A recognizer never writes to the project and never decides anything; `recognize_plan`
    only collects proposals from each configured recognizer and returns them for the pipeline to record as PROPOSED
    architectural observations, exactly as plan_observations always has. Acceptance stays where it has always been:
    the engineer, through project.review_observations / the existing decision mechanism. Nothing here makes that
    mechanism aware that a proposal came from an AI recognizer rather than a rule; provenance says which recognizer
    and how (see ObservationSpec.evidence), but authority is unchanged.

    No AI provider is called from here, imported here, or assumed to exist. `default_recognizers()` uses
    NullAIRecognizer unless the caller passes a configured one; NullAIRecognizer always proposes nothing, so Oracle's
    behaviour with no `ai=` argument is exactly the deterministic behaviour it has always had. A real provider (an
    HTTP call, an API key) belongs in a future adapter that implements AIObservationRecognizer and is wired in by
    whoever configures Oracle (oracle.application, not oracle.interpretation); this module must not gain that
    dependency itself.

Dependencies:
    oracle.interpretation.observations only. No CAD library, no AI/HTTP client, no oracle.core beyond what
    ObservationSpec already needs.

Consumers:
    oracle.interpretation.pipeline (recognize_plan, in place of calling plan_observations directly); tests.

Status:
    Interpretation (Phase 4A).

Migration/Notes:
    plan_observations remains the deterministic recognizer's implementation; nothing about its behaviour changed.
    Proposals from different recognizers are simply concatenated: no attempt is made here to merge or prefer one
    recognizer's reading of the same linework over another's. Where recognizers disagree, the engineer sees more than
    one PROPOSED observation and chooses, the same as any other competing reading in Oracle.
"""

from __future__ import annotations

from typing import List, Optional, Protocol, runtime_checkable

from .observations import ObservationSpec, plan_observations


@runtime_checkable
class ObservationRecognizer(Protocol):
    """Anything that can propose architectural observations from one region of a plan. Structural, not nominal: any
    object with a matching `propose` method satisfies this without inheriting from it."""

    def propose(self, region, layer_class: dict, layer_conf: dict, unit_factor: float, *, plan: bool = False) -> List[ObservationSpec]:
        ...


class DeterministicRecognizer:
    """The existing rule-based recognizer: layer classification, door/window/column blocks, label matching, and (on a
    plan) measured wall segments and grid axes. Always available; needs no API key and no network access."""

    def propose(self, region, layer_class: dict, layer_conf: dict, unit_factor: float, *, plan: bool = False) -> List[ObservationSpec]:
        return plan_observations(region, layer_class, layer_conf, unit_factor, plan=plan)


@runtime_checkable
class AIObservationRecognizer(Protocol):
    """What a computational or AI-backed recognizer must implement to plug in here: the same `propose` signature and
    the same contract as any deterministic recognizer — it returns proposals, never a decision, and every proposal it
    returns is reviewed by the engineer exactly like a rule-based one. Nothing about the shape of the answer says
    where it came from; a real implementation should record that in ObservationSpec.evidence (e.g. a "model" method)
    so the reason an engineer sees is honest about it."""

    def propose(self, region, layer_class: dict, layer_conf: dict, unit_factor: float, *, plan: bool = False) -> List[ObservationSpec]:
        ...


class NullAIRecognizer:
    """The default when no AI recognizer is configured: proposes nothing. This is what keeps Oracle's default
    behaviour rule-based and independent of any API key or network access."""

    def propose(self, region, layer_class: dict, layer_conf: dict, unit_factor: float, *, plan: bool = False) -> List[ObservationSpec]:
        return []


def default_recognizers(ai: Optional[AIObservationRecognizer] = None) -> List[ObservationRecognizer]:
    """The recognizers a plan is read with, in order. `ai` is None unless the caller (never this module) configured
    one; passing none at all runs Oracle exactly as the deterministic rules alone always have."""
    return [DeterministicRecognizer(), ai or NullAIRecognizer()]


def recognize_plan(region, layer_class: dict, layer_conf: dict, unit_factor: float, *, plan: bool = False,
                    recognizers: Optional[list] = None) -> List[ObservationSpec]:
    """Runs every recognizer over one region and concatenates their proposals. Nothing here chooses between
    recognizers, dedupes their output, or accepts anything: each proposal becomes a PROPOSED architectural
    observation exactly as before, and the engineer decides through the existing review mechanism."""
    out: List[ObservationSpec] = []
    for r in (recognizers if recognizers is not None else default_recognizers()):
        out.extend(r.propose(region, layer_class, layer_conf, unit_factor, plan=plan))
    return out
