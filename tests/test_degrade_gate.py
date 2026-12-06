"""Unit tests for missing-channel degradation gate and channel-shed pipeline behavior."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from dental_implant_recall import DentalImplantProcurementEngine
from dental_implant_recall.cli import run_channel_shed_suite
from dental_implant_recall.core import ChannelTimeout, DentalPolicySettings
from dental_implant_recall.degrade_gate import ChannelHealth, evaluate_degraded_gate
from dental_implant_recall.fixture_lex_channel.contracts import ImplantSkuSpec
from dental_implant_recall.reg_cert_veto_gate.contracts import CertEpochSnapshot, CertVetoDecision
from dental_implant_recall.taper_spec_channel.contracts import TaperQuerySpec, TaperSpecHit


def _policy() -> DentalPolicySettings:
    return DentalPolicySettings(
        catalog_policy_id="degrade-test",
        rrf_smooth_k=25,
        channel_blend={"fixture_lex": 0.35, "taper_spec": 0.35, "clinic_hist": 0.30},
        ips_propensity_floor=0.12,
        ips_gamma=0.85,
        variance_eps=1e-8,
        softmax_temperature=0.95,
        veto_severity_order=("RECALLED_BATCH", "CERT_EXPIRED", "SCOPE_MISMATCH", "COLD_STORAGE_HOLD"),
        clinic_hist_timeout_ms=250,
        degraded_min_geometry_score=0.55,
        degraded_require_bone_compatible=True,
        degraded_require_connection_family=True,
    )


def _catalog() -> dict[str, ImplantSkuSpec]:
    return {
        "IMP-FIT": ImplantSkuSpec("IMP-FIT", "B", "M", "SLA", "CONICAL_HEX", 4.1, 10.0, ("D2", "D3"), (), 0.9, 1, 0.8, "CERT-FIT"),
        "IMP-ODD": ImplantSkuSpec("IMP-ODD", "B", "M", "SLA", "EXTERNAL_HEX", 3.3, 12.0, ("D1",), (), 0.9, 2, 0.8, "CERT-ODD"),
        "IMP-EXPIRED": ImplantSkuSpec("IMP-EXPIRED", "B", "M", "SLA", "CONICAL_HEX", 4.1, 10.0, ("D2",), (), 0.9, 3, 0.8, "CERT-EXP"),
    }


def _health_clinic_down() -> tuple[ChannelHealth, ...]:
    return (
        ChannelHealth("fixture_lex", True),
        ChannelHealth("taper_spec", True),
        ChannelHealth("clinic_hist", False, 300.0, 250.0, "CHANNEL_TIMEOUT"),
    )


class TestDegradeGate(unittest.TestCase):
    def test_no_missing_channel_returns_none(self) -> None:
        health = (ChannelHealth("fixture_lex", True), ChannelHealth("taper_spec", True), ChannelHealth("clinic_hist", True))
        self.assertIsNone(
            evaluate_degraded_gate(
                health,
                [TaperSpecHit("IMP-FIT", 1.0, 0.0, 0.0, True, True, 1)],
                TaperQuerySpec(4.1, 10.0, "D3", "CONICAL_HEX"),
                _catalog(),
                None,
                _policy(),
            )
        )

    def test_qualified_residual_candidate_yields_degraded_single(self) -> None:
        decision = evaluate_degraded_gate(
            _health_clinic_down(),
            [
                TaperSpecHit("IMP-FIT", 1.0, 0.0, 0.0, True, True, 1),
                TaperSpecHit("IMP-ODD", 0.9, 0.8, 2.0, True, False, 2),
            ],
            TaperQuerySpec(4.1, 10.0, "D3", "CONICAL_HEX"),
            _catalog(),
            None,
            _policy(),
        )
        self.assertIsNotNone(decision)
        self.assertEqual(decision.status, "DEGRADED_SINGLE")
        self.assertEqual(decision.reserved_candidate, "IMP-FIT")
        self.assertFalse(decision.complete_list_confidence)
        self.assertEqual(decision.missing_channels, ("clinic_hist",))
        self.assertIn("clinic_hist", decision.missing_basis[0])
        self.assertEqual(decision.reason_code, "RESIDUAL_ANATOMY_CERT_QUALIFIED")

    def test_no_qualifying_candidate_pauses_without_anatomy_gap(self) -> None:
        decision = evaluate_degraded_gate(
            _health_clinic_down(),
            [TaperSpecHit("IMP-ODD", 0.9, 0.8, 2.0, True, False, 1)],
            TaperQuerySpec(4.1, 10.0, "D3", "CONICAL_HEX"),
            _catalog(),
            None,
            _policy(),
        )
        self.assertEqual(decision.status, "PAUSED")
        self.assertEqual(decision.reserved_candidate, None)
        self.assertEqual(decision.reason_code, "NO_RESIDUAL_ANATOMY_CERT_QUALIFIED")

    def test_vetoed_residual_candidate_cannot_be_reserved(self) -> None:
        epoch = CertEpochSnapshot(
            1,
            "ed",
            "h",
            1,
            frozenset({"IMP-FIT"}),
            {"IMP-FIT": CertVetoDecision("IMP-FIT", "CERT-FIT", True, "CERT_EXPIRED", ("CERT_EXPIRED",), 100)},
            200,
        )
        decision = evaluate_degraded_gate(
            _health_clinic_down(),
            [TaperSpecHit("IMP-FIT", 1.0, 0.0, 0.0, True, True, 1)],
            TaperQuerySpec(4.1, 10.0, "D3", "CONICAL_HEX"),
            _catalog(),
            epoch,
            _policy(),
        )
        self.assertEqual(decision.status, "PAUSED")
        self.assertEqual(decision.reserved_candidate, None)

    def test_anatomy_channel_missing_forces_pause(self) -> None:
        health = (
            ChannelHealth("fixture_lex", True),
            ChannelHealth("taper_spec", False, 0.0, 0.0, "CHANNEL_FORCED_DOWN"),
            ChannelHealth("clinic_hist", True),
        )
        decision = evaluate_degraded_gate(
            health,
            [TaperSpecHit("IMP-FIT", 1.0, 0.0, 0.0, True, True, 1)],
            TaperQuerySpec(4.1, 10.0, "D3", "CONICAL_HEX"),
            _catalog(),
            None,
            _policy(),
        )
        self.assertEqual(decision.status, "PAUSED")
        self.assertEqual(decision.reason_code, "NO_ANATOMY_BASIS")
        self.assertIn("taper_spec", decision.missing_basis[0])


class TestChannelShedPipeline(unittest.TestCase):
    def _engine(self, tmp: str) -> DentalImplantProcurementEngine:
        eng = DentalImplantProcurementEngine(Path(tmp) / "shed.db", Path(tmp) / "audits")
        skus = eng.load_sample_doc("implant_skus.json")
        certs = eng.load_sample_doc("nmpa_certificates.json")["initial_cert_ledger"]
        eng.load_implant_master(skus["implants"], skus["alias_equivalences"], skus["clinic_orders"])
        eng.publish_nmpa_certs("shed-ed1", certs["certificates"], eval_ts=int(certs["eval_ts"]))
        return eng

    def test_natural_timeout_sheds_channel_and_audits_basis(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            queries = eng.load_sample_doc("clinic_queries.json")["queries"]

            def slow(budget: int) -> None:
                raise ChannelTimeout("clinic_hist", "simulated", elapsed_ms=budget + 50.0, budget_ms=float(budget))

            eng.hist_channel.set_latency_simulator(slow)
            merged, deb, aud = eng.recall_for_clinic(queries[0], logged_ts=10, use_cache=False)
            self.assertEqual(deb.gate_status, "DEGRADED_SINGLE")
            self.assertEqual([c.fixture_id for c in deb.compliant_choices], ["IMP-DEN-SL-4110"])
            self.assertTrue(aud.degraded)
            self.assertEqual(aud.missing_channels, ("clinic_hist",))
            self.assertFalse(aud.complete_list_confidence)
            self.assertFalse(aud.partition_conserved)
            self.assertIn("诊所历史偏好路", aud.missing_basis[0])
            self.assertFalse(merged.from_cache)

    def test_degraded_cache_key_isolated_from_full_topology(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            queries = eng.load_sample_doc("clinic_queries.json")["queries"]
            eng.shed_channels.add("clinic_hist")
            _, deg, _ = eng.recall_for_clinic(queries[0], logged_ts=10, use_cache=True)
            eng.shed_channels.clear()
            merged_full, full, _ = eng.recall_for_clinic(queries[0], logged_ts=11, use_cache=True)
            self.assertFalse(merged_full.from_cache)
            self.assertFalse(full.is_degraded)
            self.assertEqual(full.gate_status, "COMPLIANT_AVAILABLE")
            self.assertEqual(deg.gate_status, "DEGRADED_SINGLE")

    def test_paused_topology_emits_no_choices_and_resume_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            queries = eng.load_sample_doc("clinic_queries.json")["queries"]
            eng.shed_channels.update({"clinic_hist", "taper_spec"})
            _, paused, aud_p = eng.recall_for_clinic(queries[0], logged_ts=20, use_cache=False)
            self.assertEqual(paused.gate_status, "PAUSED")
            self.assertEqual(paused.compliant_choices, ())
            self.assertTrue(aud_p.degraded)
            self.assertEqual(aud_p.reason_code, "NO_ANATOMY_BASIS")

            eng.shed_channels.clear()
            _, resumed, aud_r1 = eng.recall_for_clinic(queries[0], logged_ts=30, use_cache=False)
            _, _, aud_r2 = eng.recall_for_clinic(queries[0], logged_ts=31, use_cache=False)
            self.assertEqual(resumed.gate_status, "COMPLIANT_AVAILABLE")
            self.assertFalse(aud_r1.degraded)
            self.assertEqual(aud_r1.audit_ref, aud_r2.audit_ref)
            self.assertEqual(len(eng.fulfill_logger.list_audits()), 2)

    def test_retry_of_same_shed_settlement_does_not_duplicate_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eng = self._engine(tmp)
            queries = eng.load_sample_doc("clinic_queries.json")["queries"]
            eng.shed_channels.add("clinic_hist")
            _, _, a1 = eng.recall_for_clinic(queries[0], logged_ts=10, use_cache=False)
            _, _, a2 = eng.recall_for_clinic(queries[0], logged_ts=99, use_cache=False)
            self.assertEqual(a1.audit_ref, a2.audit_ref)
            self.assertEqual(len(eng.fulfill_logger.list_audits()), 1)
            self.assertEqual(eng.fulfill_logger.list_audits()[0]["gate_status"], "DEGRADED_SINGLE")

    def test_cli_channel_shed_suite_contract(self) -> None:
        out = run_channel_shed_suite()
        self.assertEqual(out["task"], "channel-shed")
        self.assertEqual(out["degraded_q1"]["gate_status"], "DEGRADED_SINGLE")
        self.assertEqual(out["degraded_q1"]["compliant"], ["IMP-DEN-SL-4110"])
        self.assertEqual(out["paused"]["gate_status"], "PAUSED")
        self.assertEqual(out["paused"]["compliant"], [])
        self.assertEqual(out["paused"]["reason_code"], "NO_ANATOMY_BASIS")
        self.assertTrue(out["retry_audit_idempotent"])


if __name__ == "__main__":
    unittest.main()
