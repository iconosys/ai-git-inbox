"""The tracked tree carries only package source, release metadata, docs, empty templates and
synthetic fixtures, and no private identifier."""

from __future__ import annotations

import subprocess
from pathlib import Path

import public_tree_gate as gate
import pytest

ROOT = Path(__file__).resolve().parents[1]
GOOD_MANIFEST = """
[[entry]]
path = "src/**"
class = "package-source"
"""


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True
    ).stdout.decode()
    return [p for p in out.split("\0") if p]


def _read_real(path: str) -> str | None:
    try:
        return (ROOT / path).read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError):
        return None


def _check(files: dict[str, str], manifest: str | None = GOOD_MANIFEST, **_: object):
    return gate.check_tree(sorted(files), files.get, manifest)


def _rules(violations) -> list[str]:
    return [str(v) for v in violations]


def test_given_the_tracked_tree_when_the_gate_runs_then_it_finds_no_violation():
    manifest = _read_real("PUBLIC_TREE_MANIFEST.toml")
    assert manifest is not None, "PUBLIC_TREE_MANIFEST.toml is missing"
    violations = gate.check_tree(_tracked(), _read_real, manifest)
    assert violations == [], "\n".join(_rules(violations))


def test_given_a_path_no_entry_matches_when_classified_then_it_fails_naming_the_path():
    rules = _rules(_check({"src/a.py": "x = 1\n", "notes.txt": "hello\n"}))
    assert rules == ["notes.txt: unclassified: no manifest entry matches"]


def test_given_two_entries_match_one_path_when_classified_then_it_fails_naming_both():
    manifest = GOOD_MANIFEST + '\n[[entry]]\npath = "src/*.py"\nclass = "documentation"\n'
    rules = _rules(_check({"src/a.py": "x = 1\n"}, manifest))
    assert rules == ["src/a.py: multiply classified by src/**, src/*.py"]


def test_given_an_entry_matching_nothing_when_classified_then_it_fails_naming_the_entry():
    manifest = GOOD_MANIFEST + '\n[[entry]]\npath = "docs/*.md"\nclass = "documentation"\n'
    assert _rules(_check({"src/a.py": "x\n"}, manifest)) == [
        "docs/*.md: manifest path matches no tracked file"
    ]


def test_given_an_entry_with_an_unknown_class_when_classified_then_it_fails():
    manifest = '[[entry]]\npath = "src/**"\nclass = "data"\n'
    assert "unknown class" in _rules(_check({"src/a.py": "x\n"}, manifest))[0]


def test_given_no_manifest_when_the_gate_runs_then_it_fails_naming_the_manifest():
    assert _rules(_check({"src/a.py": "x\n"}, None)) == [
        "PUBLIC_TREE_MANIFEST.toml: manifest is missing"
    ]


MESSAGE = (
    "FROM: example-a@example-host\nTO: example-b@example-host\nSENT: 2026-01-01T0000Z\n"
    "RE: hi\nID: 2026-01-01T0000Z-example-a-example-host-0000\n\nbody\n"
)
RECEIPT = '{\n  "schema": "recipient-state/1",\n  "event": "read"\n}\n'
LEDGER = '{"id": "m1", "outcome": "written", "at": "x"}\n{"id": "m2", "outcome": "held"}\n'


@pytest.mark.parametrize(
    ("name", "text", "shape"),
    [
        ("src/notes.md", MESSAGE, "message"),
        ("src/x.json", RECEIPT, "receipt"),
        ("src/log.txt", LEDGER, "ledger"),
        ("src/delivered.jsonl", "{}\n", "operational artifact by name"),
        ("src/status.json", "{}\n", "operational artifact by name"),
        ("src/server.pem", "plain\n", "operational artifact by name"),
        ("src/readme.txt", "-----BEGIN " + "CERTIFICATE-----\nAAAA\n", "certificate or key"),
        ("src/k.txt", "ssh-" + "ed25519 AAAAC3Nza example\n", "certificate or key"),
        ("src/held/x.txt", "hello\n", "inbox data path"),
        ("src/.local/state/x.txt", "hello\n", "inbox data path"),
        ("src/coordination/session-inbox/a/b.md", "hello\n", "inbox data path"),
        ("src/people.toml", '[[person]]\nid = "jane-doe"\nhosts = ["laptop"]\n', "registry"),
    ],
)
def test_given_an_operational_artifact_when_the_gate_runs_then_it_fails_whatever_its_name(
    name, text, shape
):
    rules = _rules(_check({name: text}))
    assert any(rule.startswith(f"{name}: operational data") and shape in rule for rule in rules), (
        rules
    )


def test_given_an_example_registry_template_when_the_gate_runs_then_it_passes():
    text = '[[person]]\nid = "example-jane"\nhosts = ["example-laptop"]\n'
    assert _check({"src/people.example.toml": text}) == []


