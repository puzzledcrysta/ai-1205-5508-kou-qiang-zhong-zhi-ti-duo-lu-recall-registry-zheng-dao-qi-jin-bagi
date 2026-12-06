"""Compliance invariant verification and exclusion record builder for dental procurement."""

from __future__ import annotations

from dental_implant_recall.core import sha256_canonical
from dental_implant_recall.dental_ips_debiaser.contracts import DebiasedImplantPool
from dental_implant_recall.fixture_lex_channel.contracts import ImplantSkuSpec
from dental_implant_recall.implant_fulfill_log.contracts import (
    FulfillExclusionEntry,
    ImplantFulfillAudit,
)
from dental_implant_recall.implant_rrf_merger.contracts import MergedImplantPool
from dental_implant_recall.reg_cert_veto_gate.contracts import CertEpochSnapshot


def verify_fulfillment_compliance(
    merged_pool: MergedImplantPool,
    debiased_pool: DebiasedImplantPool,
    catalog: dict[str, ImplantSkuSpec],
    cert_epoch: CertEpochSnapshot | None,
    logged_ts: int,
    audit_json_path: str | None = None,
) -> ImplantFulfillAudit:
    pre_ids = {item.fixture_id for item in merged_pool.items}
    compliant_ids = [c.fixture_id for c in debiased_pool.compliant_choices]
    vetoed_ids = list(debiased_pool.vetoed_fixtures)
    decision = debiased_pool.degraded_decision or {}
    status = str(decision.get("status", "")) if decision else ""
    degraded = status in ("DEGRADED_SINGLE", "PAUSED")

    if degraded:
        # A degraded topology only screens the residual one-to-two channels, so pre-gate totals and
        # partition conservation are not provable for the full catalog; audit must say so.
        partition_conserved = False
    else:
        disjoint = len(set(compliant_ids) & set(vetoed_ids)) == 0
        complete = (set(compliant_ids) | set(vetoed_ids)) == pre_ids
        partition_conserved = disjoint and complete

    banned_set = cert_epoch.vetoed_fixtures if cert_epoch else frozenset()
    no_expired_leaked = len(set(compliant_ids) & set(banned_set)) == 0
    hash_aligned = cert_epoch is None or debiased_pool.config_hash == cert_epoch.config_hash
    cert_compliance_ok = no_expired_leaked and hash_aligned

    exclusions: list[FulfillExclusionEntry] = []
    for fid in vetoed_ids:
        spec = catalog.get(fid)
        cno = spec.cert_no if spec is not None else "UNKNOWN_CERT"
        sev = debiased_pool.veto_severities.get(fid, "NMPA_VETO")
        exclusions.append(FulfillExclusionEntry(fixture_id=fid, severity_code=sev, cert_no=cno))

    settle_key = {
        "query_id": debiased_pool.query_id,
        "clinic_id": debiased_pool.clinic_id,
        "cert_epoch": debiased_pool.cert_epoch,
        "config_hash": debiased_pool.config_hash,
        "gate_status": debiased_pool.gate_status,
        "compliant_fixtures": compliant_ids,
        "excluded_fixtures": [e.fixture_id for e in exclusions],
        "degraded": degraded,
        "missing_channels": list(decision.get("missing_channels", ())) if degraded else [],
        "reason_code": str(decision.get("reason_code", "")) if degraded else "",
    }
    # Deliberately excludes logged_ts: a retry of the same settlement must resolve to the same audit.
    ref_hash = sha256_canonical(settle_key)[:12]
    return ImplantFulfillAudit(
        audit_ref=f"DENT-AUD-{ref_hash}",
        query_id=debiased_pool.query_id,
        clinic_id=debiased_pool.clinic_id,
        cert_epoch=debiased_pool.cert_epoch,
        config_hash=debiased_pool.config_hash,
        gate_status=debiased_pool.gate_status,
        pre_gate_total=len(pre_ids),
        compliant_fixtures=tuple(compliant_ids),
        exclusions=tuple(exclusions),
        partition_conserved=partition_conserved,
        cert_compliance_ok=cert_compliance_ok,
        logged_ts=logged_ts,
        audit_json_path=audit_json_path,
        degraded=degraded,
        degraded_status=status if degraded else "",
        missing_channels=tuple(decision.get("missing_channels", ())) if degraded else (),
        missing_basis=tuple(decision.get("missing_basis", ())) if degraded else (),
        primary_basis=str(decision.get("primary_basis", "")) if degraded else "",
        reason_code=str(decision.get("reason_code", "")) if degraded else "",
        complete_list_confidence=bool(decision.get("complete_list_confidence", not degraded)),
        reserved_candidate=decision.get("reserved_candidate") if degraded else None,
    )
