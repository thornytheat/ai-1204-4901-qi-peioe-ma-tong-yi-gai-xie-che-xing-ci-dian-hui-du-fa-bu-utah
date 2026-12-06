"""Typed contracts for persistent rewrite receipts, canary reconciliation, and audit exports."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RewriteJournalReceipt:
    """Persisted audit receipt tracing one query rewrite back to its exact lexicon epoch."""

    receipt_id: str
    query_id: str
    raw_query: str
    normalized_query: str
    brand_scope: str
    channel: str
    epoch_id: str
    epoch_fingerprint: str
    policy_digest: str
    decision_status: str
    canonical_oe_list: tuple[str, ...]
    cache_hit: bool
    degraded_empty_hit: bool
    metrics: dict[str, Any]
    created_at: str
    work_order_id: str | None = None
    idempotency_key: str | None = None
    stopped_oe_list: tuple[str, ...] = ()
    stopped_basis_list: tuple[dict[str, Any], ...] = ()
    suggestion_oe_list: tuple[str, ...] = ()
    suggestion_declined_list: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "query_id": self.query_id,
            "raw_query": self.raw_query,
            "normalized_query": self.normalized_query,
            "brand_scope": self.brand_scope,
            "channel": self.channel,
            "epoch_id": self.epoch_id,
            "epoch_fingerprint": self.epoch_fingerprint,
            "policy_digest": self.policy_digest,
            "decision_status": self.decision_status,
            "canonical_oe_list": list(self.canonical_oe_list),
            "cache_hit": self.cache_hit,
            "degraded_empty_hit": self.degraded_empty_hit,
            "metrics": dict(self.metrics),
            "created_at": self.created_at,
            "work_order_id": self.work_order_id,
            "idempotency_key": self.idempotency_key,
            "stopped_oe_list": list(self.stopped_oe_list),
            "stopped_basis_list": [dict(item) for item in self.stopped_basis_list],
            "suggestion_oe_list": list(self.suggestion_oe_list),
            "suggestion_declined_list": [dict(item) for item in self.suggestion_declined_list],
        }


@dataclass(frozen=True)
class EpochReconciliationDiff:
    """Per-query diff comparing baseline and canary epoch rewrite outputs."""

    query_id: str
    baseline_status: str
    canary_status: str
    baseline_oe_list: tuple[str, ...]
    canary_oe_list: tuple[str, ...]
    oe_changed: bool
    recall_delta: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "baseline_status": self.baseline_status,
            "canary_status": self.canary_status,
            "baseline_oe_list": list(self.baseline_oe_list),
            "canary_oe_list": list(self.canary_oe_list),
            "oe_changed": self.oe_changed,
            "recall_delta": self.recall_delta,
        }


@dataclass(frozen=True)
class EpochReconciliationReport:
    """Aggregate reconciliation summary between baseline and canary lexicon epochs."""

    baseline_epoch_id: str
    canary_epoch_id: str
    shared_query_count: int
    changed_oe_count: int
    avg_baseline_recall: float
    avg_canary_recall: float
    avg_recall_delta: float
    diffs: tuple[EpochReconciliationDiff, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "baseline_epoch_id": self.baseline_epoch_id,
            "canary_epoch_id": self.canary_epoch_id,
            "shared_query_count": self.shared_query_count,
            "changed_oe_count": self.changed_oe_count,
            "avg_baseline_recall": self.avg_baseline_recall,
            "avg_canary_recall": self.avg_canary_recall,
            "avg_recall_delta": self.avg_recall_delta,
            "diffs": [item.to_dict() for item in self.diffs],
        }


@dataclass(frozen=True)
class JournalExportResult:
    """Metadata emitted after an atomic JSON audit bundle export."""

    export_path: str
    receipt_count: int
    bundle_digest: str
    epoch_filter: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "export_path": self.export_path,
            "receipt_count": self.receipt_count,
            "bundle_digest": self.bundle_digest,
            "epoch_filter": self.epoch_filter,
        }


@dataclass(frozen=True)
class StoppedPartBasis:
    """Why one specific OE part number is withdrawn by an official announcement."""

    oe_code: str
    notice_id: str
    source: str = ""
    announced_at: str = ""
    effective_from: str = ""
    reason: str = ""
    in_snapshot: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "oe_code": self.oe_code,
            "notice_id": self.notice_id,
            "source": self.source,
            "announced_at": self.announced_at,
            "effective_from": self.effective_from,
            "reason": self.reason,
            "in_snapshot": self.in_snapshot,
        }


@dataclass(frozen=True)
class SuggestionCandidate:
    """Compliant replacement part with the independent fitment evidence backing it."""

    oe_code: str
    basis_kind: str
    rule_id: str | None
    specificity: int
    priority: int
    calibrated_confidence: float
    fitment_scope: dict[str, Any] = field(default_factory=dict)
    via_alias_of: str | None = None
    hop_distance: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "oe_code": self.oe_code,
            "basis_kind": self.basis_kind,
            "rule_id": self.rule_id,
            "specificity": self.specificity,
            "priority": self.priority,
            "calibrated_confidence": self.calibrated_confidence,
            "fitment_scope": dict(self.fitment_scope),
            "via_alias_of": self.via_alias_of,
            "hop_distance": self.hop_distance,
        }


@dataclass(frozen=True)
class DeclinedSuggestion:
    """OE code rejected from the suggestion list, with the reason it was excluded."""

    oe_code: str
    reason_code: str
    detail: str
    via_alias_of: str | None = None
    hops_away: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "oe_code": self.oe_code,
            "reason_code": self.reason_code,
            "detail": self.detail,
            "via_alias_of": self.via_alias_of,
            "hops_away": self.hops_away,
        }


@dataclass(frozen=True)
class ComplianceSuggestion:
    """Per-query replacement recommendation for officially discontinued OE parts."""

    suggestion_id: str
    query_id: str
    normalized_query: str
    brand_scope: str
    channel: str
    epoch_id: str
    epoch_fingerprint: str
    policy_digest: str
    work_order_id: str | None
    idempotency_key: str
    status: str
    stopped_parts: tuple[StoppedPartBasis, ...]
    suggestions: tuple[SuggestionCandidate, ...]
    declined: tuple[DeclinedSuggestion, ...]
    decision_status: str
    created_at: str
    qualification_status: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "suggestion_id": self.suggestion_id,
            "query_id": self.query_id,
            "normalized_query": self.normalized_query,
            "brand_scope": self.brand_scope,
            "channel": self.channel,
            "epoch_id": self.epoch_id,
            "epoch_fingerprint": self.epoch_fingerprint,
            "policy_digest": self.policy_digest,
            "work_order_id": self.work_order_id,
            "idempotency_key": self.idempotency_key,
            "status": self.status,
            "stopped_parts": [item.to_dict() for item in self.stopped_parts],
            "suggestions": [item.to_dict() for item in self.suggestions],
            "declined": [item.to_dict() for item in self.declined],
            "decision_status": self.decision_status,
            "created_at": self.created_at,
        }
