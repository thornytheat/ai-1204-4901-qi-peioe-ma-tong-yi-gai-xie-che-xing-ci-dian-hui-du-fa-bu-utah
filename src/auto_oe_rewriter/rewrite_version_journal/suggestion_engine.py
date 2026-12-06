"""Compliant replacement recommendation engine for officially discontinued OE parts (TRAP-57)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from auto_oe_rewriter.core import compute_canonical_digest
from auto_oe_rewriter.dict_epoch_gate.contracts import ActiveLexiconSnapshot
from auto_oe_rewriter.fitment_qualifier.contracts import (
    FitmentAction,
    FitmentDecision,
    FitmentRuleSpec,
)
from auto_oe_rewriter.fitment_qualifier.qualifier_engine import rule_matches_query
from auto_oe_rewriter.oe_alias_graph.contracts import AliasResolutionResult
from auto_oe_rewriter.oe_alias_graph.service import OeAliasGraphService
from auto_oe_rewriter.rewrite_version_journal.contracts import (
    ComplianceSuggestion,
    DeclinedSuggestion,
    StoppedPartBasis,
    SuggestionCandidate,
)
from auto_oe_rewriter.vin_query_lexer.contracts import ParsedVehicleQuery


REASON_DISCONTINUED = "ANNOUNCED_DISCONTINUED"
REASON_EXISTING_DENY = "EXISTING_DENY_RULE"
REASON_FITMENT_ONLY_VIA_STOPPED = "FITMENT_ONLY_VIA_STOPPED_PART"
REASON_NOT_IN_SNAPSHOT = "NOT_IN_ACTIVE_LEXICON"

STATUS_NO_STOPPED = "NO_STOPPED_PART"
STATUS_SUGGESTED = "SUGGESTED"
STATUS_NO_COMPLIANT_REPLACEMENT = "NO_COMPLIANT_REPLACEMENT"


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _normalize_code(raw: Any) -> str:
    return str(raw or "").strip().upper().replace("-", "").replace(" ", "")


def _rule_scope(rule: FitmentRuleSpec) -> dict[str, Any]:
    return {
        "brand": rule.brand,
        "series": rule.series,
        "engine": rule.engine,
        "year_start": rule.year_start,
        "year_end": rule.year_end,
        "part_category": rule.part_category,
    }


class DiscontinuationSuggestionEngine:
    """Builds per-part-number stop bases and sibling-only compliant suggestions."""

    def __init__(self, *, policy_digest: str) -> None:
        self._policy_digest = policy_digest

    def _stop_bases(
        self,
        snapshot: ActiveLexiconSnapshot,
        stopped_codes: tuple[str, ...],
    ) -> tuple[StoppedPartBasis, ...]:
        snapshot_codes = {
            _normalize_code(row.get("oe_code"))
            for row in snapshot.oe_nodes
            if isinstance(row, dict) and row.get("oe_code")
        }
        bases: list[StoppedPartBasis] = []
        for code in stopped_codes:
            notice = snapshot.notice_for(code) or {}
            bases.append(
                StoppedPartBasis(
                    oe_code=code,
                    notice_id=str(notice.get("notice_id", "") or ""),
                    source=str(notice.get("source", "") or ""),
                    announced_at=str(notice.get("announced_at", "") or ""),
                    effective_from=str(notice.get("effective_from", "") or ""),
                    reason=str(notice.get("reason", "") or ""),
                    in_snapshot=code in snapshot_codes,
                )
            )
        return tuple(bases)

    @staticmethod
    def _notice_explicitly_covers(snapshot: ActiveLexiconSnapshot, code: str) -> bool:
        for row in snapshot.discontinuations:
            if not isinstance(row, dict):
                continue
            listed = {_normalize_code(row.get("oe_code"))}
            listed.update(_normalize_code(item) for item in (row.get("scope_oe_codes") or ()))
            if code in listed:
                return True
        return False

    def _collect_alias_hops(
        self,
        graph: OeAliasGraphService,
        stopped_codes: tuple[str, ...],
        alias_results: tuple[AliasResolutionResult, ...],
    ) -> dict[str, tuple[str, int]]:
        """Map sibling code -> (withdrawn code reached by the alias path, hop distance)."""
        reached: dict[str, tuple[str, int]] = {}
        for res in alias_results:
            if not res.resolved or not res.synonyms:
                continue
            for code in stopped_codes:
                if code not in res.synonyms:
                    continue
                for sibling in res.synonyms:
                    if sibling == code:
                        continue
                    hop = graph.hop_distance_between(code, sibling)
                    if hop < 0:
                        hop = 0
                    if sibling not in reached or hop < reached[sibling][1]:
                        reached[sibling] = (code, hop)
        return reached

    def build(
        self,
        *,
        query_id: str,
        parsed: ParsedVehicleQuery,
        snapshot: ActiveLexiconSnapshot,
        decision: FitmentDecision,
        alias_results: tuple[AliasResolutionResult, ...],
        graph: OeAliasGraphService,
        work_order_id: str | None = None,
        created_at: str | None = None,
    ) -> ComplianceSuggestion:
        stopped_codes = tuple(sorted(set(decision.discontinued_oe_codes)))
        created = created_at or _now_utc_iso()
        if work_order_id:
            idempotency_key = compute_canonical_digest(
                {
                    "work_order_id": work_order_id,
                    "query_id": query_id,
                    "normalized_query": parsed.normalized_query,
                    "brand_scope": snapshot.brand_scope,
                    "channel": snapshot.channel,
                },
                length=20,
            )
        else:
            idempotency_key = compute_canonical_digest(
                {
                    "query_id": query_id,
                    "normalized_query": parsed.normalized_query,
                    "brand_scope": snapshot.brand_scope,
                    "channel": snapshot.channel,
                    "epoch_fingerprint": snapshot.epoch_fingerprint,
                    "policy_digest": self._policy_digest,
                },
                length=20,
            )

        suggestion_id = f"SUG-{compute_canonical_digest({'key': idempotency_key}, length=14).upper()}"

        if not stopped_codes:
            return ComplianceSuggestion(
                suggestion_id=suggestion_id,
                query_id=query_id,
                normalized_query=parsed.normalized_query,
                brand_scope=snapshot.brand_scope,
                channel=snapshot.channel,
                epoch_id=snapshot.epoch_id,
                epoch_fingerprint=snapshot.epoch_fingerprint,
                policy_digest=self._policy_digest,
                work_order_id=work_order_id,
                idempotency_key=idempotency_key,
                status=STATUS_NO_STOPPED,
                stopped_parts=(),
                suggestions=(),
                declined=(),
                decision_status=decision.status.value,
                created_at=created,
            )

        stop_bases = self._stop_bases(snapshot, stopped_codes)

        # Candidate pool: every alias sibling of the withdrawn codes that the
        # active epoch knows about, plus siblings reached from the query's own
        # resolution results.
        alias_reached = self._collect_alias_hops(graph, stopped_codes, alias_results)
        snapshot_codes = {
            _normalize_code(row.get("oe_code"))
            for row in snapshot.oe_nodes
            if isinstance(row, dict) and row.get("oe_code")
        }
        pool: dict[str, tuple[str, int]] = {}
        for code in stopped_codes:
            resolution = graph.resolve(code)
            if not resolution.resolved:
                continue
            for sibling in resolution.synonyms:
                if sibling == code:
                    continue
                hop = graph.hop_distance_between(code, sibling)
                if hop < 0:
                    hop = 0
                if sibling not in pool or hop < pool[sibling][1]:
                    pool[sibling] = (code, hop)
        for sibling, (via, hop) in alias_reached.items():
            if sibling not in pool or hop < pool[sibling][1]:
                pool[sibling] = (via, hop)

        rules_by_oe: dict[str, list[FitmentRuleSpec]] = {}
        for raw_rule in snapshot.fitment_rules:
            rule = FitmentRuleSpec.from_dict(raw_rule)
            rules_by_oe.setdefault(rule.oe_code, []).append(rule)

        declined: list[DeclinedSuggestion] = []
        candidates: list[SuggestionCandidate] = []

        for sibling in sorted(pool):
            via, hop = pool[sibling]
            if sibling not in snapshot_codes:
                declined.append(
                    DeclinedSuggestion(
                        oe_code=sibling,
                        reason_code=REASON_NOT_IN_SNAPSHOT,
                        detail="No fitment evidence is loaded for this code in the active lexicon epoch.",
                        via_alias_of=via,
                        hops_away=hop,
                    )
                )
                continue
            if sibling in stopped_codes:
                notice_id = str((snapshot.notice_for(sibling) or {}).get("notice_id", ""))
                declined.append(
                    DeclinedSuggestion(
                        oe_code=sibling,
                        reason_code=REASON_DISCONTINUED,
                        detail=(
                            f"This part number is itself withdrawn by notice {notice_id}; "
                            "it is not a compliant replacement."
                            if notice_id
                            else "This part number is itself withdrawn in the active epoch."
                        ),
                        via_alias_of=via,
                        hops_away=hop,
                    )
                )
                continue
            if self._notice_explicitly_covers(snapshot, sibling):
                declined.append(
                    DeclinedSuggestion(
                        oe_code=sibling,
                        reason_code=REASON_DISCONTINUED,
                        detail="Announcement coverage explicitly withdraws this part number too.",
                        via_alias_of=via,
                        hops_away=hop,
                    )
                )
                continue

            sibling_rules = [rule for rule in rules_by_oe.get(sibling, []) if rule_matches_query(rule, parsed)]
            allowed = [rule for rule in sibling_rules if rule.action is FitmentAction.ALLOW]
            denied = [rule for rule in sibling_rules if rule.action is FitmentAction.DENY]
            # Only rules that target this sibling count as its own fitment
            # evidence; links that merely point at the withdrawn number do not.
            independent = [rule for rule in allowed if _normalize_code(rule.oe_code) == sibling]

            if denied and not independent:
                declined.append(
                    DeclinedSuggestion(
                        oe_code=sibling,
                        reason_code=REASON_EXISTING_DENY,
                        detail=f"Deny rule {denied[0].rule_id} covers this part number for the query.",
                        via_alias_of=via,
                        hops_away=hop,
                    )
                )
                continue

            if independent:
                winner = max(
                    independent,
                    key=lambda rule: (rule.specificity_score(), rule.priority, rule.rule_id),
                )
                candidates.append(
                    SuggestionCandidate(
                        oe_code=sibling,
                        basis_kind="FITMENT_RULE_ALLOW",
                        rule_id=winner.rule_id,
                        specificity=winner.specificity_score(),
                        priority=winner.priority,
                        calibrated_confidence=self._match_allowed_confidence(
                            decision, sibling, winner
                        ),
                        fitment_scope=_rule_scope(winner),
                        via_alias_of=via,
                        hop_distance=hop,
                    )
                )
                continue

            # No dedicated ALLOW rule: accept the sibling only if its own entry in
            # the qualified candidates carries independent confidence.
            qualified = next(
                (cand for cand in decision.allowed_candidates if cand.oe_code == sibling),
                None,
            )
            # A candidate without a recorded rule is still accepted when it survived
            # qualification through its own direct alias resolution (not merely via
            # the withdrawn number's alias path).
            if qualified is not None and (
                qualified.winning_rule_id is not None
                or (
                    qualified.oe_code not in stopped_codes
                    and any(res.resolved and res.queried_oe == sibling for res in alias_results)
                )
            ):
                candidates.append(
                    SuggestionCandidate(
                        oe_code=sibling,
                        basis_kind=(
                            "QUALIFIED_INDEPENDENT_RULE"
                            if qualified.winning_rule_id is not None
                            else "DIRECT_ALIAS_EVIDENCE"
                        ),
                        rule_id=qualified.winning_rule_id,
                        specificity=qualified.specificity,
                        priority=qualified.priority,
                        calibrated_confidence=qualified.calibrated_confidence,
                        fitment_scope={},
                        via_alias_of=via,
                        hop_distance=hop,
                    )
                )
                continue

            declined.append(
                DeclinedSuggestion(
                    oe_code=sibling,
                    reason_code=REASON_FITMENT_ONLY_VIA_STOPPED,
                    detail=(
                        "Reachable only through the withdrawn part number's alias path; "
                        "no independent fitment rule or qualified candidate exists."
                    ),
                    via_alias_of=via,
                    hops_away=hop,
                )
            )

        candidates.sort(
            key=lambda c: (-c.calibrated_confidence, -c.specificity, -c.priority, c.oe_code)
        )
        status = STATUS_SUGGESTED if candidates else STATUS_NO_COMPLIANT_REPLACEMENT

        return ComplianceSuggestion(
            suggestion_id=suggestion_id,
            query_id=query_id,
            normalized_query=parsed.normalized_query,
            brand_scope=snapshot.brand_scope,
            channel=snapshot.channel,
            epoch_id=snapshot.epoch_id,
            epoch_fingerprint=snapshot.epoch_fingerprint,
            policy_digest=self._policy_digest,
            work_order_id=work_order_id,
            idempotency_key=idempotency_key,
            status=status,
            stopped_parts=stop_bases,
            suggestions=tuple(candidates),
            declined=tuple(declined),
            decision_status=decision.status.value,
            created_at=created,
        )

    @staticmethod
    def _match_allowed_confidence(
        decision: FitmentDecision, oe_code: str, rule: FitmentRuleSpec
    ) -> float:
        for cand in decision.allowed_candidates:
            if cand.oe_code == oe_code and cand.winning_rule_id == rule.rule_id:
                return cand.calibrated_confidence
        return 0.0
