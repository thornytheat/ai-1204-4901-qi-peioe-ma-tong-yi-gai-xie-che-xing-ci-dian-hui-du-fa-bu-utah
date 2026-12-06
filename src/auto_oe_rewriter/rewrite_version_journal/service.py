"""Public service facade for M7: rewrite receipt journal and canary reconciliation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from auto_oe_rewriter.core import OeLedgerDB
from auto_oe_rewriter.recall_query_compiler.contracts import CompiledRewriteTree
from auto_oe_rewriter.rewrite_version_journal.contracts import (
    ComplianceSuggestion,
    EpochReconciliationReport,
    JournalExportResult,
    RewriteJournalReceipt,
)
from auto_oe_rewriter.rewrite_version_journal.journal_engine import RewriteVersionJournalEngine


class RewriteVersionJournalService:
    """Service recording rewrite receipts, reconciles canary diffs, and exports audit JSON."""

    def __init__(self, ledger_db: OeLedgerDB) -> None:
        self._db = ledger_db
        self._engine = RewriteVersionJournalEngine(ledger_db)

    def record(
        self,
        *,
        raw_query: str,
        compiled: CompiledRewriteTree,
        work_order_id: str | None = None,
        idempotency_key: str | None = None,
        stopped_parts: tuple[dict[str, Any], ...] = (),
        suggestions: tuple[dict[str, Any], ...] = (),
        declined: tuple[dict[str, Any], ...] = (),
    ) -> RewriteJournalReceipt:
        return self._engine.append_receipt(
            raw_query=raw_query,
            compiled=compiled,
            work_order_id=work_order_id,
            idempotency_key=idempotency_key,
            stopped_parts=stopped_parts,
            suggestions=suggestions,
            declined=declined,
        )

    def issue_suggestion(self, suggestion: ComplianceSuggestion) -> tuple[ComplianceSuggestion, bool]:
        return self._engine.persist_suggestion(suggestion)

    def get_suggestion(self, suggestion_id: str) -> ComplianceSuggestion | None:
        return self._engine.fetch_suggestion(suggestion_id)

    def get_suggestion_by_key(self, idempotency_key: str) -> ComplianceSuggestion | None:
        return self._engine.fetch_suggestion_by_key(idempotency_key)

    def list_suggestions(
        self,
        *,
        query_id: str | None = None,
        brand_scope: str | None = None,
        channel: str | None = None,
        epoch_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = self._engine.list_suggestions(
            query_id=query_id,
            brand_scope=brand_scope,
            channel=channel,
            epoch_id=epoch_id,
            limit=limit,
        )
        return [item.to_dict() for item in rows]

    def get_receipt(self, receipt_id: str) -> RewriteJournalReceipt | None:
        return self._engine.fetch_receipt(receipt_id)

    def replay(
        self,
        *,
        epoch_id: str | None = None,
        query_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = self._engine.replay_receipts(epoch_id=epoch_id, query_id=query_id, limit=limit)
        return [item.to_dict() for item in rows]

    def reconcile(
        self,
        baseline_epoch_id: str,
        canary_epoch_id: str,
    ) -> EpochReconciliationReport:
        return self._engine.reconcile_epochs(baseline_epoch_id, canary_epoch_id)

    def health_summary(self, epoch_id: str | None = None) -> dict[str, Any]:
        return self._engine.summarize_epoch_health(epoch_id=epoch_id)

    def export_json(
        self,
        output_path: str | Path,
        *,
        epoch_id: str | None = None,
    ) -> JournalExportResult:
        return self._engine.export_audit_bundle(output_path, epoch_id=epoch_id)

    def ledger_overview(self) -> dict[str, Any]:
        return {
            "journal_mode": self._db.journal_mode(),
            "table_counts": self._db.table_counts(),
            "health": self._engine.summarize_epoch_health(),
        }
