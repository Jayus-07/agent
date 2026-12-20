"""Typed identity of what the current V2 Runner actually evaluates."""

from typing import Literal, TypedDict

from backend.evaluation_v2.capabilities import (
    CONTRACT_ONLY_RUNNER_MODULES,
    SUPPORTED_RUNNER_MODULES,
)


class EvaluationTarget(TypedDict):
    id: str
    type: Literal["capability", "workflow", "provider"]
    version: str
    assessment_kind: Literal["contract_check", "simulation", "runtime"]


def evaluation_target_for_module(module: str) -> EvaluationTarget | None:
    """Bind to an implemented runner, not a guessed product Agent/version."""
    if module not in SUPPORTED_RUNNER_MODULES:
        return None
    target_type: Literal["capability", "workflow", "provider"] = "capability"
    if module == "e2e":
        target_type = "workflow"
    elif module == "travel-provider":
        target_type = "provider"
    kind: Literal["contract_check", "simulation", "runtime"] = "runtime"
    if module in CONTRACT_ONLY_RUNNER_MODULES:
        kind = "contract_check"
    elif module in {"travel", "travel-provider"}:
        kind = "simulation"
    return {
        "id": module,
        "type": target_type,
        "version": f"legacy-{module}-v1",
        "assessment_kind": kind,
    }
