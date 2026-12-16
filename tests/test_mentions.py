"""The mention rule must agree with Conch's (pkg/schema/mention.go)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from conch_rpg.conch.mentions import mentions, neutralize_mentions

CASES = [
    ("@ada", "", False),
    ("@ada", "ada", True),
    ("hi @ada hi", "ada", True),
    ("hi ada", "ada", False),
    ("@ad", "ada", False),
    ("@adam", "ada", False),
    ("a@ada", "ada", False),
    ("@ada@ada", "ada", False),
    ("@ada_x", "ada", False),
    ("@ada-x", "ada", False),
    ("(@ada)", "ada", True),
    ("<@ada>", "ada", True),
    ("@ada.", "ada", True),
    ("@ADA", "ada", True),
    ("@ZOË", "zoë", True),
    ("@Σ", "ς", True),
    ("@İ", "i", False),
    ("@ß", "ss", False),
    ("x\u00a0@ada", "ada", True),  # JS \s includes NBSP
    ("x\u0085@ada", "ada", False),  # ...but not NEL
    ("x\ufeff@ada", "ada", True),  # ...and does include BOM
    ("@kestrel vane", "kestrel vane", True),
]


@pytest.mark.parametrize(("body", "name", "want"), CASES)
def test_mention_rule(body: str, name: str, want: bool) -> None:
    assert mentions(body, name) is want


def test_neutralized_text_mentions_nobody() -> None:
    text = neutralize_mentions("@ada and @gm")
    assert not mentions(text, "ada") and not mentions(text, "gm")


@pytest.mark.skipif(not os.environ.get("CONCH_SRC"), reason="set CONCH_SRC to a Conch checkout")
def test_against_conch_golden_fixture() -> None:
    """Contract test: run with CONCH_SRC=/path/to/conch to compare with Conch's table."""
    path = Path(os.environ["CONCH_SRC"]) / "pkg/schema/testdata/rules/mentions.json"
    cases = json.loads(path.read_text(encoding="utf-8"))
    failures = [c for c in cases if mentions(c["body"], c["name"]) is not c["want"]]
    assert failures == []
