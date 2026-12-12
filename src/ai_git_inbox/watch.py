"""The watcher loop: fetch, enumerate, dedupe against the ledger, match, hold, deliver.

One poll fetches every inbox ref into the read namespace, then reads the tips it has; a fetch
failure is recorded in `status.json` as `remote: unreachable (<reason>)`, never as "no
messages". Each message id is settled at most once in `delivered.jsonl`.

A machine command (`RE: session: ...` addressed to `*@<this host>`) is applied after the hold
check, under the ledger lock: a poll that finds the id already settled returns, otherwise it
appends `session-attempted` before it calls the `MachineCommandHandler`. A crash after that
reservation leaves the id settled, so no restart runs the command again. With no handler the id
is settled once as `session-unsupported-machine-command`, with no other side effect.
"""

from __future__ import annotations

import datetime as dt
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ai_git_inbox.address import WILDCARD
from ai_git_inbox.config import Config
from ai_git_inbox.envelope import Envelope, EnvelopeError, match_recipients, parse_envelope
from ai_git_inbox.journal import DELIVERED, Spool
from ai_git_inbox.ports import MACHINE_TARGET, DeliveryLayer, Notice, Ports
from ai_git_inbox.receipts import iso
from ai_git_inbox.store import GitStore, InboxFile

OUTCOME_WRITTEN = "written"
OUTCOME_HELD = "held"
OUTCOME_PENDING = "pending"
OUTCOME_EXPIRED = "expired"
OUTCOME_NOT_FOR_MACHINE = "not-for-this-machine"
OUTCOME_REFUSED_OVERSIZE = "refused(oversize)"
OUTCOME_SESSION_ATTEMPTED = "session-attempted"
OUTCOME_UNSUPPORTED_COMMAND = "session-unsupported-machine-command"
HOOK_FLOOR = "hook"
REASON_NO_HOOK_FLOOR = "delivery omits the hook floor"
DEFAULT_DELIVERY = ("hook",)
STATUS_NAME = "status.json"


@dataclass
class LedgerView:
    done_ids: set[str] = field(default_factory=set)
    first_at: dict[str, str] = field(default_factory=dict)
    outcomes: dict[str, str] = field(default_factory=dict)
    reached: dict[str, set[str]] = field(default_factory=dict)


@dataclass
class Ledger:
    path: Path

    @property
    def spool(self) -> Spool:
        return Spool(self.path)

    def locked(self):
        return self.spool.locked()

    def read(self) -> LedgerView:
        view = LedgerView()
        for record in self.spool.load():
            message_id = str(record.get("id", ""))
            if not message_id:
                continue
            view.first_at.setdefault(message_id, str(record.get("at", "")))
            view.outcomes[message_id] = str(record.get("outcome", ""))
            reached = view.reached.setdefault(message_id, set())
            reached.update(
                str(s) for s in [*(record.get("targets") or []), *(record.get("held") or [])]
            )
            if record.get("pending"):
                view.done_ids.discard(message_id)
            else:
                view.done_ids.add(message_id)
        return view

    def append(self, records: list[dict[str, Any]]) -> None:
        self.spool.append(records)


@dataclass
class PollReport:
    remote: str
    delivered: list[tuple[str, str]] = field(default_factory=list)
    outcomes: dict[str, str] = field(default_factory=dict)
    delivery_reason: str = ""
    resent: list[str] = field(default_factory=list)


def delivery_layers(
    configured: tuple[str, ...], available: dict[str, DeliveryLayer]
) -> tuple[list[DeliveryLayer], str]:
    """The ordered layers, with the hook floor: a list without it falls back to the default."""
    names, reason = configured, ""
    if HOOK_FLOOR not in configured:
        names, reason = DEFAULT_DELIVERY, REASON_NO_HOOK_FLOOR
    return [available[name] for name in names if name in available], reason


