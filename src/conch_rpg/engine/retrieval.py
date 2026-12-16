"""Choose which campaign memory goes into a prompt.

Not the whole database: entities are scored against the request and the
recent conversation, then rendered best-first until a character budget is
spent. The audience filter is applied by the store before scoring, so
DM-only content cannot be selected for a player audience.

Scoring is deliberately simple and deterministic (names, then word overlap,
then recency). Embeddings or FTS5 can replace `score_entity` later without
touching callers.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from conch_rpg.memory.store import CampaignStore, Entity, Fact
from conch_rpg.memory.visibility import Audience

_WORD = re.compile(r"[\w']+")
_STOP = frozenset(
    (
        "the",
        "and",
        "for",
        "are",
        "but",
        "not",
        "you",
        "your",
        "with",
        "this",
        "that",
        "from",
        "they",
        "them",
        "have",
        "has",
        "had",
        "was",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "how",
        "can",
        "could",
        "would",
        "should",
        "will",
        "about",
        "into",
        "over",
        "under",
        "there",
        "their",
        "then",
        "than",
        "just",
        "like",
        "some",
        "any",
        "all",
        "our",
        "out",
        "its",
        "it's",
        "his",
        "her",
        "him",
        "she",
        "he",
    )
)
ALWAYS_KINDS = ("world",)


def words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.casefold()) if len(w) > 2 and w not in _STOP}


def score_entity(entity: Entity, facts: list[Fact], query: str, query_words: set[str]) -> float:
    if entity.kind in ALWAYS_KINDS:
        return 1000.0
    score = 0.0
    folded = query.casefold()
    name = entity.name.casefold()
    if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", folded):
        score += 20
    name_words = words(entity.name)
    score += 4 * len(name_words & query_words)
    body = " ".join([entity.summary, *entity.details.values(), *(f.text for f in facts)])
    score += min(5, len(words(body) & query_words))
    if entity.kind == "quest":
        score += 0.5
    return score


@dataclass(frozen=True)
class Selection:
    text: str
    entity_ids: tuple[int, ...]


def select_context(
    store: CampaignStore,
    campaign_id: int,
    audience: Audience,
    query: str,
    budget_chars: int,
) -> Selection:
    entities = store.entities(campaign_id, audience)
    facts = store.facts(campaign_id, audience)
    by_entity: dict[int | None, list[Fact]] = {}
    for f in facts:
        by_entity.setdefault(f.entity_id, []).append(f)

    qwords = words(query)
    scored = sorted(
        ((score_entity(e, by_entity.get(e.id, []), query, qwords), e) for e in entities),
        key=lambda pair: (-pair[0], pair[1].updated_at),
        reverse=False,
    )
    sections: list[str] = []
    used = 0
    chosen: list[int] = []

    def add(block: str) -> bool:
        nonlocal used
        if used + len(block) > budget_chars:
            return False
        sections.append(block)
        used += len(block)
        return True

    # Relevant entities first; zero-score ones only fill leftover space.
    for score, entity in scored:
        block = render_entity(entity, by_entity.get(entity.id, []), audience)
        if score <= 0 and used > budget_chars * 0.6:
            break
        if add(block):
            chosen.append(entity.id)

    general = by_entity.get(None, [])
    if general:
        lines = [_fact_line(f, audience) for f in general[-15:]]
        add("General lore:\n" + "\n".join(lines))

    chosen_set = set(chosen)
    rels = [
        r
        for r in store.relationships(campaign_id, audience)
        if r["from_entity"] in chosen_set and r["to_entity"] in chosen_set
    ]
    if rels:
        add(
            "Relationships:\n"
            + "\n".join(
                f"- {r['from_name']} {r['kind']} {r['to_name']}"
                + (f": {r['description']}" if r["description"] else "")
                + (" [DM ONLY]" if r["visibility"] == "dm" and audience is Audience.DM else "")
                for r in rels
            )
        )

    timeline = store.timeline(campaign_id, audience, limit=12)
    if timeline:
        add("Timeline:\n" + "\n".join(f"- {t['at_label']}: {t['text']}" for t in timeline))

    sessions = store.sessions(campaign_id, limit=2)
    if sessions:
        add(
            "Sessions:\n"
            + "\n".join(
                f"- Session {s['number']}{': ' + s['title'] if s['title'] else ''}"
                + (" (running)" if s["ended_at"] is None else "")
                + (f" — {s['summary']}" if s["summary"] else "")
                for s in sessions
            )
        )

    events = store.events(campaign_id, audience, limit=10)
    if events:
        add("Recent campaign events:\n" + "\n".join(f"- {e['text']}" for e in events))

    return Selection(text="\n\n".join(sections), entity_ids=tuple(chosen))


def _fact_line(f: Fact, audience: Audience) -> str:
    tag = " [DM ONLY]" if f.visibility == "dm" and audience is Audience.DM else ""
    return f"  - {f.text}{tag}"


def render_entity(entity: Entity, facts: list[Fact], audience: Audience) -> str:
    hidden = (
        " (not yet revealed to players)"
        if (entity.visibility == "dm" and audience is Audience.DM)
        else ""
    )
    lines = [f"[{entity.kind}] {entity.name}{hidden}"]
    if entity.summary:
        lines.append(f"  {entity.summary}")
    # Details (personality, motivations, ...) are DM working notes. Revealing an
    # entity shows players its summary and player facts, never its details.
    if audience is Audience.DM:
        for key, value in sorted(entity.details.items()):
            lines.append(f"  {key.replace('_', ' ')}: {value}")
    lines.extend(_fact_line(f, audience) for f in facts)
    return "\n".join(lines)
