"""Public service facade for clinic historical prosthetic affinity recall."""

from __future__ import annotations

import time
from typing import Any

from dental_implant_recall.clinic_hist_channel.contracts import ClinicHistoryHit, ClinicOrderStat
from dental_implant_recall.clinic_hist_channel.prosthetic_affinity import (
    build_clinic_matrix,
    score_clinic_affinity,
)
from dental_implant_recall.core import ChannelTimeout
from dental_implant_recall.fixture_lex_channel.contracts import ImplantSkuSpec


class ClinicHistChannelService:
    """Estimates clinic-specific implant affinity with empirical Bayes smoothing."""

    def __init__(
        self,
        implants: list[ImplantSkuSpec] | None = None,
        raw_orders: list[dict[str, Any]] | None = None,
        prior_strength: float = 10.0,
        timeout_ms: int = 250,
        latency_simulator: Any | None = None,
    ) -> None:
        self._implants: list[ImplantSkuSpec] = list(implants) if implants else []
        self._prior_strength = prior_strength
        self._timeout_ms = max(0, int(timeout_ms))
        self._latency_simulator = latency_simulator
        self._by_clinic: dict[str, dict[str, ClinicOrderStat]] = {}
        self._global_counts: dict[str, int] = {}
        self._global_rates: dict[str, float] = {}
        if raw_orders:
            self.load_orders(raw_orders)

    def register_implants(self, implants: list[ImplantSkuSpec]) -> int:
        self._implants = list(implants)
        return len(self._implants)

    def load_orders(self, raw_orders: list[dict[str, Any]]) -> int:
        stats = [ClinicOrderStat.from_raw(r) for r in raw_orders]
        self._by_clinic, self._global_counts, self._global_rates = build_clinic_matrix(stats)
        return len(stats)

    def set_latency_simulator(self, simulator: Any | None) -> None:
        """Test/fault-injection hook; a simulator may raise ChannelTimeout."""
        self._latency_simulator = simulator

    def recall(self, clinic_id: str, top_k: int = 10) -> list[ClinicHistoryHit]:
        started = time.monotonic()
        if self._latency_simulator is not None:
            # The probe runs inside the same deadline accounting as the real query.
            self._latency_simulator(self._timeout_ms)
        hits = score_clinic_affinity(
            clinic_id=clinic_id,
            implants=self._implants,
            by_clinic=self._by_clinic,
            global_counts=self._global_counts,
            global_rates=self._global_rates,
            prior_strength=self._prior_strength,
            top_k=top_k,
        )
        elapsed_ms = (time.monotonic() - started) * 1000.0
        if self._timeout_ms > 0 and elapsed_ms > self._timeout_ms:
            raise ChannelTimeout(
                "clinic_hist",
                f"clinic history channel exceeded budget {self._timeout_ms}ms (elapsed {elapsed_ms:.1f}ms)",
                elapsed_ms=round(elapsed_ms, 3),
                budget_ms=float(self._timeout_ms),
            )
        return hits

    def timeout_ms(self) -> int:
        return self._timeout_ms

    def known_clinics(self) -> list[str]:
        return sorted(self._by_clinic)
