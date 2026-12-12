"""The default `GitRunner`: one bounded, non-interactive git call that never raises.

A timeout or a missing git is an `rc` like any other. Text mode is UTF-8 on every OS, with CRLF
folded to LF and undecodable bytes replaced, so a peer's message cannot make the runner raise.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

DEFAULT_GIT_TIMEOUT_S = 60.0
NON_INTERACTIVE_GIT_ENV = {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
TIMEOUT_RC = 124


@dataclass(frozen=True)
class GitResult:
    rc: int
    out: str = ""
    err: str = ""


class GitRunner(Protocol):
    def __call__(
        self,
        args: list[str],
        repo: Path,
        stdin: str | None = None,
        *,
        timeout_s: float | None = None,
    ) -> GitResult: ...


def run_git(
    args: list[str],
    repo: Path,
    stdin: str | None = None,
    *,
    timeout_s: float | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> GitResult:
    env = {**os.environ, **(extra_env or {}), **NON_INTERACTIVE_GIT_ENV}
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", *args],
            cwd=str(repo),
            input=stdin.encode("utf-8") if stdin is not None else None,
            capture_output=True,
            timeout=DEFAULT_GIT_TIMEOUT_S if timeout_s is None else timeout_s,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return GitResult(rc=TIMEOUT_RC, err=f"git {args[0]} timed out")
    except OSError as exc:
        return GitResult(rc=127, err=f"{type(exc).__name__}: {exc.strerror or exc}")

    def text(raw: bytes) -> str:
        return raw.decode("utf-8", errors="replace").replace("\r\n", "\n")

    return GitResult(rc=proc.returncode, out=text(proc.stdout).strip(), err=text(proc.stderr))


_URL_USERINFO = re.compile(r"(://)[^/@\s]+@")


def refusal_reason(result: GitResult) -> str:
    """A failed call's first and last non-empty stderr lines, one line, URL userinfo masked."""
    lines = [
        _URL_USERINFO.sub(r"\1<redacted>@", line.strip())
        for line in result.err.splitlines()
        if line.strip()
    ]
    if not lines:
        return str(result.rc)
    if len(lines) == 1 or lines[0] == lines[-1]:
        return lines[0][:300]
    return f"{lines[0][:200]} ... {lines[-1][:200]}"
