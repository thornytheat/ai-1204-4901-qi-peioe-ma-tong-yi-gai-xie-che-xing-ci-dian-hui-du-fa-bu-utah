"""Typed contracts and error types for lexicon canary epoch governance."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class EpochStatus(str, Enum):
    """Lifecycle states of a vehicle OE lexicon release epoch."""

    STAGED = "STAGED"
    CANARY = "CANARY"
    ACTIVE = "ACTIVE"
    SUPERSEDED = "SUPERSEDED"
    ROLLED_BACK = "ROLLED_BACK"


@dataclass(frozen=True)
class OverlapConflictDetail:
    """Describes an overlapping effective window between candidate and existing epochs."""

    conflicting_epoch_id: str
    conflicting_status: str
    existing_from: str
    existing_to: str | None
    overlap_start: str
    overlap_end: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflicting_epoch_id": self.conflicting_epoch_id,
            "conflicting_status": self.conflicting_status,
            "existing_from": self.existing_from,
            "existing_to": self.existing_to,
            "overlap_start": self.overlap_start,
            "overlap_end": self.overlap_end,
        }


class EpochValidationError(ValueError):
    """Raised when a lexicon epoch payload or time window is malformed."""


class EpochOverlapError(EpochValidationError):
    """Raised when a candidate epoch window overlaps an active or canary window (TRAP-25)."""

    def __init__(self, message: str, conflicts: tuple[OverlapConflictDetail, ...]) -> None:
        super().__init__(message)
        self.conflicts = conflicts

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": "EPOCH_WINDOW_OVERLAP",
            "message": str(self),
            "conflicts": [item.to_dict() for item in self.conflicts],
        }


def _normalize_oe_code(raw: Any) -> str:
    return str(raw or "").strip().upper().replace("-", "").replace(" ", "")


def _first_value(data: dict[str, Any], *keys: str, default: Any = "") -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


@dataclass(frozen=True)
class DiscontinuationNotice:
    """OEM/regulator announcement withdrawing one OE part number from the fitment catalog."""

    oe_code: str
    notice_id: str
    source: str = ""
    announced_at: str = ""
    effective_from: str = ""
    reason: str = ""
    replacement_oe_codes: tuple[str, ...] = ()
    scope_oe_codes: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "DiscontinuationNotice":
        code = _normalize_oe_code(
            _first_value(data, "oe_code", "oe", "part_number", "discontinued_oe", "code")
        )
        if not code:
            raise EpochValidationError("Discontinuation notice requires a non-empty oe_code")
        notice_id = str(
            _first_value(
                data,
                "notice_id",
                "notice_no",
                "announcement_id",
                "announcement_no",
                "bulletin_id",
                default=f"ANN-{code}",
            )
        ).strip()
        replacements_raw = _first_value(
            data, "replacement_oe_codes", "replacements", "replacement_oe", default=()
        )
        if isinstance(replacements_raw, str):
            replacements_raw = [replacements_raw]
        replacements = tuple(
            dict.fromkeys(
                _normalize_oe_code(item) for item in (replacements_raw or ()) if _normalize_oe_code(item)
            )
        )
        scope_raw = _first_value(data, "scope_oe_codes", "scope", "affected_oe_codes", default=())
        if isinstance(scope_raw, str):
            scope_raw = [scope_raw]
        scope = tuple(
            dict.fromkeys(_normalize_oe_code(item) for item in (scope_raw or ()) if _normalize_oe_code(item))
        )
        return cls(
            oe_code=code,
            notice_id=notice_id or f"ANN-{code}",
            source=str(_first_value(data, "source", "issuer", "authority", default="")).strip(),
            announced_at=str(
                _first_value(data, "announced_at", "announce_date", "published_at", default="")
            ).strip(),
            effective_from=str(
                _first_value(data, "effective_from", "effective_date", "starts_at", default="")
            ).strip(),
            reason=str(_first_value(data, "reason", "basis", "description", default="")).strip(),
            replacement_oe_codes=replacements,
            scope_oe_codes=scope,
        )

    @classmethod
    def from_any(cls, raw: Any) -> "DiscontinuationNotice":
        if isinstance(raw, DiscontinuationNotice):
            return raw
        if isinstance(raw, str):
            return cls.from_dict({"oe_code": raw})
        if isinstance(raw, dict):
            return cls.from_dict(raw)
        raise EpochValidationError(f"Unsupported discontinuation notice payload: {raw!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "oe_code": self.oe_code,
            "notice_id": self.notice_id,
            "source": self.source,
            "announced_at": self.announced_at,
            "effective_from": self.effective_from,
            "reason": self.reason,
            "replacement_oe_codes": list(self.replacement_oe_codes),
            "scope_oe_codes": list(self.scope_oe_codes),
        }


def parse_discontinuation_notices(raw: Any) -> tuple[DiscontinuationNotice, ...]:
    """Normalize supported announcement payload shapes into deduplicated notices."""
    if raw is None:
        return ()
    if isinstance(raw, dict):
        raw = raw.get("notices") or raw.get("items") or raw.get("announcements") or ()
    if isinstance(raw, (str, DiscontinuationNotice)):
        raw = [raw]
    notices: list[DiscontinuationNotice] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        notice = DiscontinuationNotice.from_any(item)
        key = (notice.oe_code, notice.notice_id)
        if key in seen:
            continue
        seen.add(key)
        notices.append(notice)
    return tuple(notices)


@dataclass(frozen=True)
class LexiconEpochDraft:
    """Inbound draft submitted for lexicon canary or baseline publication."""

    epoch_id: str
    brand_scope: str
    channel: str
    effective_from: str
    effective_to: str | None
    rollout_percent: int
    description: str
    oe_nodes: tuple[dict[str, Any], ...] = ()
    alias_edges: tuple[dict[str, Any], ...] = ()
    fitment_rules: tuple[dict[str, Any], ...] = ()
    discontinuations: tuple[DiscontinuationNotice, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LexiconEpochDraft":
        raw_notices = (
            data.get("discontinuations")
            or data.get("discontinued_oe_codes")
            or data.get("recall_notices")
            or data.get("announcements")
        )
        return cls(
            epoch_id=str(data["epoch_id"]).strip(),
            brand_scope=str(data["brand_scope"]).strip().upper(),
            channel=str(data.get("channel", "garage_b2b")).strip(),
            effective_from=str(data["effective_from"]).strip(),
            effective_to=(str(data["effective_to"]).strip() if data.get("effective_to") else None),
            rollout_percent=int(data.get("rollout_percent", 100)),
            description=str(data.get("description", "")).strip(),
            oe_nodes=tuple(data.get("oe_nodes") or ()),
            alias_edges=tuple(data.get("alias_edges") or ()),
            fitment_rules=tuple(data.get("fitment_rules") or ()),
            discontinuations=parse_discontinuation_notices(raw_notices),
        )

    def canonical_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "oe_nodes": list(self.oe_nodes),
            "alias_edges": list(self.alias_edges),
            "fitment_rules": list(self.fitment_rules),
        }
        # Only materialize the key when announcements exist so existing epoch
        # fingerprints remain byte-for-byte stable.
        if self.discontinuations:
            payload["discontinuations"] = [notice.to_dict() for notice in self.discontinuations]
        return payload


@dataclass(frozen=True)
class LexiconEpochRecord:
    """Persisted lexicon epoch row stored in SQLite WAL."""

    epoch_id: str
    brand_scope: str
    channel: str
    effective_from: str
    effective_to: str | None
    rollout_percent: int
    status: EpochStatus
    epoch_fingerprint: str
    description: str
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "epoch_id": self.epoch_id,
            "brand_scope": self.brand_scope,
            "channel": self.channel,
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "rollout_percent": self.rollout_percent,
            "status": self.status.value,
            "epoch_fingerprint": self.epoch_fingerprint,
            "description": self.description,
            "oe_node_count": len(self.payload.get("oe_nodes") or ()),
            "alias_edge_count": len(self.payload.get("alias_edges") or ()),
            "fitment_rule_count": len(self.payload.get("fitment_rules") or ()),
            "discontinued_oe_count": len(self.payload.get("discontinuations") or ()),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class ActiveLexiconSnapshot:
    """Immutable snapshot propagated downstream to alias graph, qualifier, compiler, and journal."""

    epoch_id: str
    brand_scope: str
    channel: str
    status: EpochStatus
    epoch_fingerprint: str
    effective_from: str
    effective_to: str | None
    rollout_percent: int
    oe_nodes: tuple[dict[str, Any], ...]
    alias_edges: tuple[dict[str, Any], ...]
    fitment_rules: tuple[dict[str, Any], ...]
    discontinuations: tuple[dict[str, Any], ...] = ()

    def notice_for(self, oe_code: str) -> dict[str, Any] | None:
        """Return the announcement row that withdrew oe_code in this epoch, if any."""
        normalized = _normalize_oe_code(oe_code)
        for row in self.discontinuations:
            if normalized in self._notice_withdrawn_codes(row):
                return row
        return None

    @staticmethod
    def _notice_withdrawn_codes(row: dict[str, Any]) -> frozenset[str]:
        codes = {_normalize_oe_code(row.get("oe_code"))}
        codes.update(_normalize_oe_code(item) for item in (row.get("scope_oe_codes") or ()))
        return frozenset(code for code in codes if code)

    def withdrawn_oe_codes(self) -> tuple[str, ...]:
        """All part numbers explicitly withdrawn by announcements in this epoch.

        The announced number is always withdrawn; additional `scope_oe_codes`
        entries are only honored when the announcement names them explicitly.
        Announcements never imply a whole equivalence class by default.
        """
        withdrawn: set[str] = set()
        for row in self.discontinuations:
            if isinstance(row, dict):
                withdrawn.update(self._notice_withdrawn_codes(row))
        return tuple(sorted(withdrawn))

    def to_header_dict(self) -> dict[str, Any]:
        return {
            "epoch_id": self.epoch_id,
            "brand_scope": self.brand_scope,
            "channel": self.channel,
            "status": self.status.value,
            "epoch_fingerprint": self.epoch_fingerprint,
            "effective_from": self.effective_from,
            "effective_to": self.effective_to,
            "rollout_percent": self.rollout_percent,
        }


@dataclass(frozen=True)
class EpochTransitionRecord:
    """Audit row capturing publish, activate, and rollback transitions."""

    transition_id: int
    epoch_id: str
    brand_scope: str
    channel: str
    action: str
    from_status: str
    to_status: str
    previous_fingerprint: str
    new_fingerprint: str
    reason: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "transition_id": self.transition_id,
            "epoch_id": self.epoch_id,
            "brand_scope": self.brand_scope,
            "channel": self.channel,
            "action": self.action,
            "from_status": self.from_status,
            "to_status": self.to_status,
            "previous_fingerprint": self.previous_fingerprint,
            "new_fingerprint": self.new_fingerprint,
            "reason": self.reason,
            "created_at": self.created_at,
        }
