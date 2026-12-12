"""The public-tree gate: a structural allowlist first, then an identifier scan behind it.

Every tracked path must match exactly one `PUBLIC_TREE_MANIFEST.toml` entry, and each entry names
one of five classes. Operational data shapes (messages, receipts, ledgers, state snapshots, keys,
certificates, populated registries, files from an inbox data path) fail wherever they appear,
except a message or receipt shape that is a recorded synthetic fixture. Fixtures live only under
`tests/fixtures/synthetic/`, each recorded with its generator and seed, and every identity in one
belongs to the reserved example namespace.

The denied host, session and organisation names are kept as truncated SHA-256 digests of their
tokens, so this file does not publish the names it refuses.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass

CLASSES = frozenset(
    {
        "package-source",
        "build-release-metadata",
        "documentation",
        "empty-template",
        "synthetic-fixture",
    }
)
FIXTURE_ROOT = "tests/fixtures/"
SYNTHETIC_ROOT = "tests/fixtures/synthetic/"
FIXTURE_MANIFEST = "tests/fixtures/synthetic/MANIFEST.toml"
EXAMPLE_PREFIX = "example-"

DENIED_TOKENS = frozenset(
    {
        "4d42328b9bd56cde",
        "84dbc6d9659bc4f3",
        "d8fd4ee439be4b40",
        "46261c8dd26abf29",
        "6160fee8ae6983b1",
        "9380ae0f6db03555",
        "43278bd7370f67e4",
        "72e821532d12e8ef",
        "a6fac779aaefdb82",
        "3da03f2688b24a7c",
        "c25be35cdc2fccf8",
        "b9745e8683278bfc",
        "4d748ebd71af03a7",
        "db8e363f0316fe05",
        "2e9fee90350620de",
        "c5d72b210e377dd0",
        "1824a7a398f5e174",
        "bd00c2fc8d8ad03e",
        "2856aa5e5ec2f2a5",
        "149a834778eccc81",
        "4b5518ec0c21d818",
        "a896d80bf48a31f6",
        "0af567e3e0ef664e",
        "b7f96fb7309a80ca",
    }
)
DENIED_FIRST_SEGMENTS = frozenset(
    {"779fcd33d45f1772", "80cd073b402ce0af", "c697a33fc1120f0c", "131ed734290d30f3"}
)

_TOKEN_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_TRACKING_ID_RE = re.compile(r"\b(?:AIH|KG|SW|DG)-[0-9A-Za-z]")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
_ALLOWED_EMAIL_DOMAINS = re.compile(
    r"(?:^example-|(?:^|\.)(?:example\.(?:com|org|net)|example|test|invalid|localhost)$)",
    re.IGNORECASE,
)
_AWS_ACCOUNT_RE = re.compile(r"(?<![\w.:-])\d{12}(?![\w.:-])")
_PRIVATE_PATH_RE = re.compile(r"(?:/home/|/Users/|[A-Za-z]:\\Users\\)(?!example)[A-Za-z0-9_.-]+")
_ADDRESS_TOKEN_RE = re.compile(r"\b([a-z0-9][a-z0-9-]*|\*)@([a-z0-9][a-z0-9-]*|\*)\b")

_DATA_NAMES = frozenset(
    {
        "delivered.jsonl",
        "receipts-pending.jsonl",
        "send-pending.jsonl",
        "unclaimed.json",
        "status.json",
    }
)
_KEY_SUFFIXES = (".pem", ".key", ".crt", ".cer", ".der", ".p12", ".pfx", ".pub", ".jsonl")
_DATA_PATH_SEGMENTS = ("coordination/session-inbox", ".local/state", "_receipts/", "_heartbeat/")
_KEY_MARKERS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]+-----"),
    re.compile(r"\bssh-(?:rsa|ed25519|dss) AAAA"),
    re.compile(r"\becdsa-sha2-nistp\d+ AAAA"),
)
_MESSAGE_HEAD_RE = re.compile(r"^(?:FROM|TO): .+\n(?:[A-Z-]+: .*\n)*?(?:ID|SENT): ", re.MULTILINE)


@dataclass(frozen=True)
class Violation:
    path: str
    rule: str
    line: int = 0

    def __str__(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        return f"{where}: {self.rule}"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]


def glob_regex(pattern: str) -> re.Pattern[str]:
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def classify(paths: Iterable[str], entries: list[Mapping[str, object]]) -> list[Violation]:
    """Every path matches exactly one entry, every entry a known class and at least one path."""
    violations: list[Violation] = []
    compiled = []
    for entry in entries:
        pattern, kind = entry.get("path"), entry.get("class")
        if not isinstance(pattern, str) or kind not in CLASSES:
            violations.append(Violation(str(pattern), f"manifest entry has unknown class {kind!r}"))
            continue
        compiled.append((pattern, glob_regex(pattern)))
    used: set[str] = set()
    for path in paths:
        matched = [pattern for pattern, regex in compiled if regex.match(path)]
        if not matched:
            violations.append(Violation(path, "unclassified: no manifest entry matches"))
        elif len(matched) > 1:
            violations.append(Violation(path, f"multiply classified by {', '.join(matched)}"))
        used.update(matched)
    for pattern, _ in compiled:
        if pattern not in used:
            violations.append(Violation(pattern, "manifest path matches no tracked file"))
    return violations


def _is_example(name: str) -> bool:
    return name == "*" or name.startswith(EXAMPLE_PREFIX)


def _identities_outside_namespace(text: str) -> list[tuple[int, str]]:
    found = []
    for number, line in enumerate(text.splitlines(), start=1):
        for slug, host in _ADDRESS_TOKEN_RE.findall(line):
            if "." in host:
                continue
            for name in (slug, host):
                if not _is_example(name):
                    found.append((number, name))
    return found


def data_shape(path: str, text: str) -> str:
    """The operational data class `path` carries by name, location or content; "" when none."""
    name = path.rpartition("/")[2]
    if name in _DATA_NAMES or name.endswith(_KEY_SUFFIXES):
        return f"operational artifact by name ({name})"
    if any(segment in path for segment in _DATA_PATH_SEGMENTS) or "/held/" in path:
        return "file from an inbox data path"
    if any(marker.search(text) for marker in _KEY_MARKERS):
        return "certificate or key material"
    if _MESSAGE_HEAD_RE.match(text):
        return "message"
    stripped = text.lstrip()
    if stripped.startswith("{") and '"recipient-state/1"' in text:
        return "receipt"
    lines = [line for line in text.splitlines() if line.strip()]
    if lines and all(_is_ledger_line(line) for line in lines):
        return "ledger"
    if name.endswith(".toml") and _populated_registry(text):
        return "populated people or host registry"
    return ""


def _placeholders(text: str) -> bool:
    """Every header value of a message-shaped template is a `{placeholder}`."""
    header = text.split("\n\n", 1)[0].splitlines()
    return all(line.partition(": ")[2].startswith("{") for line in header)


def _is_ledger_line(line: str) -> bool:
    try:
        record = json.loads(line)
    except ValueError:
        return False
    return isinstance(record, dict) and "id" in record and ("outcome" in record or "at" in record)


def _populated_registry(text: str) -> bool:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return False
    for key in ("person", "people", "group", "machine", "machines", "hosts"):
        value = data.get(key)
        if not value:
            continue
        for name in _registry_names(value):
            if not _is_example(name):
                return True
    return False


def _registry_names(value: object, *, keyed: bool = True) -> Iterable[str]:
    """Names in a registry value: table keys at the top, then each record's naming fields."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from _registry_names(item, keyed=False)
    elif isinstance(value, dict):
        for key, item in value.items():
            if keyed:
                yield key
                yield from _registry_names(item, keyed=False)
            elif key in ("id", "hosts", "members", "aliases", "name"):
                yield from _registry_names(item, keyed=False)