@dataclass
class Watcher:
    store: GitStore
    config: Config
    ports: Ports
    now: Callable[[], dt.datetime] = field(default=lambda: dt.datetime.now(dt.UTC))
    drain: Callable[[], list] | None = None

    @property
    def state_dir(self) -> Path:
        return self.config.state_path

    @property
    def ledger(self) -> Ledger:
        return Ledger(self.state_dir / DELIVERED)

    @property
    def host(self) -> str:
        return self.config.host

    def poll(self) -> PollReport:
        resent = []
        if self.drain is not None:
            resent = [r.message_id for r in self.drain() if getattr(r, "state", "") == "sent"]
        reason = self.store.fetch()
        report = PollReport(remote="ok" if not reason else f"unreachable ({reason})", resent=resent)
        layers, report.delivery_reason = delivery_layers(
            self.config.delivery, {layer.name: layer for layer in self.ports.layers}
        )
        for file in self.store.files():
            self._one(file, layers, report)
        self._write_status(report)
        return report

    def _record(self, file: InboxFile, message_id: str, outcome: str, **extra: Any) -> dict:
        return {
            "id": message_id,
            "outcome": outcome,
            "at": iso(self.now()),
            "source": self.store.source_of(file.machine),
            "path": file.path,
            "blob": file.blob,
            **extra,
        }

    def _one(self, file: InboxFile, layers: list[DeliveryLayer], report: PollReport) -> None:
        text = self.store.blob_text(file.blob)
        if text is None:
            return
        source = self.store.source_of(file.machine)
        view = self.ledger.read()
        try:
            envelope = parse_envelope(
                text,
                path=file.path,
                source=source,
                max_bytes=self.config.max_bytes,
                layout=self.config.layout,
            )
        except EnvelopeError as exc:
            message_id = f"{source}:{file.path}"
            if message_id not in view.done_ids:
                outcome = (
                    OUTCOME_REFUSED_OVERSIZE
                    if exc.reason == "oversize"
                    else f"refused({exc.reason})"
                )
                self.ledger.append([self._record(file, message_id, outcome)])
                report.outcomes[message_id] = outcome
            return
        if envelope.id in view.done_ids:
            return
        if self._is_machine_command(envelope):
            report.outcomes[envelope.id] = self._machine_command(file, envelope)
            return
        report.outcomes[envelope.id] = self._deliver(file, envelope, view, layers, report)

    def _is_machine_command(self, envelope: Envelope) -> bool:
        return envelope.re.startswith("session:") and any(
            address.slug == WILDCARD and address.machine == self.host for address in envelope.to
        )

    def _sender(self, envelope: Envelope) -> str:
        return str(envelope.from_) if envelope.from_ is not None else "unknown"

    def _hold(self, target: str, sender: str) -> bool:
        return self.ports.need("hold").held(target, sender)

    def _write_held(self, envelope: Envelope, target: str, file: InboxFile) -> None:
        held = self.state_dir / "held"
        held.mkdir(parents=True, exist_ok=True)
        record = {
            "id": envelope.id,
            "target": target,
            "from": self._sender(envelope),
            "path": file.path,
            "source": self.store.source_of(file.machine),
        }
        name = "".join(c if c.isalnum() or c in "._-" else "_" for c in f"{envelope.id}--{target}")
        (held / f"{name}.json").write_text(
            json.dumps(record, sort_keys=True) + "\n", encoding="utf-8"
        )

    def _machine_command(self, file: InboxFile, envelope: Envelope) -> str:
        sender = self._sender(envelope)
        if self._hold(MACHINE_TARGET, sender):
            self._write_held(envelope, MACHINE_TARGET, file)
            self.ledger.append(
                [self._record(file, envelope.id, OUTCOME_HELD, held=[MACHINE_TARGET])]
            )
            return OUTCOME_HELD
        handler = self.ports.commands
        with self.ledger.locked():
            if envelope.id in self.ledger.read().done_ids:
                return ""
            if handler is None:
                self.ledger.append([self._record(file, envelope.id, OUTCOME_UNSUPPORTED_COMMAND)])
                return OUTCOME_UNSUPPORTED_COMMAND
            self.ledger.append([self._record(file, envelope.id, OUTCOME_SESSION_ATTEMPTED)])
            result = handler.apply(envelope)
            outcome = f"session-{result.outcome}"
            self.ledger.append(
                [
                    self._record(
                        file,
                        envelope.id,
                        outcome,
                        exit_status=result.exit_status,
                        output=result.output,
                    )
                ]
            )
            return outcome

    def _deliver(
        self,
        file: InboxFile,
        envelope: Envelope,
        view: LedgerView,
        layers: list[DeliveryLayer],
        report: PollReport,
    ) -> str:
        sessions = self.ports.need("sessions")
        result = match_recipients(
            envelope.to,
            machine=self.host,
            live=sessions.live,
            registered=list(sessions.registered()),
        )
        if not result.for_this_machine:
            self.ledger.append([self._record(file, envelope.id, OUTCOME_NOT_FOR_MACHINE)])
            return OUTCOME_NOT_FOR_MACHINE
        sender = self._sender(envelope)
        already = view.reached.get(envelope.id, set())
        targets, held = {}, []
        for slug, message_class in result.classes().items():
            if slug in already:
                continue
            if self._hold(slug, sender):
                held.append(slug)
                self._write_held(envelope, slug, file)
            else:
                targets[slug] = message_class
        layer_outcomes: dict[str, dict[str, str]] = {}
        for slug, message_class in targets.items():
            notice = Notice(
                message_id=envelope.id,
                slug=slug,
                sender=sender,
                subject=envelope.re,
                message_class=message_class,
                location=f"{self.store.source_of(file.machine)}:{file.path}",
                at=iso(self.now()),
            )
            layer_outcomes[slug] = {layer.name: layer.deliver(notice) for layer in layers}
            report.delivered.append((envelope.id, slug))
        pending = [slug for slug in result.pending if slug not in already]
        if result.broadcast is None and MACHINE_TARGET not in already:
            pending.append(MACHINE_TARGET)
        expired: list[str] = []
        first = _parse_at(view.first_at.get(envelope.id)) or self.now()
        if pending and (self.now() - first).total_seconds() > self.config.pending_ttl_s:
            expired, pending = pending, []
        if envelope.id in view.outcomes and not (targets or held or expired):
            return OUTCOME_PENDING
        if targets:
            outcome = OUTCOME_WRITTEN
        elif held:
            outcome = OUTCOME_HELD
        elif expired:
            outcome = OUTCOME_EXPIRED
        else:
            outcome = OUTCOME_PENDING if pending else OUTCOME_WRITTEN
        self.ledger.append(
            [
                self._record(
                    file,
                    envelope.id,
                    outcome,
                    targets=sorted(targets),
                    classes=targets,
                    held=held,
                    expired=expired,
                    pending=bool(pending),
                    pending_targets=pending,
                    layers=layer_outcomes,
                    reason=result.reason or report.delivery_reason,
                )
            ]
        )
        return outcome

    def _write_status(self, report: PollReport) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        at = iso(self.now())
        status = {
            "remote": report.remote,
            "at": at,
            "last_fetch_at": at if report.remote == "ok" else last_fetch_at(self.state_dir),
            "host": self.host,
            "delivered": len(report.delivered),
            "resent": report.resent,
            "outcomes": report.outcomes,
            "delivery_reason": report.delivery_reason,
        }
        path = self.state_dir / STATUS_NAME
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)


def last_fetch_at(state_dir: Path) -> str:
    """When this host's watcher last fetched the remote, from its status file; "" if unknown."""
    try:
        status = json.loads((state_dir / STATUS_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    return str(status.get("last_fetch_at") or "") if isinstance(status, dict) else ""


def _parse_at(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    try:
        return dt.datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.UTC)
    except ValueError:
        return None
