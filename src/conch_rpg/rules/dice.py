"""Dice notation, evaluated by code (never by the model).

Supported: sums of terms, each `NdM` (N dice of M sides) or a whole number,
joined by + or -. Examples: `3d6`, `3d6+2`, `2d6 - 1 + 1d4`, `d20`.
That is enough for 3d6 roll-under systems and most others; system-specific
notations (exploding dice, keep-highest, ...) belong to a ruleset.
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass

MAX_DICE = 100
MAX_SIDES = 1000
MAX_TERMS = 10

# Whitespace is allowed around terms and operators, never inside a term: "2d6 3"
# is an error, not 2d63.
_TERM = re.compile(r"\s*([+-]?)\s*(?:(\d*)d(\d+)|(\d+))\s*", re.IGNORECASE)


class DiceError(ValueError):
    pass


@dataclass(frozen=True)
class Term:
    sign: int
    count: int  # 0 for a constant
    sides: int
    constant: int = 0


@dataclass(frozen=True)
class RollResult:
    expression: str
    rolls: tuple[tuple[int, ...], ...]  # one tuple per dice term, in order
    total: int

    def describe(self) -> str:
        parts = " ".join(f"[{', '.join(map(str, r))}]" for r in self.rolls)
        return (
            f"{self.expression} → {parts} = **{self.total}**"
            if parts
            else (f"{self.expression} = **{self.total}**")
        )


def parse(expression: str) -> list[Term]:
    text = expression.strip()
    if not text:
        raise DiceError("empty dice expression")
    terms: list[Term] = []
    pos = 0
    while pos < len(text):
        m = _TERM.match(text, pos)
        if m is None or m.end() == pos:
            raise DiceError(f"cannot read dice at {text[pos : pos + 10]!r}")
        sign_s, count_s, sides_s, const_s = m.groups()
        if terms and not sign_s:
            raise DiceError("terms must be joined by + or -")
        sign = -1 if sign_s == "-" else 1
        if sides_s is not None:
            count = int(count_s) if count_s else 1
            sides = int(sides_s)
            if not 1 <= count <= MAX_DICE:
                raise DiceError(f"between 1 and {MAX_DICE} dice per term")
            if not 2 <= sides <= MAX_SIDES:
                raise DiceError(f"dice need between 2 and {MAX_SIDES} sides")
            terms.append(Term(sign, count, sides))
        else:
            value = int(const_s)
            if value > 1_000_000:
                raise DiceError("constant too large")
            terms.append(Term(sign, 0, 0, value))
        if len(terms) > MAX_TERMS:
            raise DiceError(f"at most {MAX_TERMS} terms")
        pos = m.end()
    return terms


def roll(expression: str, rng: random.Random) -> RollResult:
    terms = parse(expression)
    total = 0
    rolls: list[tuple[int, ...]] = []
    for t in terms:
        if t.count:
            faces = tuple(rng.randint(1, t.sides) for _ in range(t.count))
            rolls.append(faces)
            total += t.sign * sum(faces)
        else:
            total += t.sign * t.constant
    return RollResult(expression=expression.strip(), rolls=tuple(rolls), total=total)
