"""Write the synthetic envelope fixtures: `uv run python tests/fixtures/synthetic/generate.py`.

Every identity is in the reserved `example-` namespace. Bodies come from a seeded word list, so
a rerun with the recorded seed rewrites the same bytes.
"""

from __future__ import annotations

import random
from pathlib import Path

SEED = 20261212
WORDS = ("alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf", "hotel")
HERE = Path(__file__).resolve().parent


def body(rng: random.Random, words: int = 12) -> str:
    return " ".join(rng.choice(WORDS) for _ in range(words)) + "\n"


def fixtures(seed: int = SEED) -> dict[str, str]:
    rng = random.Random(seed)
    return {
        "current.md": (
            "FROM: example-alpha@example-host-a\n"
            "TO: example-beta@example-host-b, *@example-host-c\n"
            "SENT: 2026-01-02T0304Z\n"
            "RE: synthetic current-format message\n"
            "ID: 2026-01-02T0304Z-example-alpha-example-host-a-0a1b\n"
            "ACTIONS: example-task-1@example-repo\n"
            "\n" + body(rng)
        ),
        "legacy-header.md": (
            "FROM: example-alpha (example-host-a)\n"
            "TO: example-beta (example-host-b, the second box)\n"
            "\n" + body(rng)
        ),
        "legacy-prose.md": (
            "FROM: example-alpha (the build box)\nTO: example-beta (Example Host)\n\n" + body(rng)
        ),
        "headerless.md": "# a note with no header\n\n" + body(rng),
        "unknown-key.md": (
            "FROM: example-alpha@example-host-a\nPRIORITY: high\nTO: example-beta@example-host-b\n"
            "\n" + body(rng)
        ),
    }


if __name__ == "__main__":
    for name, text in fixtures().items():
        (HERE / name).write_text(text, encoding="utf-8")
