"""Residual-channel anatomy/certificate screening that yields a degraded single order or a pause."""

from __future__ import annotations

from dental_implant_recall.core import DentalPolicySettings
from dental_implant_recall.degrade_gate.contracts import (
    ChannelHealth,
    DegradedCandidate,
    DegradedGateDecision,
)
from dental_implant_recall.fixture_lex_channel.contracts import ImplantSkuSpec
from dental_implant_recall.reg_cert_veto_gate.contracts import CertEpochSnapshot
from dental_implant_recall.taper_spec_channel.contracts import TaperQuerySpec, TaperSpecHit
from dental_implant_recall.taper_spec_channel.geometry_scorer import CONNECTION_FAMILY

CHANNEL_LABELS = {
    "fixture_lex": "品牌规格词法路",
    "taper_spec": "锥度骨密度几何路",
    "clinic_hist": "诊所历史偏好路",
}

STATUS_DEGRADED_SINGLE = "DEGRADED_SINGLE"
STATUS_PAUSED = "PAUSED"

REASON_QUALIFIED = "RESIDUAL_ANATOMY_CERT_QUALIFIED"
REASON_NO_QUALIFIED = "NO_RESIDUAL_ANATOMY_CERT_QUALIFIED"
REASON_NO_ANATOMY_BASIS = "NO_ANATOMY_BASIS"


def _cert_retrievable(
    fixture_id: str,
    catalog: dict[str, ImplantSkuSpec],
    cert_epoch: CertEpochSnapshot | None,
) -> tuple[bool, str]:
    """A residual candidate is purchasable only when its NMPA cert is retrievable and not vetoed."""
    spec = catalog.get(fixture_id)
    if spec is None:
        return False, "UNKNOWN_CERT"
    cert_no = spec.cert_no
    if not cert_no:
        return False, "UNKNOWN_CERT"
    if cert_epoch is None:
        return True, cert_no
    if fixture_id in cert_epoch.vetoed_fixtures:
        return False, cert_no
    decision = cert_epoch.decisions.get(fixture_id)
    if decision is None:
        return False, cert_no
    return (not decision.vetoed), cert_no


def _connection_family_matched(spec: ImplantSkuSpec, preferred_connection: str) -> bool:
    pref = preferred_connection.strip().upper()
    if spec.connection_type == pref:
        return True
    fam_spec = CONNECTION_FAMILY.get(spec.connection_type)
    fam_pref = CONNECTION_FAMILY.get(pref)
    return fam_spec is not None and fam_spec == fam_pref


def _missing_basis(health: ChannelHealth) -> str:
    label = CHANNEL_LABELS.get(health.channel, health.channel)
    code = health.failure_code or "CHANNEL_UNAVAILABLE"
    return (
        f"{health.channel}:{code} — {label}缺路（预算 {health.budget_ms:.0f}ms / 实际 {health.elapsed_ms:.1f}ms），"
        f"无法复核该路独有偏好，剩余候选须经解剖匹配与可采证照裁定，结果不得视为完整清单"
    )


def evaluate_degraded_gate(
    channel_health: tuple[ChannelHealth, ...],
    taper_hits: list[TaperSpecHit],
    query_spec: TaperQuerySpec,
    catalog: dict[str, ImplantSkuSpec],
    cert_epoch: CertEpochSnapshot | None,
    policy: DentalPolicySettings,
) -> DegradedGateDecision | None:
    """Screen residual candidates; return None when no channel is missing (full-list path)."""
    missing = tuple(h for h in channel_health if not h.available)
    if not missing:
        return None

    available = tuple(h.channel for h in channel_health if h.available)
    missing_names = tuple(h.channel for h in missing)
    missing_basis = tuple(_missing_basis(h) for h in missing)

    candidates: list[DegradedCandidate] = []
    qualifying: list[DegradedCandidate] = []
    taper_available = any(h.channel == "taper_spec" and h.available for h in channel_health)
    for hit in taper_hits:
        spec = catalog.get(hit.fixture_id)
        if spec is None:
            continue
        cert_ok, cert_no = _cert_retrievable(hit.fixture_id, catalog, cert_epoch)
        conn_ok = _connection_family_matched(spec, query_spec.preferred_connection)
        candidate = DegradedCandidate(
            fixture_id=hit.fixture_id,
            geometry_score=float(hit.geometry_score),
            bone_compatible=bool(hit.bone_compatible),
            connection_matched=conn_ok,
            cert_retrievable=cert_ok,
            cert_no=cert_no,
        )
        candidates.append(candidate)
        if candidate.geometry_score < policy.degraded_min_geometry_score:
            continue
        if policy.degraded_require_bone_compatible and not candidate.bone_compatible:
            continue
        if policy.degraded_require_connection_family and not candidate.connection_matched:
            continue
        if not candidate.cert_retrievable:
            continue
        qualifying.append(candidate)

    if not taper_available:
        return DegradedGateDecision(
            status=STATUS_PAUSED,
            missing_channels=missing_names,
            available_channels=available,
            residual_candidate_count=len(candidates),
            qualifying_candidates=(),
            reserved_candidate=None,
            primary_basis="锥度几何路缺路：无解剖匹配依据，无法安全裁定剩余候选",
            missing_basis=missing_basis,
            reason_code=REASON_NO_ANATOMY_BASIS,
            complete_list_confidence=False,
        )

    qualifying.sort(key=lambda c: (-c.geometry_score, -int(c.bone_compatible), -int(c.connection_matched), c.fixture_id))
    if not qualifying:
        return DegradedGateDecision(
            status=STATUS_PAUSED,
            missing_channels=missing_names,
            available_channels=available,
            residual_candidate_count=len(candidates),
            qualifying_candidates=(),
            reserved_candidate=None,
            primary_basis=(
                f"剩余 {len(candidates)} 个候选无一同时满足几何分≥{policy.degraded_min_geometry_score}、"
                f"骨质/接口族兼容与可采证照，暂停出单优于断供或放出不安全替代"
            ),
            missing_basis=missing_basis,
            reason_code=REASON_NO_QUALIFIED,
            complete_list_confidence=False,
        )

    top = qualifying[0]
    basis = (
        f"剩余候选 {top.fixture_id} 解剖匹配：几何分 {top.geometry_score:.4f} ≥ {policy.degraded_min_geometry_score}，"
        f"骨质兼容={top.bone_compatible}，接口族匹配={top.connection_matched}；"
        f"可采证照 {top.cert_no} 未触发门禁，故以单件降级单保住手术排期"
    )
    return DegradedGateDecision(
        status=STATUS_DEGRADED_SINGLE,
        missing_channels=missing_names,
        available_channels=available,
        residual_candidate_count=len(candidates),
        qualifying_candidates=tuple(c.fixture_id for c in qualifying),
        reserved_candidate=top.fixture_id,
        primary_basis=basis,
        missing_basis=missing_basis,
        reason_code=REASON_QUALIFIED,
        complete_list_confidence=False,
    )
