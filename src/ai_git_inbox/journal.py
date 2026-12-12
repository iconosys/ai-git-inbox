"""Small JSONL files under the state dir, read and rewritten under one flock.

Two spools use it: `send-pending.jsonl` (a send journaled before its first write, removed once
the store confirms it) and `receipts-pending.jsonl` (receipts a failed push left behind). The
lock is held to read and to rewrite, never across a push. A rewrite is atomic (temp + rename).
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SEND_PENDING = "send-pending.jsonl"
RECEIPTS_PENDING = "receipts-pending.jsonl"
DELIVERED = "delivered.jsonl"
DEFAULT_LOCK_TIMEOUT_S = 10.0
_LOCK_POLL_S = 0.05


class LockBusy(OSError):
    """The spool's lock stayed held past the wait."""


@dataclass
class Spool:
    path: Path

    @contextlib.contextmanager
    def locked(self, wait_s: float | None = None) -> Iterator[None]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if os.name == "nt":
            yield
            return
        import fcntl

        lock_path = self.path.with_name(self.path.name + ".lock")
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        deadline = time.monotonic() + (DEFAULT_LOCK_TIMEOUT_S if wait_s is None else wait_s)
        try:
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise LockBusy(f"{lock_path} is held") from None
                    time.sleep(_LOCK_POLL_S)
            yield
        finally:
            os.close(fd)

    def load(self) -> list[dict[str, Any]]:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return []
        records = []
        for line in text.splitlines():
            with contextlib.suppress(ValueError):
                record = json.loads(line)
                if isinstance(record, dict):
                    records.append(record)
        return records

    def save(self, records: Iterable[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                for record in records:
                    handle.write(json.dumps(record, sort_keys=True) + "\n")
            os.replace(tmp, self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise

    def append(self, records: Iterable[dict[str, Any]]) -> None:
        """Append whole lines; a reader never sees a partial record of an earlier append."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = "".join(json.dumps(r, sort_keys=True) + "\n" for r in records)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())


def send_queue(state_dir: Path) -> Spool:
    return Spool(state_dir / SEND_PENDING)


def queue_send(state_dir: Path, *, message_id: str, path: str, text: str, at: str) -> None:
    spool = send_queue(state_dir)
    with spool.locked():
        kept = [r for r in spool.load() if r.get("id") != message_id]
        spool.save([*kept, {"id": message_id, "path": path, "text": text, "queued_at": at}])


def unqueue_send(state_dir: Path, ids: set[str]) -> None:
    spool = send_queue(state_dir)
    with spool.locked():
        spool.save(r for r in spool.load() if r.get("id") not in ids)
