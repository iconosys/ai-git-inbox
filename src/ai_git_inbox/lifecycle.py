"""The read, take and confirm flow, and the status and inbox views, over any `MessageStore`.

Each verb checks every step before it writes: a refusal raises :class:`StepRefused` naming the
step, and no receipt is written for it, except `confirm`, which records `confirm-refused` when
the task store disagrees with the taker.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ai_git_inbox import state as rs
from ai_git_inbox.address import WILDCARD, Address
from ai_git_inbox.ports import MessageStore, NotFound, PortMissing, Ports, StoredMessage
from ai_git_inbox.store import addressed_to

STEP_TIP = "tip"
STEP_RECIPIENT = "recipient"
STEP_READ = "read"
STEP_SENDER = "sender"
STEP_RECEIPT = "receipt"
STEP_ACTION_PROVIDER = "action-provider"


class StepRefused(Exception):
    def __init__(self, step: str, detail: str = "") -> None:
        self.step = step
        self.detail = detail
        super().__init__(f"{step}: {detail}" if detail else step)


@dataclass(frozen=True)
class Row:
    recipient: str
    state: str
    events: dict[str, str] = field(default_factory=dict)

    def as_record(self) -> dict[str, Any]:
        return {"recipient": self.recipient, "state": self.state, "events": self.events}


def _locate(store: MessageStore, message_id: str) -> StoredMessage:
    try:
        return store.get(message_id)
    except NotFound as exc:
        raise StepRefused(STEP_TIP, f"{message_id} is on no fetched inbox ref") from exc


def _sender_machine(stored: StoredMessage) -> str | None:
    sender = stored.envelope.from_
    return sender.machine if sender is not None else None


def folded_view(store: MessageStore, stored: StoredMessage, recipient: str) -> rs.RecipientView:
    folded = rs.fold(
        store.receipts(stored.envelope.id),
        addressed=[recipient],
        sender_machine=_sender_machine(stored),
    )
    return folded.views[(rs.RUNG_GIT_INBOX, recipient)]


def _write(store: MessageStore, message_id: str, recipient: str, event: str, evidence: dict) -> str:
    if not store.capabilities().receipts:
        raise StepRefused(STEP_RECEIPT, f"store {store.name!r} keeps no receipts")
    outcome = store.put_receipt(message_id, recipient, event, {"evidence": evidence})
    if not outcome.written:
        raise StepRefused(STEP_RECEIPT, outcome.reason or "the store did not confirm the receipt")
    return outcome.location


def mark_read(store: MessageStore, message_id: str, me: Address) -> tuple[StoredMessage, str]:
    """The message, and the receipt it wrote ("" when it was already read or later)."""
    stored = _locate(store, message_id)
    if not addressed_to(stored.envelope.to, me):
        raise StepRefused(STEP_RECIPIENT, f"{message_id} is not addressed to {me}")
    view = folded_view(store, stored, str(me))
    if view.state not in (rs.NONE, rs.DELIVERED_PENDING):
        return stored, ""
    return stored, _write(store, message_id, str(me), rs.EVENT_READ, {"via": "read"})


def take(store: MessageStore, message_id: str, me: Address, ports: Ports) -> str:
    stored = _locate(store, message_id)
    envelope = stored.envelope
    if not addressed_to(envelope.to, me):
        raise StepRefused(STEP_RECIPIENT, f"{message_id} is not addressed to {me}")
    view = folded_view(store, stored, str(me))
    if view.state in (rs.NONE, rs.DELIVERED_PENDING):
        raise StepRefused(STEP_READ, f"{me} has no read receipt for {message_id}")
    if not envelope.actions:
        raise StepRefused(rs.REFUSED_NO_ACTIONS, f"{message_id} carries no ACTIONS")
    step = rs.step(view.state, rs.TAKE, has_actions=True, checks_pass=True)
    if not step.ok:
        raise StepRefused(step.refused)
    try:
        provider = ports.need("actions")
    except PortMissing as exc:
        raise StepRefused(STEP_ACTION_PROVIDER, str(exc)) from exc
    for action in envelope.actions:
        failed = provider.take(action, str(me))
        if failed:
            raise StepRefused(failed, str(action))
    evidence = ports.evidence
    if evidence is not None and (failed := evidence.prove(envelope, str(me))):
        raise StepRefused(failed)
    return _write(
        store,
        message_id,
        str(me),
        rs.EVENT_TAKEN,
        {"actions": [str(action) for action in envelope.actions]},
    )


@dataclass(frozen=True)
class ConfirmOutcome:
    recipient: str
    event: str
    field: str = ""
    location: str = ""


def confirm(
    store: MessageStore, message_id: str, me: Address, ports: Ports
) -> list[ConfirmOutcome]:
    stored = _locate(store, message_id)
    envelope = stored.envelope
    if envelope.from_ != me:
        raise StepRefused(STEP_SENDER, f"{message_id} was sent by {envelope.from_}, not {me}")
    folded = rs.fold(store.receipts(message_id), sender_machine=_sender_machine(stored))
    takers = [v.recipient for v in folded.rung(rs.RUNG_GIT_INBOX).values() if v.state == rs.TAKEN]
    if not takers:
        raise StepRefused(rs.REFUSED_NOT_TAKEN, f"no recipient has taken {message_id}")
    try:
        provider = ports.need("actions")
    except PortMissing as exc:
        raise StepRefused(STEP_ACTION_PROVIDER, str(exc)) from exc
    outcomes = []
    for taker in takers:
        disagreement = ""
        for action in envelope.actions:
            if disagreed := provider.verify(action, taker):
                disagreement = f"{action}:{disagreed}"
                break
        event = rs.EVENT_CONFIRM_REFUSED if disagreement else rs.EVENT_CONFIRMED
        evidence = {"field": disagreement} if disagreement else {}
        location = _write(store, message_id, taker, event, evidence)
        outcomes.append(ConfirmOutcome(taker, event, disagreement, location))
    return outcomes


def status(store: MessageStore, message_id: str) -> tuple[StoredMessage, list[Row]]:
    stored = _locate(store, message_id)
    named = [str(a) for a in stored.envelope.to if WILDCARD not in (a.slug, a.machine)]
    folded = rs.fold(
        store.receipts(message_id), addressed=named, sender_machine=_sender_machine(stored)
    )
    rows = [
        Row(recipient=view.recipient, state=view.label, events=dict(view.events))
        for view in folded.rung(rs.RUNG_GIT_INBOX).values()
    ]
    return stored, sorted(rows, key=lambda r: r.recipient)


def inbox(store: MessageStore, me: Address) -> list[tuple[StoredMessage, str]]:
    messages, _cursor = store.list(me)
    rows = []
    for stored in messages:
        rows.append((stored, folded_view(store, stored, str(me)).label))
    return rows
