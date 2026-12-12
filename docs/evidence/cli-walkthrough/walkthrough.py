"""Drive the installed ai-git-inbox through each user-visible state; one transcript per step."""

import json
import os
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
out = Path(sys.argv[2])
tool_bin = sys.argv[3]
out.mkdir(parents=True, exist_ok=True)
base = {
    **os.environ,
    "PATH": f"{tool_bin}:{os.environ['PATH']}",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_AUTHOR_NAME": "Example",
    "GIT_AUTHOR_EMAIL": "demo@example.com",
    "GIT_COMMITTER_NAME": "Example",
    "GIT_COMMITTER_EMAIL": "demo@example.com",
}


def sh(cmd, cwd):
    subprocess.run(cmd, cwd=cwd, env=base, check=True, capture_output=True)


sh(["git", "init", "-q", "--bare", "remote.git"], root)
for name in ("host-a", "host-b"):
    sh(["git", "clone", "-q", "remote.git", name], root)
    sh(["git", "remote", "set-url", "origin", "../remote.git"], root / name)
envs = {
    "host-a": {"AI_GIT_INBOX_HOST": "example-host-a", "AI_GIT_INBOX_SESSION": "example-alpha"},
    "host-b": {"AI_GIT_INBOX_HOST": "example-host-b", "AI_GIT_INBOX_SESSION": "example-beta"},
}
for name, env in envs.items():
    env.update(
        {
            "AI_GIT_INBOX_STATE_DIR": str(root / f"state-{name}"),
            "AI_GIT_INBOX_MACHINES": "example-host-a,example-host-b",
        }
    )
steps = []


def step(title, where, argv, note=""):
    result = subprocess.run(
        argv, cwd=root / where, env={**base, **envs[where]}, capture_output=True, text=True
    )
    shown = " ".join(a if " " not in a else repr(a) for a in argv)
    text = f"[{where}] $ {shown}\n{result.stdout}{result.stderr}(exit {result.returncode})\n"
    steps.append({"title": title, "text": text, "exit": result.returncode})
    return result


step("1. help lists every verb", "host-a", ["ai-git-inbox", "--help"])
step("2. register the receiving session", "host-b", ["ai-git-inbox", "register"])
step(
    "3. dry-run shows the file and writes nothing",
    "host-a",
    [
        "ai-git-inbox",
        "send",
        "--to",
        "example-beta@example-host-b",
        "--re",
        "review the parser",
        "--body",
        "the PR is ready",
        "--dry-run",
    ],
)
step(
    "4. refused before any write: unknown machine",
    "host-a",
    ["ai-git-inbox", "send", "--to", "example-beta@example-host-z", "--re", "typo", "--body", "x"],
)
step(
    "5. refused before any write: secret shape",
    "host-a",
    [
        "ai-git-inbox",
        "send",
        "--to",
        "example-beta@example-host-b",
        "--re",
        "creds",
        "--body",
        "token ghp_" + "Q" * 30,
    ],
)
sent = step(
    "6. send lands on the host's own ref",
    "host-a",
    [
        "ai-git-inbox",
        "send",
        "--to",
        "example-beta@example-host-b",
        "--re",
        "review the parser",
        "--body",
        "the PR is ready",
    ],
)
message_id = sent.stdout.split()[1]
step("7. watch on host B delivers a notice", "host-b", ["ai-git-inbox", "watch", "--once"])
step("8. the hook prints the notice", "host-b", ["ai-git-inbox", "notices"])
step("9. inbox before reading", "host-b", ["ai-git-inbox", "inbox"])
step(
    "10. read prints the message and records a receipt",
    "host-b",
    ["ai-git-inbox", "read", message_id],
)
step("11. inbox after reading", "host-b", ["ai-git-inbox", "inbox"])
step("12. the sender sees the read receipt", "host-a", ["ai-git-inbox", "status", message_id])
step("13. take refuses a message with no actions", "host-b", ["ai-git-inbox", "take", message_id])
sh(["git", "remote", "set-url", "origin", "../gone.git"], root / "host-b")
step(
    "14. an unreachable remote is reported, not read as no messages",
    "host-b",
    ["ai-git-inbox", "watch", "--once"],
)
sh(["git", "remote", "set-url", "origin", "../gone.git"], root / "host-a")
step(
    "15. a send that cannot reach the remote is queued",
    "host-a",
    [
        "ai-git-inbox",
        "send",
        "--to",
        "example-beta@example-host-b",
        "--re",
        "later",
        "--body",
        "queued one",
    ],
)
sh(["git", "remote", "set-url", "origin", "../remote.git"], root / "host-a")
step(
    "16. watch on host A resends the queued message", "host-a", ["ai-git-inbox", "watch", "--once"]
)
sh(["git", "remote", "set-url", "origin", "../remote.git"], root / "host-b")
step(
    "17. host B, back online, receives the resent message",
    "host-b",
    ["ai-git-inbox", "watch", "--once"],
)
step("18. and its hook shows it", "host-b", ["ai-git-inbox", "notices"])
(out / "transcript.md").write_text(
    "# CLI walkthrough\n\nTwo clones of one local bare remote, driven with the installed wheel.\n\n"
    + "\n".join(f"## {s['title']}\n\n```text\n{s['text']}```\n" for s in steps)
)
(out / "steps.json").write_text(json.dumps(steps))
