"""The ruleset seam: deterministic game mechanics live behind this interface.

The model never computes mechanics. It may *ask* for a roll or a check; code
performs it and the result is reported to the table and recorded.

Only a system-neutral `freeform` ruleset exists today. The owner's homebrew
(GURPS-inspired) system will be implemented here once its documents are
provided; nothing in conch-rpg assumes D&D (no d20, classes, levels, AC, ...).
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Protocol

from conch_rpg.rules import dice


class RulesError(ValueError):
    pass


@dataclass(frozen=True)
class CheckRequest:
    """A request to resolve an uncertain action. Fields are system-neutral on
    purpose; a ruleset interprets `skill` and `modifier` its own way."""

    actor: str
    skill: str
    modifier: int = 0


@dataclass(frozen=True)
class CheckResult:
    success: bool | None  # None when the ruleset leaves it to the DM
    margin: int | None
    text: str


class Ruleset(Protocol):
    name: str

    def roll(self, expression: str, rng: random.Random) -> dice.RollResult: ...

    def check(self, request: CheckRequest, rng: random.Random) -> CheckResult: ...

    def prompt_notes(self) -> str:
        """What the model is told about mechanics. Must not invent rules."""
        ...


class FreeformRuleset:
    """No game system: generic dice only; every check is the DM's call."""

    name = "freeform"

    def roll(self, expression: str, rng: random.Random) -> dice.RollResult:
        try:
            return dice.roll(expression, rng)
        except dice.DiceError as exc:
            raise RulesError(str(exc)) from exc

    def check(self, request: CheckRequest, rng: random.Random) -> CheckResult:
        return CheckResult(
            success=None,
            margin=None,
            text=(
                f"{request.actor} attempts {request.skill}: this campaign has no ruleset "
                "loaded, so the DM decides how to resolve it (use `roll` for dice)."
            ),
        )

    def prompt_notes(self) -> str:
        return (
            "No game system is loaded for this campaign. Do not invent mechanics, stats, "
            "classes, levels or modifiers, and do not assume D&D. When an outcome is "
            "uncertain, say a check is needed and let the DM call for a roll; dice are "
            "rolled by code, not by you."
        )


_RULESETS: dict[str, type[FreeformRuleset]] = {"freeform": FreeformRuleset}


def get_ruleset(name: str) -> Ruleset:
    try:
        return _RULESETS[name]()
    except KeyError as exc:
        raise RulesError(
            f"unknown ruleset {name!r}; available: {', '.join(sorted(_RULESETS))}"
        ) from exc