FIXTURE_MANIFEST = (
    '[[entry]]\npath = "tests/fixtures/synthetic/**"\nclass = "synthetic-fixture"\n'
    '[[entry]]\npath = "tests/fixtures/other/**"\nclass = "synthetic-fixture"\n'
)
SYNTHETIC_ONLY = '[[entry]]\npath = "tests/fixtures/synthetic/**"\nclass = "synthetic-fixture"\n'
FIXTURE_RECORD = '[[fixture]]\npath = "m.md"\ngenerator = "generate.py"\nseed = 1\n'


def test_given_a_recorded_example_fixture_when_the_gate_runs_then_the_message_shape_passes():
    files = {
        "tests/fixtures/synthetic/MANIFEST.toml": FIXTURE_RECORD,
        "tests/fixtures/synthetic/m.md": MESSAGE,
    }
    assert _check(files, SYNTHETIC_ONLY) == []


def test_given_a_fixture_outside_the_synthetic_root_when_the_gate_runs_then_it_fails_naming_it():
    files = {
        "tests/fixtures/synthetic/MANIFEST.toml": FIXTURE_RECORD,
        "tests/fixtures/synthetic/m.md": MESSAGE,
        "tests/fixtures/other/n.txt": "x\n",
    }
    assert "tests/fixtures/other/n.txt: fixture outside tests/fixtures/synthetic/" in _rules(
        _check(files, FIXTURE_MANIFEST)
    )


def test_given_a_fixture_with_no_recorded_seed_when_the_gate_runs_then_it_fails_naming_it():
    files = {
        "tests/fixtures/synthetic/MANIFEST.toml": '[[fixture]]\npath = "m.md"\ngenerator = "g"\n',
        "tests/fixtures/synthetic/m.md": MESSAGE,
    }
    manifest = SYNTHETIC_ONLY
    assert "tests/fixtures/synthetic/m.md: fixture lacks a recorded generator and seed" in _rules(
        _check(files, manifest)
    )


def test_given_a_fixture_identity_outside_the_namespace_when_the_gate_runs_then_it_fails():
    files = {
        "tests/fixtures/synthetic/MANIFEST.toml": FIXTURE_RECORD,
        "tests/fixtures/synthetic/m.md": MESSAGE.replace("example-b@", "builder@"),
    }
    manifest = SYNTHETIC_ONLY
    assert (
        "tests/fixtures/synthetic/m.md:2: identity 'builder' outside the example namespace"
        in _rules(_check(files, manifest))
    )


def test_given_a_denied_token_when_scanned_then_it_fails_naming_file_and_line():
    denied = frozenset({gate.digest("orbit-host-9")})
    found = gate.identifier_violations(
        "a.md", "fine\nsee orbit-host-9 here\n", denied_tokens=denied
    )
    assert [str(v) for v in found] == ["a.md:2: denied host, session or organisation name"]


def test_given_a_denied_prefix_when_scanned_then_it_fails():
    found = gate.identifier_violations(
        "a.md", "orbit-ops-1\n", denied_segments=frozenset({gate.digest("orbit")})
    )
    assert [str(v) for v in found] == ["a.md:1: denied name prefix"]


@pytest.mark.parametrize(
    ("line", "rule"),
    [
        ("ticket " + "AI" + "H-4f2a is open", "private tracking id"),
        ("see " + "K" + "G-12", "private tracking id"),
        ("see " + "S" + "W-7", "private tracking id"),
        ("mail jane.roe" + "@" + "acme-mail.io now", "real email address"),
        ("account 1234" + "56789012 in use", "AWS account id"),
        ("/ho" + "me/jroe/projects", "private path"),
        ("/Us" + "ers/jroe/src", "private path"),
    ],
)
def test_given_a_private_identifier_when_scanned_then_it_fails_naming_file_and_line(line, rule):
    found = gate.identifier_violations("doc.md", f"ok\n{line}\n")
    assert f"doc.md:2: {rule}" in [str(v) for v in found]


def test_given_example_emails_and_paths_when_scanned_then_nothing_is_flagged():
    text = "jane@example.com, ops@example.org, a@b.test, /home/example/repo\n"
    assert gate.identifier_violations("doc.md", text) == []


TEMPLATES = '[[entry]]\npath = "templates/**"\nclass = "empty-template"\n'


def test_given_a_placeholder_message_template_when_the_gate_runs_then_it_passes():
    text = "FROM: {session}@{host}\nTO: {to}\nID: {id}\n\n{body}\n"
    assert _check({"templates/message.md": text}, TEMPLATES) == []


def test_given_a_filled_in_message_template_when_the_gate_runs_then_it_fails_as_data():
    rules = _rules(_check({"templates/message.md": MESSAGE}, TEMPLATES))
    assert rules == ["templates/message.md: operational data: message"]
