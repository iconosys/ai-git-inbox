"""Tests never reach a real remote: git's repository variables are cleared and real remote URLs
are rewritten to a path that does not exist."""

from __future__ import annotations

import os
import subprocess

import pytest
from conftest import BLOCKED_REMOTE, CHECKOUT_ORIGIN, GIT_LOCAL_ENV, git


@pytest.mark.skipif(not CHECKOUT_ORIGIN, reason="not run from a checkout with an origin")
@pytest.mark.parametrize("verb", [["ls-remote"], ["push", "--dry-run"]])
def test_given_the_checkouts_real_origin_when_a_test_calls_git_then_it_fails_unreached(
    tmp_path, verb
):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    result = subprocess.run(
        ["git", *verb, CHECKOUT_ORIGIN, *(["HEAD:refs/heads/x"] if verb[0] == "push" else [])],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert BLOCKED_REMOTE in result.stderr


def test_given_a_test_when_it_runs_then_no_git_repository_variable_is_inherited():
    assert not {key for key in GIT_LOCAL_ENV if key in os.environ} - {"GIT_CONFIG_COUNT"}


def test_given_a_fixture_clone_when_its_origin_is_read_then_it_is_the_tmp_bare_remote(
    clone_a, remote
):
    assert git(clone_a, "remote", "get-url", "origin") == str(remote)
