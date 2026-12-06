"""M8: Missing-channel degradation gate for residual-channel compliant decisions."""

from .contracts import ChannelHealth, DegradedCandidate, DegradedGateDecision
from .evaluator import evaluate_degraded_gate

__all__ = [
    "ChannelHealth",
    "DegradedCandidate",
    "DegradedGateDecision",
    "evaluate_degraded_gate",
]
