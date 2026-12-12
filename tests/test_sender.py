"""The plumbing sender against a local bare remote."""

from __future__ import annotations

import datetime as dt
import hashlib
from pathlib import Path

from conftest import git

from ai_git_inbox import envelope as env
from ai_git_inbox.address import Address
from ai_git_inbox.gitrun import GitResult, run_git
from ai_git_inbox.sender import InboxSender

ALPHA = Address("example-alpha", "example-host-a")
BETA = Address("example-beta", "example-host-b")
NOW = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=dt.UTC)
REF = "refs/heads/ai-git-inbox/example-host-a"


def _message(body: str = "hello", now: dt.datetime = NOW, **kwargs) -> env.Message:
    return env.build_message(sender=ALPHA, to=(BETA,), re="hi", body=body, now=now, **kwargs)


def _sender(repo: Path, **kwargs) -> InboxSender:
    kwargs.setdefault("retention_days", None)
    return InboxSender(repo=repo, machine=ALPHA.machine, sleep=lambda _s: None, **kwargs)


def _snapshot(repo: Path) -> tuple[str, bytes, str]:
    index = (repo / ".git" / "index").read_bytes()
    return (
        git(repo, "rev-parse", "HEAD"),
        hashlib.sha256(index).digest(),
        git(repo, "status", "--porcelain"),
    )


def test_given_a_message_when_sent_then_it_lands_on_the_host_ref_and_the_checkout_is_untouched(
    clone_a, remote
):
    before = _snapshot(clone_a)
    outcome = _sender(clone_a, trailers=("Reviewed-by: nobody",)).send(_message())
    assert outcome.sent and outcome.ref == REF
    assert _snapshot(clone_a) == before
    assert git(remote, "rev-parse", REF) == outcome.commit
    assert git(remote, "log", "-1", "--format=%B", REF).splitlines() == [
        f"ai-git-inbox: {outcome.id}",
        "",
        "Reviewed-by: nobody",
    ]
    assert git(remote, "show", f"{REF}:{outcome.path}") == _message().text.rstrip("\n")
    assert outcome.verify == f"git show origin/ai-git-inbox/example-host-a:{outcome.path}"


def test_given_a_file_past_retention_when_a_send_runs_then_the_tip_drops_it_and_the_parent_keeps_it(
    clone_a, remote
):
    old = _message(body="old", now=NOW - dt.timedelta(days=40))
    _sender(clone_a).send(old, now=NOW - dt.timedelta(days=40))
    outcome = _sender(clone_a, retention_days=30).send(_message(), now=NOW)
    assert outcome.dropped == (old.path,)
    tip_files = git(remote, "ls-tree", "-r", "--name-only", REF).splitlines()
    parent_files = git(remote, "ls-tree", "-r", "--name-only", f"{REF}~1").splitlines()
    assert old.path not in tip_files and old.path in parent_files


def test_given_the_same_id_sent_twice_when_the_second_lands_then_no_second_copy_is_written(
    clone_a, remote
):
    first = _sender(clone_a).send(_message(message_id="fixed-1"))
    second = _sender(clone_a).send(
        _message(message_id="fixed-1", now=NOW + dt.timedelta(minutes=5))
    )
    assert second.sent and second.path == first.path
    assert len(git(remote, "ls-tree", "-r", "--name-only", REF).splitlines()) == 1


def test_given_a_rival_push_races_the_first_attempt_when_sent_then_it_refetches_and_lands_both(
    clone_a, clone_b, remote
):
    rival = _message(body="rival", now=NOW - dt.timedelta(minutes=1))
    raced = {"done": False}

    def racing(args, repo, stdin=None, *, timeout_s=None):
        if args[0] == "push" and not raced["done"]:
            raced["done"] = True
            assert _sender(clone_b).send(rival).sent
        return run_git(args, repo, stdin, timeout_s=timeout_s)

    outcome = _sender(clone_a, runner=racing).send(_message())
    assert outcome.sent
    files = git(remote, "ls-tree", "-r", "--name-only", REF).splitlines()
    assert {rival.path, outcome.path} <= set(files)


REJECTED = GitResult(
    rc=1,
    err=f" ! [rejected]        abc -> {REF} (non-fast-forward)\nerror: failed to push some refs\n",
)


def test_given_every_push_is_rejected_when_the_budget_is_spent_then_it_is_unsent_and_absent(
    clone_a, remote
):
    def rejecting(args, repo, stdin=None, *, timeout_s=None):
        return REJECTED if args[0] == "push" else run_git(args, repo, stdin, timeout_s=timeout_s)

    outcome = _sender(clone_a, runner=rejecting, push_attempts=3).send(_message())
    assert not outcome.sent
    assert outcome.reason.startswith("push-rejected-non-fast-forward after 3 attempts on " + REF)
    assert git(remote, "for-each-ref", REF) == ""


def test_given_a_push_that_landed_but_reported_failure_when_sent_then_it_is_sent_with_that_commit(
    clone_a, remote
):
    def lying(args, repo, stdin=None, *, timeout_s=None):
        result = run_git(args, repo, stdin, timeout_s=timeout_s)
        if args[0] == "push":
            return GitResult(rc=128, err="fatal: the remote end hung up unexpectedly\n")
        return result

    outcome = _sender(clone_a, runner=lying).send(_message())
    assert outcome.sent
    assert outcome.commit == git(remote, "rev-parse", REF)


def test_given_an_unreachable_remote_when_sent_then_it_is_unsent_naming_the_reason(
    tmp_path, clone_a
):
    git(clone_a, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    outcome = _sender(clone_a).send(_message())
    assert not outcome.sent and outcome.reason.startswith("remote-unreachable")


def test_given_a_rival_lands_the_files_during_a_rejection_when_retried_then_it_names_its_commit(
    clone_a, clone_b, remote
):
    path = ".ai-git-inbox/_receipts/2026-01-02/m/example-alpha@example-host-a.read.json"
    raced, logged = {"done": False}, []

    def racing(args, repo, stdin=None, **kwargs):
        if args[0] == "push" and not raced["done"]:
            raced["done"] = True
            assert _sender(clone_b).commit_files({path: "{}\n"}, subject="rival").sent
            assert _sender(clone_b).send(_message(body="after")).sent
        return run_git(args, repo, stdin, **kwargs)

    outcome = _sender(clone_a, runner=racing, log=logged.append).commit_files(
        {path: "{}\n"}, subject="mine"
    )
    landed = git(remote, "log", "-1", "--format=%H", REF, "--", path)
    assert outcome.sent and outcome.path == path
    assert outcome.commit == landed != git(remote, "rev-parse", REF)
    assert any(line.startswith("send: ") and "but already on" in line for line in logged)


def test_given_zero_retention_days_when_a_send_runs_then_every_dated_file_before_now_is_dropped(
    clone_a, remote
):
    old = _message(body="old", now=NOW - dt.timedelta(days=1))
    _sender(clone_a).send(old, now=NOW - dt.timedelta(days=1))
    outcome = _sender(clone_a, retention_days=0).send(_message(), now=NOW)
    assert outcome.dropped == (old.path,)
