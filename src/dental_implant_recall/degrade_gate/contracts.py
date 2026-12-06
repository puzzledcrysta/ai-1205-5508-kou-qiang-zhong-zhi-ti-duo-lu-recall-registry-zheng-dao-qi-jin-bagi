"""Contracts for missing-channel degradation decisions and residual candidate screening."""

from __future__ import annotations

import dataclasses
from typing import Any


@dataclasses.dataclass(frozen=True)
class ChannelHealth:
    """Per-channel recall outcome for one query; `available=False` marks a shed channel."""

    channel: str
    available: bool
    elapsed_ms: float = 0.0
    budget_ms: float = 0.0
    failure_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "channel": self.channel,
            "available": self.available,
            "elapsed_ms": self.elapsed_ms,
            "budget_ms": self.budget_ms,
            "failure_code": self.failure_code,
        }


@dataclasses.dataclass(frozen=True)
class DegradedCandidate:
    """A residual-channel candidate screened for anatomical fit and retrievable cert."""

    fixture_id: str
    geometry_score: float
    bone_compatible: bool
    connection_matched: bool
    cert_retrievable: bool
    cert_no: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "fixture_id": self.fixture_id,
            "geometry_score": self.geometry_score,
            "bone_compatible": self.bone_compatible,
            "connection_matched": self.connection_matched,
            "cert_retrievable": self.cert_retrievable,
            "cert_no": self.cert_no,
        }


@dataclasses.dataclass(frozen=True)
class DegradedGateDecision:
    """Degraded gate verdict: either a provisional single-item pass or a full pause."""

    status: str
    missing_channels: tuple[str, ...]
    available_channels: tuple[str, ...]
    residual_candidate_count: int
    qualifying_candidates: tuple[str, ...]
    reserved_candidate: str | None
    primary_basis: str
    missing_basis: tuple[str, ...]
    reason_code: str
    complete_list_confidence: bool

    @property
    def is_degraded(self) -> bool:
        return self.status == "DEGRADED_SINGLE"

    @property
    def must_pause(self) -> bool:
        return self.status == "PAUSED"

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "missing_channels": list(self.missing_channels),
            "available_channels": list(self.available_channels),
            "residual_candidate_count": self.residual_candidate_count,
            "qualifying_candidates": list(self.qualifying_candidates),
            "reserved_candidate": self.reserved_candidate,
            "primary_basis": self.primary_basis,
            "missing_basis": list(self.missing_basis),
            "reason_code": self.reason_code,
            "complete_list_confidence": self.complete_list_confidence,
        }
