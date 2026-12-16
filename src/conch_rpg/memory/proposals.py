"""Proposal payloads: the only way content becomes canon.

A proposal is a small, validated operation. Humans make them with commands;
the model makes them by emitting a <proposals> block, which is parsed and
validated here and then waits for DM approval like any other. Validation runs
both when a proposal is created and again when it is applied.
"""

from __future__ import annotations

import json
import re
from typing import Any

ENTITY_KINDS = (
    "world",
    "region",
    "location",
    "faction",
    "npc",
    "pc",
    "quest",
    "encounter",
    "item",
    "lore",
    "deity",
    "creature",
    "other",
)
VISIBILITIES = ("dm", "players")
OPS = ("upsert_entity", "add_fact", "add_relationship", "add_timeline", "session_summary")

MAX_NAME = 120
MAX_TEXT = 4000
MAX_DETAIL_KEYS = 20
MAX_DETAIL_VALUE = 1000
_DETAIL_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f‪-‮⁦-⁩]")


class ProposalError(ValueError):
    pass


def clean_text(value: Any, field: str, *, limit: int = MAX_TEXT, required: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ProposalError(f"{field}: must be text")
    cleaned: str = _CONTROL.sub("", value).strip()
    if required and not cleaned:
        raise ProposalError(f"{field}: required")
    if len(cleaned) > limit:
        raise ProposalError(f"{field}: at most {limit} characters")
    return cleaned


def name_key(name: str) -> str:
    return " ".join(name.casefold().split())


def _kind(value: Any) -> str:
    kind = clean_text(value, "kind", limit=20).lower()
    if kind not in ENTITY_KINDS:
        raise ProposalError(f"kind: one of {', '.join(ENTITY_KINDS)}")
    return kind


def _visibility(value: Any, default: str) -> str:
    v = default if value in (None, "") else value
    if v not in VISIBILITIES:
        raise ProposalError("visibility: 'dm' or 'players'")
    return str(v)


def _ref(value: Any, field: str) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ProposalError(f"{field}: must be {{kind, name}}")
    return {
        "kind": _kind(value.get("kind")),
        "name": clean_text(value.get("name"), f"{field}.name", limit=MAX_NAME),
    }


def validate(payload: Any) -> dict[str, Any]:
    """Return a normalized copy of payload, or raise ProposalError."""
    if not isinstance(payload, dict):
        raise ProposalError("payload must be an object")
    op = payload.get("op")
    if op not in OPS:
        raise ProposalError(f"op: one of {', '.join(OPS)}")
    if op == "upsert_entity":
        details_in = payload.get("details") or {}
        if not isinstance(details_in, dict) or len(details_in) > MAX_DETAIL_KEYS:
            raise ProposalError(f"details: an object with at most {MAX_DETAIL_KEYS} keys")
        details: dict[str, str] = {}
        for k, v in details_in.items():
            key = str(k).strip().lower().replace(" ", "_")
            if not _DETAIL_KEY.fullmatch(key):
                raise ProposalError(f"details: bad key {str(k)[:40]!r}")
            details[key] = clean_text(v, f"details.{key}", limit=MAX_DETAIL_VALUE)
        return {
            "op": op,
            "kind": _kind(payload.get("kind")),
            "name": clean_text(payload.get("name"), "name", limit=MAX_NAME),
            "summary": clean_text(payload.get("summary"), "summary", required=False),
            "details": details,
            "secret": clean_text(payload.get("secret"), "secret", required=False),
            "visibility": _visibility(payload.get("visibility"), "dm"),
        }
    if op == "add_fact":
        entity = payload.get("entity")
        return {
            "op": op,
            "entity": _ref(entity, "entity") if entity is not None else None,
            "text": clean_text(payload.get("text"), "text"),
            "visibility": _visibility(payload.get("visibility"), "dm"),
        }
    if op == "add_relationship":
        return {
            "op": op,
            "from": _ref(payload.get("from"), "from"),
            "to": _ref(payload.get("to"), "to"),
            "kind": clean_text(payload.get("kind"), "kind", limit=60),
            "description": clean_text(payload.get("description"), "description", required=False),
            "visibility": _visibility(payload.get("visibility"), "dm"),
        }
    if op == "add_timeline":
        return {
            "op": op,
            "when": clean_text(payload.get("when"), "when", limit=MAX_NAME),
            "text": clean_text(payload.get("text"), "text"),
            "visibility": _visibility(payload.get("visibility"), "dm"),
        }
    # session_summary
    session = payload.get("session")
    if not isinstance(session, int) or isinstance(session, bool) or session < 1:
        raise ProposalError("session: a session number")
    return {
        "op": op,
        "session": session,
        "summary": clean_text(payload.get("summary"), "summary"),
    }


def title(payload: dict[str, Any]) -> str:
    op = payload["op"]
    if op == "upsert_entity":
        return f"{payload['kind']}: {payload['name']}"
    if op == "add_fact":
        where = f" about {payload['entity']['name']}" if payload["entity"] else ""
        label = "secret" if payload["visibility"] == "dm" else "fact"
        return f"{label}{where}"
    if op == "add_relationship":
        return f"{payload['from']['name']} {payload['kind']} {payload['to']['name']}"
    if op == "add_timeline":
        return f"timeline: {payload['when']}"
    return f"summary of session {payload['session']}"


def dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False)


# --------------------------------------------------------------------------
# Parsing the model's <proposals> block

MAX_AI_PROPOSALS = 5
_BLOCK = re.compile(r"<proposals>(.*?)</proposals>", re.DOTALL | re.IGNORECASE)


def extract_ai_proposals(text: str) -> tuple[str, list[dict[str, Any]], int]:
    """Split model output into (visible text, valid payloads, rejected count).

    The block is always removed from the visible text, valid or not. Each
    entry is a flat object; `kind`+`name` describe an entity, an optional
    `secret` becomes a DM-only fact on approval. Invalid entries are dropped.
    """
    payloads: list[dict[str, Any]] = []
    rejected = 0
    blocks = _BLOCK.findall(text)
    visible = _BLOCK.sub("", text).strip()
    # An unterminated block at the end (truncated output) is hidden too.
    if "<proposals>" in visible.lower():
        visible = visible[: visible.lower().index("<proposals>")].rstrip()
    for block in blocks:
        try:
            items = json.loads(block.strip())
        except ValueError:
            rejected += 1
            continue
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            rejected += 1
            continue
        for item in items:
            if len(payloads) >= MAX_AI_PROPOSALS:
                rejected += 1
                continue
            if not isinstance(item, dict):
                rejected += 1
                continue
            try:
                # The model never chooses visibility: what it proposes starts
                # DM-only, and only a DM's `reveal` shows it to players.
                payloads.append(validate({**item, "op": "upsert_entity", "visibility": "dm"}))
            except ProposalError:
                rejected += 1
    return visible, payloads, rejected
