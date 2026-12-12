"""Adapters the CLI tests load through `[adapters]`, steered by the module-level `BEHAVIOUR`."""

from __future__ import annotations

from ai_git_inbox.ports import ActionCheck

BEHAVIOUR: dict[str, str] = {}
TAKEN: dict[str, str] = {}


class Actions:
    def check(self, actions, *, allow_assigned):
        failure = BEHAVIOUR.get("check", "")
        if failure == "assigned" and allow_assigned:
            failure = ""
        return [ActionCheck(action=a, failure=failure) for a in actions]

    def take(self, action, taker):
        if BEHAVIOUR.get("take"):
            return BEHAVIOUR["take"]
        TAKEN[str(action)] = taker
        return ""

    def verify(self, action, taker):
        if BEHAVIOUR.get("verify"):
            return BEHAVIOUR["verify"]
        return "" if TAKEN.get(str(action)) == taker else "assignee"


class Evidence:
    def prove(self, envelope, taker):
        return BEHAVIOUR.get("evidence", "")


def actions(_config):
    return Actions()


def evidence(_config):
    return Evidence()
