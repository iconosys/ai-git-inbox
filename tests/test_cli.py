"""The `ai-git-inbox` verbs through `main`, against clones of a local bare remote."""

from __future__ import annotations

import json
from pathlib import Path

import example_adapters
import pytest
from conftest import git

from ai_git_inbox import cli

HOST_A, HOST_B = "example-host-a", "example-host-b"
BETA = f"example-beta@{HOST_B}"
ADAPTERS = (
    '[adapters]\nactions = "example_adapters:actions"\nevidence = "example_adapters:evidence"\n'
)


@pytest.fixture(autouse=True)
def _reset_adapters():
    example_adapters.BEHAVIOUR.clear()
    example_adapters.TAKEN.clear()


def _env(tmp_path: Path, host: str, session: str | None, **extra: str) -> dict[str, str]:
    env = {
        "AI_GIT_INBOX_HOST": host,
        "AI_GIT_INBOX_STATE_DIR": str(tmp_path / f"state-{host}"),
        "AI_GIT_INBOX_MACHINES": f"{HOST_A},{HOST_B}",
        **extra,
    }
    if session:
        env["AI_GIT_INBOX_SESSION"] = session
    return env


def run(capsys, repo: Path, env: dict[str, str], *argv: str) -> tuple[int, str, str]:
    code = cli.main(["--repo", str(repo), *argv], env=env)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _json(out: str) -> dict:
    return json.loads(out.strip().splitlines()[-1])


def _send(capsys, repo, env, *extra: str, to: str = BETA) -> tuple[int, dict]:
    code, out, err = run(
        capsys, repo, env, "send", "--to", to, "--re", "hi", "--body", "hello", "--json", *extra
    )
    return code, _json(out or err)


def _refs(remote: Path) -> str:
    return git(remote, "for-each-ref", "refs/heads/ai-git-inbox/")


def test_given_no_session_name_when_sending_then_it_exits_5_and_writes_nothing(
    capsys, clone_a, remote, tmp_path
):
    code, record = _send(capsys, clone_a, _env(tmp_path, HOST_A, None))
    assert (code, record["reason"]) == (5, "sender-unresolved")
    assert _refs(remote) == ""


def test_given_an_unknown_machine_when_sending_then_it_exits_5_unless_allowed(
    capsys, clone_a, remote, tmp_path
):
    env = _env(tmp_path, HOST_A, "example-alpha")
    code, record = _send(capsys, clone_a, env, to="example-beta@example-host-z")
    assert (code, record["reason"]) == (5, "unknown-machine")
    assert _refs(remote) == ""
    code, record = _send(
        capsys, clone_a, env, "--allow-unknown-machine", to="example-beta@example-host-z"
    )
    assert (code, record["state"]) == (0, "sent")


def test_given_a_bad_address_when_sending_then_it_exits_5(capsys, clone_a, tmp_path):
    code, record = _send(
        capsys, clone_a, _env(tmp_path, HOST_A, "example-alpha"), to="Not An Address"
    )
    assert (code, record["reason"]) == (5, "bad-address")


def test_given_an_oversize_body_when_sending_then_it_exits_5_naming_both_sizes(
    capsys, clone_a, tmp_path
):
    env = _env(tmp_path, HOST_A, "example-alpha", AI_GIT_INBOX_MAX_BYTES="3")
    code, record = _send(capsys, clone_a, env)
    assert (code, record["reason"]) == (5, "oversize")
    assert "5 bytes" in record["detail"] and "max_bytes is 3" in record["detail"]


def test_given_a_secret_in_the_body_when_sending_then_it_exits_5_without_echoing_it(
    capsys, clone_a, tmp_path
):
    secret = "ghp_" + "z" * 30
    code, out, err = run(
        capsys,
        clone_a,
        _env(tmp_path, HOST_A, "example-alpha"),
        "send",
        "--to",
        BETA,
        "--re",
        "hi",
        "--body",
        secret,
    )
    assert code == 5 and "github-token" in err and secret not in out + err
    assert err.count("secret-shape") == 1


def test_given_dry_run_when_sending_then_no_ref_moves_and_the_file_prints(
    capsys, clone_a, remote, tmp_path
):
    code, out, _ = run(
        capsys,
        clone_a,
        _env(tmp_path, HOST_A, "example-alpha"),
        "send",
        "--to",
        BETA,
        "--re",
        "hi",
        "--body",
        "hello",
        "--dry-run",
    )
    assert code == 0 and "FROM: example-alpha@example-host-a" in out and "\nhello\n" in out
    assert _refs(remote) == ""


def test_given_an_action_and_no_action_provider_when_sending_then_it_exits_6_before_any_write(
    capsys, clone_a, remote, tmp_path
):
    code, record = _send(
        capsys,
        clone_a,
        _env(tmp_path, HOST_A, "example-alpha"),
        "--action",
        "example-task-1@example-repo",
    )
    assert (code, record["reason"]) == (6, "no-action-provider")
    assert _refs(remote) == ""