def identifier_violations(
    path: str,
    text: str,
    *,
    denied_tokens: frozenset[str] = DENIED_TOKENS,
    denied_segments: frozenset[str] = DENIED_FIRST_SEGMENTS,
) -> list[Violation]:
    violations = []
    for number, line in enumerate(text.splitlines(), start=1):
        if _TRACKING_ID_RE.search(line):
            violations.append(Violation(path, "private tracking id", number))
        for token in _TOKEN_RE.findall(line.lower()):
            if digest(token) in denied_tokens:
                violations.append(
                    Violation(path, "denied host, session or organisation name", number)
                )
            elif "-" in token and digest(token.split("-")[0]) in denied_segments:
                violations.append(Violation(path, "denied name prefix", number))
        for match in _EMAIL_RE.finditer(line):
            if not _ALLOWED_EMAIL_DOMAINS.search(match.group(1)):
                violations.append(Violation(path, "real email address", number))
        if _AWS_ACCOUNT_RE.search(line):
            violations.append(Violation(path, "AWS account id", number))
        if _PRIVATE_PATH_RE.search(line):
            violations.append(Violation(path, "private path", number))
    return violations


def fixture_violations(paths: Iterable[str], read: Callable[[str], str | None]) -> list[Violation]:
    """Fixtures only under the synthetic root, each recorded, each identity an example one."""
    paths = list(paths)
    manifest_text = read(FIXTURE_MANIFEST) if FIXTURE_MANIFEST in paths else None
    recorded: dict[str, Mapping[str, object]] = {}
    if manifest_text is not None:
        for entry in tomllib.loads(manifest_text).get("fixture", []):
            recorded[str(entry.get("path"))] = entry
    violations = []
    for path in paths:
        if not path.startswith(FIXTURE_ROOT):
            continue
        if not path.startswith(SYNTHETIC_ROOT):
            violations.append(Violation(path, "fixture outside tests/fixtures/synthetic/"))
            continue
        if path == FIXTURE_MANIFEST or path.endswith(".py"):
            continue
        entry = recorded.get(path.removeprefix(SYNTHETIC_ROOT))
        if entry is None or not entry.get("generator") or "seed" not in entry:
            violations.append(Violation(path, "fixture lacks a recorded generator and seed"))
        text = read(path) or ""
        for number, name in _identities_outside_namespace(text):
            violations.append(
                Violation(path, f"identity {name!r} outside the example namespace", number)
            )
    return violations


def check_tree(
    paths: list[str], read: Callable[[str], str | None], manifest_text: str | None
) -> list[Violation]:
    if manifest_text is None:
        return [Violation("PUBLIC_TREE_MANIFEST.toml", "manifest is missing")]
    entries = tomllib.loads(manifest_text).get("entry", [])
    kinds = {}
    for entry in entries:
        regex = glob_regex(str(entry.get("path")))
        for path in paths:
            if regex.match(path):
                kinds.setdefault(path, entry.get("class"))
    violations = classify(paths, entries)
    violations += fixture_violations(paths, read)
    for path in paths:
        text = read(path)
        if text is None:
            continue
        shape = data_shape(path, text)
        fixture_ok = kinds.get(path) == "synthetic-fixture" and shape in ("message", "receipt")
        template_ok = (
            kinds.get(path) == "empty-template" and shape == "message" and _placeholders(text)
        )
        if shape and not (fixture_ok or template_ok):
            violations.append(Violation(path, f"operational data: {shape}"))
        violations += identifier_violations(path, text)
    return violations
