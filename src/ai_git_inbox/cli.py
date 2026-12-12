"""ai-git-inbox: send, read and track messages between AI sessions, carried by git refs.

Exit codes: 0 done (a send that is queued for the drain also exits 0 with `"state": "queued"`);
1 a git or store step failed, or a send is neither landed nor queued; 2 usage; 5 refused before
any write (bad address, unknown machine, unresolved sender, oversize, secret shape, no store for
the rung); 6 an action check refused the send before any write; 7 a lifecycle verb refused at a
named step.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_git_inbox import __version__, daemon, defaults, lifecycle
from ai_git_inbox import config as config_mod
from ai_git_inbox.address import WILDCARD, Address, AddressError, format_addresses, parse_addresses
from ai_git_inbox.config import Config
from ai_git_inbox.core import Core
from ai_git_inbox.envelope import (
    ACTIONS_NOTE_ASSIGNED_ALLOWED,
    EnvelopeError,
    SendRefused,
    build_message,
    match_recipients,
    parse_action,
    parse_envelope,
    read_deny_literals,
)
from ai_git_inbox.ports import STATE_SENT, STATE_UNSENT, Ports, StoreReadError
from ai_git_inbox.store import GitStore
from ai_git_inbox.watch import LedgerUnreadable, Watcher

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_REFUSED = 5
EXIT_ACTION_REFUSED = 6
EXIT_STEP_REFUSED = 7

VERBS = (
    "send",
    "parse",
    "match",
    "inbox",
    "status",
    "read",
    "take",
    "confirm",
    "watch",
    "register",
    "notices",
)


@dataclass
class App:
    repo: Path
    env: Mapping[str, str]
    config: Config
    ports: Ports
    store: GitStore
    core: Core

    def me(self) -> Address | None:
        host = self.ports.need("host").host()
        slug = self.ports.need("sessions").current()
        return Address(slug, host) if host and slug else None


def _toplevel(start: Path) -> Path:
    found = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=start,
        capture_output=True,
        text=True,
        check=False,
    )
    return Path(found.stdout.strip()) if found.returncode == 0 else start


def build_app(repo: Path, env: Mapping[str, str]) -> App:
    cfg = config_mod.load(repo, env=env)
    ports = defaults.default_ports(cfg, env)
    store = GitStore(repo=repo, config=cfg)
    core = Core(
        stores={store.name: store}, state_dir=cfg.state_path, put_timeout_s=float(cfg.put_timeout_s)
    )
    return App(repo=repo, env=env, config=cfg, ports=ports, store=store, core=core)


def _emit(
    args: argparse.Namespace, record: dict[str, Any], line: str, *, error: bool = False
) -> None:
    if args.json:
        print(json.dumps(record, sort_keys=True))
    else:
        print(line, file=sys.stderr if error else sys.stdout)


def _refuse(args: argparse.Namespace, reason: str, detail: str, code: int = EXIT_REFUSED) -> int:
    _emit(
        args,
        {"state": "refused", "reason": reason, "detail": detail},
        f"ai-git-inbox: refused ({reason}): {detail}",
        error=True,
    )
    return code


def _step_refused(args: argparse.Namespace, verb: str, exc: lifecycle.StepRefused) -> int:
    return _refuse(args, exc.step, f"{verb} refused at {exc.step}: {exc.detail}", EXIT_STEP_REFUSED)


def _me_or_refuse(app: App, args: argparse.Namespace) -> Address | int:
    me = app.me()
    if me is None:
        return _refuse(
            args,
            "sender-unresolved",
            "set this host's id (`host` in ai-git-inbox.toml or AI_GIT_INBOX_HOST) and this "
            f"session's name ({defaults.SESSION_ENV})",
        )
    return me


def _body(args: argparse.Namespace) -> str:
    if args.body_file:
        return Path(args.body_file).read_text(encoding="utf-8")
    return args.body


def send_command(app: App, args: argparse.Namespace) -> int:
    try:
        to = parse_addresses(",".join(args.to))
    except AddressError as exc:
        return _refuse(args, "bad-address", str(exc))
    if not args.allow_unknown_machine:
        unknown = sorted(
            {a.machine for a in to if a.machine != WILDCARD} - set(app.config.machines)
        )
        if unknown:
            return _refuse(
                args, "unknown-machine", f"{', '.join(unknown)} (pass --allow-unknown-machine)"
            )
    me = _me_or_refuse(app, args)
    if isinstance(me, int):
        return me
    try:
        actions = tuple(parse_action(entry) for entry in args.action)
    except EnvelopeError as exc:
        return _refuse(args, "malformed-action", str(exc))
    actions_note = ""
    if actions:
        provider = app.ports.actions
        if provider is None:
            return _refuse(
                args,
                "no-action-provider",
                "a message with actions needs an ActionProvider adapter",
                EXIT_ACTION_REFUSED,
            )
        for check in provider.check(actions, allow_assigned=args.allow_assigned):
            if check.failure:
                detail = f"{check.failure}: {check.action}" + (
                    f" ({check.detail})" if check.detail else ""
                )
                return _refuse(args, check.failure, detail, EXIT_ACTION_REFUSED)
        actions_note = ACTIONS_NOTE_ASSIGNED_ALLOWED if args.allow_assigned else ""
    try:
        deny = read_deny_literals(Path(args.deny_pattern_file)) if args.deny_pattern_file else ()
        message = build_message(
            sender=me,
            to=to,
            re=args.re,
            body=_body(args),
            max_bytes=app.config.max_bytes,
            deny_literals=deny,
            message_id=args.id,
            actions=actions,
            actions_note=actions_note,
            layout=app.config.layout,
        )
        rung, _store = app.core.check(message)
    except SendRefused as exc:
        return _refuse(args, exc.reason, exc.detail or exc.reason)
    if args.dry_run:
        record = {"state": "dry-run", "id": message.envelope.id, "path": message.path, "rung": rung}
        _emit(
            args,
            {**record, "text": message.text},
            f"dry-run {message.envelope.id} -> "
            f"{format_addresses(to)}; path {message.path}\n\n{message.text}",
        )
        return EXIT_OK
    result = app.core.send(message)
    outcome = result.outcome
    record = {
        "state": result.state,
        "sent": result.state == STATE_SENT,
        "id": message.envelope.id,
        "rung": result.rung,
        "path": outcome.location if outcome else message.path,
        "ref": outcome.route if outcome else "",
        "commit": outcome.confirmation if outcome else "",
        "reason": result.reason,
        "verify": outcome.verify if outcome else "",
    }
    if result.state == STATE_SENT:
        _emit(
            args,
            record,
            f"sent {message.envelope.id} -> {format_addresses(to)}; verify: {record['verify']}",
        )
        return EXIT_OK
    if result.state == STATE_UNSENT:
        _emit(
            args,
            record,
            f"ai-git-inbox: unsent {message.envelope.id}: {result.reason}; not "
            "queued, so nothing will resend it",
            error=True,
        )
        return EXIT_FAILED
    ref = f"{app.config.inbox_ref_prefix}{me.machine}"
    _emit(
        args,
        {**record, "ref": record["ref"] or ref},
        f"ai-git-inbox: queued "
        f"{message.envelope.id} on {ref}: {result.reason}; `watch` resends it, do not re-send",
        error=True,
    )
    return EXIT_OK


def _envelope_record(envelope: Any) -> dict[str, Any]:
    return {
        "id": envelope.id,
        "from": str(envelope.from_) if envelope.from_ else None,
        "to": [str(a) for a in envelope.to],
        "sent": envelope.sent,
        "re": envelope.re,
        "path": envelope.path,
        "source": envelope.source,
        "addressing": envelope.addressing,
        "actions": [str(a) for a in envelope.actions],
    }


def parse_command(app: App, args: argparse.Namespace) -> int:
    failed = False
    records = []
    if args.files:
        for name in args.files:
            try:
                text = Path(name).read_text(encoding="utf-8")
                envelope = parse_envelope(
                    text, path=name, source="file", max_bytes=None, layout=app.config.layout
                )
                records.append(_envelope_record(envelope))
            except (OSError, EnvelopeError) as exc:
                failed = True
                records.append({"path": name, "error": str(exc)})
    else:
        app.store.fetch()
        for file in app.store.files():
            text = app.store.blob_text(file.blob) or ""
            try:
                envelope = parse_envelope(
                    text,
                    path=file.path,
                    source=app.store.source_of(file.machine),
                    max_bytes=None,
                    layout=app.config.layout,
                )
                records.append(_envelope_record(envelope))
            except EnvelopeError as exc:
                records.append({"path": file.path, "error": str(exc)})
    for record in records:
        if args.json:
            print(json.dumps(record, sort_keys=True))
        elif "error" in record:
            print(f"{record['path']}: {record['error']}", file=sys.stderr)
        else:
            print(f"{record['id']}  {record['from']} -> {', '.join(record['to'])}  {record['re']}")
    return EXIT_FAILED if failed else EXIT_OK


def match_command(app: App, args: argparse.Namespace) -> int:
    try:
        to = parse_addresses(",".join(args.to))
    except AddressError as exc:
        return _refuse(args, "bad-address", str(exc))
    machine = args.machine or app.config.host
    live = [s for s in (args.live or "").split(",") if s]
    registered = [s for s in (args.registered or "").split(",") if s]
    result = match_recipients(to, machine=machine, live=lambda: live, registered=registered)
    record = {
        "for_this_machine": result.for_this_machine,
        "classes": result.classes(),
        "pending": list(result.pending),
        "reason": result.reason,
    }
    line = ", ".join(f"{slug}={kind}" for slug, kind in result.classes().items()) or "(none)"
    if result.pending:
        line += f"; pending {', '.join(result.pending)}"
    if result.reason:
        line += f"; {result.reason}"
    _emit(args, record, line)
    return EXIT_OK


def inbox_command(app: App, args: argparse.Namespace) -> int:
    me = _me_or_refuse(app, args)
    if isinstance(me, int):
        return me
    rows = lifecycle.inbox(app.store, me)
    if app.store.fetch_reason:
        print(
            f"ai-git-inbox: remote unreachable ({app.store.fetch_reason}); listing the last "
            "fetched tips",
            file=sys.stderr,
        )
    for stored, state in rows:
        envelope = stored.envelope
        record = {**_envelope_record(envelope), "state": state}
        _emit(args, record, f"{state:<12} {envelope.id}  from {envelope.from_}  {envelope.re}")
    if not rows and not args.json:
        print(f"no messages for {me}")
    return EXIT_OK


def status_command(app: App, args: argparse.Namespace) -> int:
    try:
        stored, rows = lifecycle.status(app.store, args.message_id)
    except lifecycle.StepRefused as exc:
        return _step_refused(args, "status", exc)
    if args.json:
        print(json.dumps({"id": args.message_id, "recipients": [r.as_record() for r in rows]}))
    else:
        print(f"{args.message_id}  {stored.envelope.re}")
        for row in rows:
            print(f"  {row.recipient:<40} {row.state}")
    return EXIT_OK


def read_command(app: App, args: argparse.Namespace) -> int:
    me = _me_or_refuse(app, args)
    if isinstance(me, int):
        return me
    code = EXIT_OK
    for message_id in args.message_ids:
        try:
            stored, receipt = lifecycle.mark_read(app.store, message_id, me)
        except lifecycle.StepRefused as exc:
            code = _step_refused(args, "read", exc)
            continue
        defaults.clear_notice(app.config.state_path, me.slug, message_id)
        text = stored.envelope.body
        record = {**_envelope_record(stored.envelope), "body": text, "receipt": receipt}
        _emit(
            args,
            record,
            f"--- {message_id} from {stored.envelope.from_}: "
            f"{stored.envelope.re}\n{text}" + ("" if receipt else "(already read)"),
        )
    return code


def take_command(app: App, args: argparse.Namespace) -> int:
    me = _me_or_refuse(app, args)
    if isinstance(me, int):
        return me
    try:
        location = lifecycle.take(app.store, args.message_id, me, app.ports)
    except lifecycle.StepRefused as exc:
        return _step_refused(args, "take", exc)
    _emit(
        args,
        {"state": "taken", "id": args.message_id, "receipt": location},
        f"taken {args.message_id}; the sender confirms with `ai-git-inbox confirm "
        f"{args.message_id}`",
    )
    return EXIT_OK


def confirm_command(app: App, args: argparse.Namespace) -> int:
    me = _me_or_refuse(app, args)
    if isinstance(me, int):
        return me
    try:
        outcomes = lifecycle.confirm(app.store, args.message_id, me, app.ports)
    except lifecycle.StepRefused as exc:
        return _step_refused(args, "confirm", exc)
    refused = [o for o in outcomes if o.field]
    for outcome in outcomes:
        _emit(
            args,
            {"recipient": outcome.recipient, "event": outcome.event, "field": outcome.field},
            f"{outcome.event} {outcome.recipient}"
            + (f" ({outcome.field})" if outcome.field else ""),
        )
    return EXIT_STEP_REFUSED if refused else EXIT_OK


def watch_command(app: App, args: argparse.Namespace) -> int:
    watcher = Watcher(store=app.store, config=app.config, ports=app.ports, drain=app.core.drain)
    if not app.config.host:
        return _refuse(
            args, "host-unresolved", "set `host` in ai-git-inbox.toml or AI_GIT_INBOX_HOST"
        )

    def report(poll: Any) -> None:
        _emit(
            args,
            {
                "remote": poll.remote,
                "delivered": poll.delivered,
                "resent": poll.resent,
                "outcomes": poll.outcomes,
            },
            f"remote: {poll.remote}; delivered {len(poll.delivered)}"
            + (f"; resent {', '.join(poll.resent)}" if poll.resent else "")
            + (f"; {poll.delivery_reason}" if poll.delivery_reason else ""),
        )

    interval = args.interval if args.interval else app.config.poll_s
    daemon.run(
        watcher,
        interval_s=max(interval, 0.0),
        max_polls=1 if args.once else args.polls,
        on_poll=report,
    )
    return EXIT_OK


def register_command(app: App, args: argparse.Namespace) -> int:
    slug = args.name or app.ports.need("sessions").current()
    if not slug:
        return _refuse(args, "session-unresolved", f"pass --name or set {defaults.SESSION_ENV}")
    directory = defaults.FileSessionDirectory(app.config.state_path, app.env)
    try:
        path = directory.register(slug, client=args.client, pid=args.pid)
    except ValueError as exc:
        return _refuse(args, "bad-session-name", str(exc))
    _emit(args, {"slug": slug, "path": str(path)}, f"registered {slug}@{app.config.host or '?'}")
    return EXIT_OK


def notices_command(app: App, args: argparse.Namespace) -> int:
    slug = args.session or app.ports.need("sessions").current()
    if not slug:
        return EXIT_OK
    notices = defaults.pending_notices(app.config.state_path, slug)
    if args.json:
        print(json.dumps(notices))
    elif notices:
        print(f"ai-git-inbox: {len(notices)} message(s) for {slug}:")
        for notice in notices:
            print(
                f"- {notice['id']} from {notice['from']}: {notice['re']} "
                f"(read it: ai-git-inbox read {notice['id']})"
            )
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-git-inbox", description=__doc__.split("\n")[0])
    parser.add_argument("--version", action="version", version=f"ai-git-inbox {__version__}")
    parser.add_argument("--repo", type=Path, default=None, help="the git checkout (default: cwd)")
    sub = parser.add_subparsers(dest="verb", required=True, metavar="{" + ",".join(VERBS) + "}")

    def verb(name: str, help_text: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=help_text)
        p.add_argument("--json", action="store_true")
        return p

    p = verb("send", "send a message")
    p.add_argument("--to", action="append", required=True)
    p.add_argument("--re", required=True)
    body = p.add_mutually_exclusive_group(required=True)
    body.add_argument("--body")
    body.add_argument("--body-file")
    p.add_argument("--action", action="append", default=[])
    p.add_argument("--allow-assigned", action="store_true")
    p.add_argument("--id")
    p.add_argument("--deny-pattern-file")
    p.add_argument("--allow-unknown-machine", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    p = verb("parse", "parse message files, or every message on the fetched inbox refs")
    p.add_argument("files", nargs="*")

    p = verb("match", "show which sessions an address list reaches on a machine")
    p.add_argument("--to", action="append", required=True)
    p.add_argument("--machine")
    p.add_argument("--live")
    p.add_argument("--registered")

    verb("inbox", "list the messages addressed to this session")

    p = verb("status", "show each recipient's state for one message")
    p.add_argument("message_id")

    p = verb("read", "print messages and record that this session read them")
    p.add_argument("message_ids", nargs="+")

    p = verb("take", "take a message's actions after reading it")
    p.add_argument("message_id")

    p = verb("confirm", "as the sender, confirm a recipient's take")
    p.add_argument("message_id")

    p = verb("watch", "run the watcher: fetch, match and write notices")
    p.add_argument("--once", action="store_true")
    p.add_argument("--polls", type=int, default=None)
    p.add_argument("--interval", type=float, default=None)

    p = verb("register", "register this session so the watcher can deliver to it")
    p.add_argument("--name")
    p.add_argument("--client", default="")
    p.add_argument("--pid", type=int, default=None)

    p = verb("notices", "print this session's undelivered notices (the plugin hook runs this)")
    p.add_argument("--session")
    return parser


HANDLERS = {
    "send": send_command,
    "parse": parse_command,
    "match": match_command,
    "inbox": inbox_command,
    "status": status_command,
    "read": read_command,
    "take": take_command,
    "confirm": confirm_command,
    "watch": watch_command,
    "register": register_command,
    "notices": notices_command,
}


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0) if exc.code in (0, None) else EXIT_USAGE
    env = os.environ if env is None else env
    repo = _toplevel(args.repo or Path.cwd())
    try:
        app = build_app(repo, env)
    except (config_mod.ConfigError, ValueError, ImportError, AttributeError) as exc:
        print(f"ai-git-inbox: {exc}", file=sys.stderr)
        return EXIT_FAILED
    try:
        return HANDLERS[args.verb](app, args)
    except StoreReadError as exc:
        print(f"ai-git-inbox: store read failed: {exc}", file=sys.stderr)
        return EXIT_FAILED
    except LedgerUnreadable as exc:
        print(f"ai-git-inbox: {exc}; the watcher stopped", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
