"""Lifecycle receipts: their paths, records, the pending set, the writer and the reader.

A receipt is one JSON file in the `recipient-state/1` shape at

    <inbox_dir>/_receipts/<YYYY-MM-DD>/<message-dir>/<slug>@<machine>.<event>.json

on the ACTING machine's own inbox ref. No machine writes another machine's ref. The path is
deterministic, so a receipt is written at most once: a second write of the same (message,
recipient, event) leaves the tip tree unchanged and pushes nothing. A failed push loses nothing:
the writer keeps the pending set on disk and folds it into the next write.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_git_inbox import state as rs
from ai_git_inbox.config import Layout
from ai_git_inbox.envelope import DEFAULT_LAYOUT, receipt_day
from ai_git_inbox.journal import RECEIPTS_PENDING, LockBusy, Spool
from ai_git_inbox.sender import InboxSender

RUNG = rs.RUNG_GIT_INBOX
_SAFE_SEGMENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")
LEGACY_DIR_PREFIX = "legacy-"


def iso(moment: dt.datetime) -> str:
    return moment.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def receipt_dir_name(message_id: str) -> str:
    """The message id itself, or `legacy-<16 hex>` for an id that is not one path segment."""
    if _SAFE_SEGMENT_RE.match(message_id):
        return message_id
    return LEGACY_DIR_PREFIX + hashlib.sha256(message_id.encode("utf-8")).hexdigest()[:16]


def message_receipts_dir(message_id: str, layout: Layout = DEFAULT_LAYOUT) -> str:
    directory = receipt_dir_name(message_id)
    return f"{layout.receipts_root}/{receipt_day(directory, layout)}/{directory}"


def receipt_path(
    message_id: str, recipient: str, event: str, layout: Layout = DEFAULT_LAYOUT
) -> str:
    return f"{message_receipts_dir(message_id, layout)}/{recipient}.{event}.json"


def is_receipt_path(path: str, layout: Layout = DEFAULT_LAYOUT) -> bool:
    return path.startswith(f"{layout.receipts_root}/") and path.endswith(".json")


def build(
    *,
    message_id: str,
    recipient: str,
    event: str,
    at: str,
    message_ref: str = "",
    evidence: Mapping[str, Any] | None = None,
) -> rs.RecipientRecord:
    return rs.RecipientRecord(
        rung=RUNG,
        message_id=message_id,
        recipient=recipient,
        event=event,
        at=at,
        extra={"message_ref": message_ref, "evidence": dict(evidence or {})},
    )


def render(record: rs.RecipientRecord) -> str:
    return json.dumps(record.as_dict(), indent=2, sort_keys=True) + "\n"


def parse(text: str) -> rs.RecipientRecord:
    try:
        raw = json.loads(text)
    except ValueError as exc:
        raise rs.RecordError("not JSON") from exc
    return rs.RecipientRecord.from_dict(raw)


@dataclass(frozen=True)
class WriteOutcome:
    committed: tuple[str, ...] = ()
    pending: int = 0
    reason: str = ""
    commit: str = ""

    @property
    def ok(self) -> bool:
        return not self.reason


@dataclass
class ReceiptWriter:
    """Commit receipts to this machine's inbox ref, carrying the pending set across failures."""

    sender: InboxSender
    state_dir: Path

    @property
    def pending(self) -> Spool:
        return Spool(self.state_dir / RECEIPTS_PENDING)

    def _path(self, record: rs.RecipientRecord) -> str:
        return receipt_path(record.message_id, record.recipient, record.event, self.sender.layout)

    def commit(
        self, records: Iterable[rs.RecipientRecord], *, now: dt.datetime | None = None
    ) -> WriteOutcome:
        incoming = list(records)
        try:
            with self.pending.locked():
                known = []
                for raw in self.pending.load():
                    try:
                        known.append(rs.RecipientRecord.from_dict(raw))
                    except rs.RecordError:
                        continue
                merged_records = {self._path(r): r for r in [*known, *incoming]}
                self.pending.save(r.as_dict() for r in merged_records.values())
        except LockBusy as exc:
            return WriteOutcome(pending=len(incoming), reason=str(exc))
        if not merged_records:
            return WriteOutcome()
        files = {path: render(record) for path, record in merged_records.items()}
        outcome = self.sender.commit_files(files, subject=f"receipts: {len(files)}", now=now)
        if not outcome.sent:
            return WriteOutcome(pending=len(files), reason=outcome.reason)
        try:
            with self.pending.locked():
                self.pending.save(
                    raw
                    for raw in self.pending.load()
                    if _raw_path(raw, self.sender.layout) not in files
                )
        except LockBusy as exc:
            return WriteOutcome(pending=len(files), reason=str(exc), commit=outcome.commit)
        written = tuple(p for p in outcome.path.split(",") if p)
        return WriteOutcome(committed=written, commit=outcome.commit)


def _raw_path(raw: Mapping[str, Any], layout: Layout) -> str:
    return receipt_path(
        str(raw.get("message_id")), str(raw.get("recipient")), str(raw.get("event")), layout
    )
