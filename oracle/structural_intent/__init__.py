"""Oracle — Structural Intent Package (Phase 4)

Purpose:
    Structural-intent REASONING and the one transition into the BuildingModel: generate.py proposes structural candidates and relationships from the
    engineer-approved architectural projection; builder.py creates BuildingModel elements only from engineer-approved intent that carries every
    engineer-supplied value the model needs. The records themselves, the lifecycle and the engineer's authority live in oracle.core.

Role in Oracle:
    Sits between oracle.core (which owns the domain) and oracle.application. It consumes only approved projections and imports no CAD library, no
    oracle.ingestion and no oracle.interpretation, so it can run against a saved project in a fresh process.

Dependencies:
    oracle.core.

Consumers:
    oracle.application.session, tests.

Status:
    Phase 4.

Migration/Notes:
    No structural design lives here: no sizing, loads, materials, analysis or reinforcement.
"""

from .builder import BuildReport, build_structural_model
from .ga import GAOption, GAResult, generate_ga_options, generate_preliminary_ga
from .generate import Proposal, generate_structural_intent, propose, source_disagreements
from .proposal_provider import DeterministicGAProvider, NullAIProposalProvider, StructuralProposalProvider

__all__ = [
    "BuildReport", "DeterministicGAProvider", "GAOption", "GAResult", "NullAIProposalProvider", "Proposal", "StructuralProposalProvider",
    "build_structural_model", "generate_ga_options", "generate_preliminary_ga", "generate_structural_intent", "propose", "source_disagreements",
]