def test_given_an_assigned_action_when_sending_then_it_exits_6_unless_allowed(
    capsys, clone_a, remote, tmp_path
):
    (clone_a / "ai-git-inbox.toml").write_text(ADAPTERS)
    example_adapters.BEHAVIOUR["check"] = "assigned"
    env = _env(tmp_path, HOST_A, "example-alpha")
    code, record = _send(capsys, clone_a, env, "--action", "example-task-1@example-repo")
    assert (code, record["reason"]) == (6, "assigned")
    assert "example-task-1@example-repo" in record["detail"]
    code, record = _send(
        capsys, clone_a, env, "--action", "example-task-1@example-repo", "--allow-assigned"
    )
    assert code == 0
    shown = git(remote, "show", f"refs/heads/ai-git-inbox/{HOST_A}:{record['path']}")
    assert "ACTIONS-NOTE: assigned-allowed" in shown


def test_given_an_unreachable_remote_when_sending_then_it_is_queued_naming_the_ref(
    capsys, clone_a, tmp_path
):
    git(clone_a, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    code, record = _send(capsys, clone_a, _env(tmp_path, HOST_A, "example-alpha"))
    assert (code, record["state"], record["sent"]) == (0, "queued", False)
    assert record["ref"] == f"refs/heads/ai-git-inbox/{HOST_A}"


def test_given_no_journal_and_no_remote_when_sending_then_it_is_unsent_exit_1(
    capsys, clone_a, tmp_path
):
    git(clone_a, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory\n")
    env = _env(tmp_path, HOST_A, "example-alpha", AI_GIT_INBOX_STATE_DIR=str(blocked))
    code, record = _send(capsys, clone_a, env)
    assert (code, record["state"]) == (1, "unsent")


def test_given_unknown_usage_when_run_then_it_exits_2(capsys, clone_a, tmp_path):
    assert cli.main(["--repo", str(clone_a), "frobnicate"], env={}) == 2


def test_given_help_when_run_then_every_verb_is_listed(capsys):
    assert cli.main(["--help"], env={}) == 0
    out = capsys.readouterr().out
    assert all(verb in out for verb in cli.VERBS)


def _sent_message(capsys, clone_a, tmp_path, *extra: str) -> str:
    (clone_a / "ai-git-inbox.toml").write_text(ADAPTERS)
    code, record = _send(capsys, clone_a, _env(tmp_path, HOST_A, "example-alpha"), *extra)
    assert code == 0, record
    return record["id"]


def test_given_a_message_when_the_recipient_reads_it_then_a_read_receipt_lands_once(
    capsys, clone_a, clone_b, remote, tmp_path
):
    message_id = _sent_message(capsys, clone_a, tmp_path)
    env_b = _env(tmp_path, HOST_B, "example-beta")
    code, out, _ = run(capsys, clone_b, env_b, "read", message_id)
    assert code == 0 and "hello" in out
    files = git(remote, "ls-tree", "-r", "--name-only", f"refs/heads/ai-git-inbox/{HOST_B}")
    assert files.endswith(f"{message_id}/example-beta@{HOST_B}.read.json")
    code, out, _ = run(capsys, clone_b, env_b, "read", message_id)
    assert code == 0 and "(already read)" in out


def test_given_a_message_for_someone_else_when_read_then_it_exits_7_naming_recipient(
    capsys, clone_a, clone_b, tmp_path
):
    message_id = _sent_message(capsys, clone_a, tmp_path)
    code, _, err = run(capsys, clone_b, _env(tmp_path, HOST_B, "example-gamma"), "read", message_id)
    assert code == 7 and "recipient" in err


def test_given_an_unread_message_when_taken_then_it_exits_7_naming_read(
    capsys, clone_a, clone_b, tmp_path
):
    message_id = _sent_message(capsys, clone_a, tmp_path, "--action", "example-task-1@example-repo")
    (clone_b / "ai-git-inbox.toml").write_text(ADAPTERS)
    code, _, err = run(capsys, clone_b, _env(tmp_path, HOST_B, "example-beta"), "take", message_id)
    assert code == 7 and "take refused at read" in err


def test_given_failing_take_evidence_when_taken_then_it_exits_7_naming_the_step_no_receipt(
    capsys, clone_a, clone_b, remote, tmp_path
):
    message_id = _sent_message(capsys, clone_a, tmp_path, "--action", "example-task-1@example-repo")
    (clone_b / "ai-git-inbox.toml").write_text(ADAPTERS)
    env_b = _env(tmp_path, HOST_B, "example-beta")
    assert run(capsys, clone_b, env_b, "read", message_id)[0] == 0
    example_adapters.BEHAVIOUR["evidence"] = "cc-task"
    code, _, err = run(capsys, clone_b, env_b, "take", message_id)
    assert code == 7 and "take refused at cc-task" in err
    files = git(remote, "ls-tree", "-r", "--name-only", f"refs/heads/ai-git-inbox/{HOST_B}")
    assert ".taken.json" not in files


def test_given_a_take_when_the_sender_confirms_then_status_reads_confirmed(
    capsys, clone_a, clone_b, tmp_path
):
    message_id = _sent_message(capsys, clone_a, tmp_path, "--action", "example-task-1@example-repo")
    (clone_b / "ai-git-inbox.toml").write_text(ADAPTERS)
    env_a, env_b = _env(tmp_path, HOST_A, "example-alpha"), _env(tmp_path, HOST_B, "example-beta")
    assert run(capsys, clone_b, env_b, "read", message_id)[0] == 0
    code, out, _ = run(capsys, clone_b, env_b, "take", message_id)
    assert code == 0 and f"ai-git-inbox confirm {message_id}" in out
    assert run(capsys, clone_a, env_a, "confirm", message_id)[0] == 0
    code, out, _ = run(capsys, clone_a, env_a, "status", message_id, "--json")
    assert code == 0
    assert _json(out)["recipients"] == [
        {"recipient": BETA, "state": "confirmed", "events": _json(out)["recipients"][0]["events"]}
    ]


def test_given_the_store_disagrees_when_confirming_then_confirm_refused_is_written_exit_7(
    capsys, clone_a, clone_b, remote, tmp_path
):
    message_id = _sent_message(capsys, clone_a, tmp_path, "--action", "example-task-1@example-repo")
    (clone_b / "ai-git-inbox.toml").write_text(ADAPTERS)
    env_a, env_b = _env(tmp_path, HOST_A, "example-alpha"), _env(tmp_path, HOST_B, "example-beta")
    run(capsys, clone_b, env_b, "read", message_id)
    run(capsys, clone_b, env_b, "take", message_id)
    example_adapters.BEHAVIOUR["verify"] = "assignee"
    code, out, _ = run(capsys, clone_a, env_a, "confirm", message_id)
    assert code == 7 and "confirm-refused" in out and "assignee" in out
    files = git(remote, "ls-tree", "-r", "--name-only", f"refs/heads/ai-git-inbox/{HOST_A}")
    assert f"example-beta@{HOST_B}.confirm-refused.json" in files


def test_given_messages_when_the_inbox_lists_them_then_each_row_carries_its_state(
    capsys, clone_a, clone_b, tmp_path
):
    message_id = _sent_message(capsys, clone_a, tmp_path)
    env_b = _env(tmp_path, HOST_B, "example-beta")
    code, out, _ = run(capsys, clone_b, env_b, "inbox", "--json")
    assert code == 0 and (_json(out)["id"], _json(out)["state"]) == (message_id, "no-receipt")
    run(capsys, clone_b, env_b, "read", message_id)
    code, out, _ = run(capsys, clone_b, env_b, "inbox", "--json")
    assert _json(out)["state"] == "read"


def test_given_an_unknown_id_when_status_runs_then_it_exits_7_naming_the_tip(
    capsys, clone_a, tmp_path
):
    code, _, err = run(
        capsys, clone_a, _env(tmp_path, HOST_A, "example-alpha"), "status", "no-such-id"
    )
    assert code == 7 and "status refused at tip" in err


def test_given_files_when_parsed_then_each_prints_and_a_bad_one_fails_exit_1(
    capsys, clone_a, tmp_path
):
    good = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "current.md"
    bad = Path(__file__).resolve().parent / "fixtures" / "synthetic" / "unknown-key.md"
    code, out, _ = run(capsys, clone_a, {}, "parse", str(good), "--json")
    assert code == 0 and _json(out)["from"] == "example-alpha@example-host-a"
    code, _, err = run(capsys, clone_a, {}, "parse", str(bad))
    assert code == 1 and "malformed:header-line" in err


def test_given_an_address_list_when_matched_then_direct_beats_broadcast(capsys, clone_a):
    code, out, _ = run(
        capsys,
        clone_a,
        {},
        "match",
        "--to",
        "a@m, *@m",
        "--machine",
        "m",
        "--live",
        "a,b",
        "--json",
    )
    assert code == 0 and _json(out)["classes"] == {"a": "direct", "b": "broadcast"}


def test_given_a_queued_send_when_watch_runs_with_the_remote_back_then_it_reports_the_resend(
    capsys, clone_a, remote, tmp_path
):
    env = _env(tmp_path, HOST_A, "example-alpha")
    url = git(clone_a, "remote", "get-url", "origin")
    git(clone_a, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    code, record = _send(capsys, clone_a, env)
    assert (code, record["state"]) == (0, "queued")
    git(clone_a, "remote", "set-url", "origin", url)
    code, out, _ = run(capsys, clone_a, env, "watch", "--once")
    assert code == 0 and f"resent {record['id']}" in out
    files = git(remote, "ls-tree", "-r", "--name-only", f"refs/heads/ai-git-inbox/{HOST_A}")
    assert record["path"] in files
