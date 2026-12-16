"""Conch's mention rule, implemented from its specification.

Conch defines "@name mentions name" once (pkg/schema/mention.go) as the
browser's rule:

    (?:^|[\\s.,!?;:'"()[\\]{}<>])@<name>(?=$|[\\s.,!?;:'"()[\\]{}<>])

with the i and u flags and the name taken literally; an empty name never
matches. Whitespace is JavaScript's \\s, not Python's. Case-insensitivity is
Unicode simple case folding per code point (no normalization, ß != ss).

This is an independent implementation (Conch is AGPL; no code is copied).
tests/test_mentions.py checks it against a table, and can also check it
against Conch's golden fixture when CONCH_SRC points at a Conch checkout.
"""

from __future__ import annotations

# JavaScript's \s under the u flag.
_JS_SPACE = frozenset(
    "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)
_PUNCT = frozenset(".,!?;:'\"()[]{}<>")


def _boundary(ch: str) -> bool:
    return ch in _JS_SPACE or ch in _PUNCT


def _fold(ch: str) -> str:
    """Simple case folding of one code point.

    Python's casefold() is *full* folding (ß -> ss), so use it only when it
    maps one code point to one code point, which is what simple folding does.
    lower() covers the remaining simple cases (e.g. final sigma via casefold).
    """
    folded = ch.casefold()
    if len(folded) == 1:
        return folded
    lowered = ch.lower()
    return lowered if len(lowered) == 1 else ch


def _starts_with_name(text: str, start: int, name: str) -> int | None:
    """Index just past name if text[start:] begins with it under folding."""
    if start + len(name) > len(text):
        return None
    for i, ch in enumerate(name):
        if _fold(text[start + i]) != _fold(ch):
            return None
    return start + len(name)


def mentions(body: str, name: str) -> bool:
    if not name:
        return False
    prev_ok = True  # start of text counts as a boundary
    for i, ch in enumerate(body):
        if ch == "@" and prev_ok:
            end = _starts_with_name(body, i + 1, name)
            if end is not None and (end == len(body) or _boundary(body[end])):
                return True
        prev_ok = _boundary(ch)
    return False


def neutralize_mentions(text: str) -> str:
    """Make text unable to mention anyone, so model output cannot ping people
    or wake other bots. Conch's rule needs a literal "@"; the fullwidth
    commercial at (U+FF20) reads the same and matches nothing."""
    return text.replace("@", "\uff20")
