"""Unit tests for discontinuation compliance advice, per-part stop scope, and retry idempotency.

Covers TRAP-56 (work-order retry must not mint a second advice record) and
TRAP-57 (announcement-driven stop scope is decided per part number from each
sibling's own fitment evidence, not per equivalence class).
"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from auto_oe_rewriter.cli import SAMPLE_DATA_DIR, OeRewriterRuntime
from auto_oe_rewriter.core import LedgerConfig, OeLedgerDB
from auto_oe_rewriter.dict_epoch_gate import (
    DiscontinuationNotice,
    EpochValidationError,
)
from auto_oe_rewriter.rewrite_version_journal import RewriteVersionJournalService


def _baseline_payload(**overrides: object) -> dict:
    data = json.loads((SAMPLE_DATA_DIR / "oe_lexicon_v1_baseline.json").read_text(encoding="utf-8"))
    data.update(overrides)
    return data


def _notice(**overrides: object) -> dict:
    base = {
        "oe_code": "06H115561",
        "notice_id": "VW-ANN-2026-014",
        "source": "VW ETKA Bulletin",
        "announced_at": "2026-05-20",
        "effective_from": "2026-05-20T00:00:00Z",
        "reason": "06H115561 系列机滤密封圈批次召回，授权渠道停止供应",
    }
    base.update(overrides)
    return base


class TestDiscontinuationNoticeParsing(unittest.TestCase):
    """Verify announcement payload normalization accepts the documented shapes."""

    def test_wordpress_style_alias_fields_and_scope_normalization(self) -> None:
        notice = DiscontinuationNotice.from_dict(
            {
                "part_number": "06h-115-561b",
                "announcement_no": "ANN-9",
                "authority": "OEM",
                "effective_date": "2026-05-20",
                "replacements": ["06J-115-403-Q", "06J115403Q"],
                "affected_oe_codes": ["06j115403c"],
            }
        )
        self.assertEqual(notice.oe_code, "06H115561B")
        self.assertEqual(notice.notice_id, "ANN-9")
        self.assertEqual(notice.source, "OEM")
        self.assertEqual(notice.replacement_oe_codes, ("06J115403Q",))
        self.assertEqual(notice.scope_oe_codes, ("06J115403C",))

    def test_bare_code_string_is_accepted_and_empty_code_rejected(self) -> None:
        self.assertEqual(DiscontinuationNotice.from_any("06J115403Q").oe_code, "06J115403Q")
        with self.assertRaises(EpochValidationError):
            DiscontinuationNotice.from_dict({"notice_id": "X"})


class TestComplianceSuggestion(unittest.TestCase):
    """Verify stop basis, per-part stop scope, independent-fitment suggestions, and dedup."""

    def _runtime(self, payload: dict) -> OeRewriterRuntime:
        runtime = OeRewriterRuntime(db_path=":memory:")
        runtime.publish_lexicon(payload)
        return runtime

    def test_stop_basis_names_announcement_for_each_withdrawn_part(self) -> None:
        payload = _baseline_payload(
            epoch_id="EP-BASIS",
            effective_to="2027-01-01T00:00:00Z",
            discontinuations=[_notice(scope_oe_codes=["06H115561", "06H115561B"])],
        )
        runtime = self._runtime(payload)
        try:
            res = runtime.rewrite_query(
                query_id="Q-BASIS",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
            )
        finally:
            runtime.close()
        suggestion = res["compliance_suggestion"]
        self.assertEqual(suggestion["status"], "SUGGESTED")
        bases = {item["oe_code"]: item for item in suggestion["stopped_parts"]}
        self.assertEqual(set(bases), {"06H115561", "06H115561B"})
        for basis in bases.values():
            self.assertEqual(basis["notice_id"], "VW-ANN-2026-014")
            self.assertEqual(basis["source"], "VW ETKA Bulletin")
            self.assertIn("批次召回", basis["reason"])
            self.assertTrue(basis["in_snapshot"])
        # Both codes were explicitly named by the notice scope, so neither may be
        # recommended back; only the independently allowed sibling survives.
        suggested = [item["oe_code"] for item in suggestion["suggestions"]]
        self.assertEqual(suggested, ["06J115403Q"])
        self.assertIn(
            "FIT-VAG-EA888-GEN3-ALLOW",
            [item["rule_id"] for item in suggestion["suggestions"]],
        )
        unchanged = [item["oe_code"] for item in suggestion["declined"]]
        self.assertIn("06H115561B", unchanged)
        self.assertNotIn("06H115561", suggested)

    def test_sibling_with_independent_allow_rule_survives_family_wide_notice(self) -> None:
        sibling_rule = {
            "rule_id": "FIT-06C-INDEPENDENT-ALLOW",
            "brand": "大众",
            "series": "帕萨特",
            "engine": "EA888",
            "year_start": 2019,
            "year_end": 2022,
            "part_category": "OIL_FILTER",
            "oe_code": "06J115403C",
            "action": "ALLOW",
            "priority": 30,
            "base_logit": 2.4,
        }
        payload = _baseline_payload(
            epoch_id="EP-FAMILY-INDEP",
            effective_to="2027-01-01T00:00:00Z",
            fitment_rules=[*json.loads((SAMPLE_DATA_DIR / "oe_lexicon_v1_baseline.json").read_text(encoding="utf-8"))["fitment_rules"], sibling_rule],
            discontinuations=[_notice()],
        )
        runtime = self._runtime(payload)
        try:
            res = runtime.rewrite_query(
                query_id="Q-FAMILY-INDEP",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
            )
        finally:
            runtime.close()
        suggestion = res["compliance_suggestion"]
        suggested = [item["oe_code"] for item in suggestion["suggestions"]]
        self.assertIn("06J115403C", suggested)
        basis = next(item for item in suggestion["suggestions"] if item["oe_code"] == "06J115403C")
        self.assertEqual(basis["basis_kind"], "FITMENT_RULE_ALLOW")
        self.assertEqual(basis["rule_id"], "FIT-06C-INDEPENDENT-ALLOW")

    def test_family_stop_without_scope_keeps_only_evidence_backed_siblings(self) -> None:
        payload = _baseline_payload(
            epoch_id="EP-FAMILY",
            effective_to="2027-01-01T00:00:00Z",
            discontinuations=[_notice()],
        )
        runtime = self._runtime(payload)
        try:
            res = runtime.rewrite_query(
                query_id="Q-FAMILY",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
            )
        finally:
            runtime.close()
        self.assertEqual(res["qualification"]["discontinued_oe_codes"], ["06H115561"])
        declined = {item["oe_code"]: item["reason_code"] for item in res["compliance_suggestion"]["declined"]}
        self.assertEqual(declined.get("06J115403C"), "FITMENT_ONLY_VIA_STOPPED_PART")
        # The withdrawn number is never offered as a replacement, even though its
        # cluster siblings are still reachable through the alias path.
        self.assertNotIn(
            "06H115561", [item["oe_code"] for item in res["compliance_suggestion"]["suggestions"]]
        )
        suggested = [item["oe_code"] for item in res["compliance_suggestion"]["suggestions"]]
        self.assertIn("06J115403Q", suggested)
        self.assertIn("06H115561B", suggested)
        # The withdrawn number never leaks back through the alias path.
        self.assertNotIn("06H115561", res["compiled_tree"]["canonical_oe_list"])
    def test_notice_scope_explicitly_withdrawing_sibling_is_reported(self) -> None:
        payload = _baseline_payload(
            epoch_id="EP-SCOPE-SIB",
            effective_to="2027-01-01T00:00:00Z",
            discontinuations=[_notice(scope_oe_codes=["06H115561", "06J115403C"])],
        )
        runtime = self._runtime(payload)
        try:
            res = runtime.rewrite_query(
                query_id="Q-SCOPE-SIB",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
            )
        finally:
            runtime.close()
        declined = {item["oe_code"]: item["reason_code"] for item in res["compliance_suggestion"]["declined"]}
        self.assertEqual(declined.get("06J115403C"), "ANNOUNCED_DISCONTINUED")

    def test_work_order_retry_does_not_create_second_advice_or_receipt(self) -> None:
        payload = _baseline_payload(
            epoch_id="EP-RETRY",
            effective_to="2027-01-01T00:00:00Z",
            discontinuations=[_notice(scope_oe_codes=["06H115561", "06H115561B"])],
        )
        runtime = self._runtime(payload)
        try:
            first = runtime.rewrite_query(
                query_id="Q-RETRY",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
                work_order_id="WO-2026-0612-001",
            )
            second = runtime.rewrite_query(
                query_id="Q-RETRY",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
                work_order_id="WO-2026-0612-001",
            )
            self.assertFalse(first["suggestion_reused"])
            self.assertTrue(second["suggestion_reused"])
            self.assertEqual(first["receipt_id"], second["receipt_id"])
            self.assertEqual(
                first["compliance_suggestion"]["suggestion_id"],
                second["compliance_suggestion"]["suggestion_id"],
            )
            self.assertEqual(len(runtime.journal.list_suggestions()), 1)
            receipts = runtime.journal.replay(limit=10)
            self.assertEqual(len(receipts), 1)
        finally:
            runtime.close()

    def test_distinct_work_orders_still_get_separate_advice(self) -> None:
        payload = _baseline_payload(
            epoch_id="EP-DISTINCT",
            effective_to="2027-01-01T00:00:00Z",
            discontinuations=[_notice(scope_oe_codes=["06H115561", "06H115561B"])],
        )
        runtime = self._runtime(payload)
        try:
            one = runtime.rewrite_query(
                query_id="Q-D1",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
                work_order_id="WO-A",
            )
            two = runtime.rewrite_query(
                query_id="Q-D2",
                raw_query="大众 帕萨特 2019款 EA888 06H-115-561B 机油滤芯",
                work_order_id="WO-B",
            )
            self.assertNotEqual(
                one["compliance_suggestion"]["idempotency_key"],
                two["compliance_suggestion"]["idempotency_key"],
            )
            self.assertEqual(len(runtime.journal.list_suggestions()), 2)
        finally:
            runtime.close()

    def test_non_automotive_query_yields_no_stop_advice(self) -> None:
        payload = _baseline_payload(
            epoch_id="EP-OOD",
            effective_to="2027-01-01T00:00:00Z",
            discontinuations=[_notice()],
        )
        runtime = self._runtime(payload)
        try:
            res = runtime.rewrite_query(
                query_id="Q-OOD",
                raw_query="火星探测车 ZZZ999 超导磁悬浮轴承 999-XXX-000",
            )
        finally:
            runtime.close()
        # The notice names 06H115561, which this query never touches.
        self.assertEqual(res["compliance_suggestion"]["stopped_parts"], [])
        self.assertEqual(res["compliance_suggestion"]["suggestions"], [])


class TestSuggestionPersistence(unittest.TestCase):
    """Verify the SQLite WAL suggestion table, queries, and audit export."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory(prefix="test_suggestion_")
        self.db = OeLedgerDB(LedgerConfig(db_path=str(Path(self._tmpdir.name) / "suggestions.sqlite3")))
        self.service = RewriteVersionJournalService(self.db)

    def tearDown(self) -> None:
        self.db.close()
        self._tmpdir.cleanup()

    def test_schema_and_audit_export_include_suggestions(self) -> None:
        counts = self.db.table_counts()
        self.assertIn("discontinuity_suggestions", counts)
        out_path = Path(self._tmpdir.name) / "audit.json"
        meta = self.service.export_json(out_path)
        loaded = json.loads(out_path.read_text(encoding="utf-8"))
        self.assertEqual(meta.bundle_digest, loaded["bundle_digest"])
        self.assertEqual(loaded["suggestions"], [])


if __name__ == "__main__":
    unittest.main()
