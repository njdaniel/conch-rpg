"""CampaignStore: every read and write of campaign memory.

Rules every method follows:
  * It takes a campaign_id and touches only that campaign's rows.
  * Content reads take an Audience and filter by it in SQL.
  * Changes to canon happen only in apply_proposal / reveal, and each writes
    a canon_log row in the same transaction.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from conch_rpg.config import CampaignConfig
from conch_rpg.memory import proposals as P
from conch_rpg.memory.visibility import Audience


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class Campaign:
    id: int
    slug: str
    name: str
    ruleset: str


@dataclass(frozen=True)
class Binding:
    channel: str
    campaign: Campaign
    mode: str


@dataclass(frozen=True)
class Entity:
    id: int
    kind: str
    name: str
    summary: str
    details: dict[str, str]
    visibility: str
    updated_at: str


@dataclass(frozen=True)
class Fact:
    id: int
    entity_id: int | None
    text: str
    visibility: str


@dataclass(frozen=True)
class Proposal:
    id: int
    campaign_id: int
    author_id: int
    origin: str
    title: str
    payload: dict[str, Any]
    status: str
    created_at: str
    decision_note: str


class StoreError(Exception):
    """A refusal a person should see (not found, not allowed, conflict)."""


class CampaignStore:
    def __init__(self, conn: sqlite3.Connection, clock: Callable[[], str] = _now) -> None:
        self.conn = conn
        self._clock = clock

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield self.conn
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")

    # ------------------------------------------------------------------ config sync

    def sync_campaigns(self, campaigns: Sequence[CampaignConfig]) -> None:
        """Make bindings and DM rosters match config exactly. Content is never deleted."""
        now = self._clock()
        with self.tx() as c:
            c.execute("DELETE FROM channel_bindings")
            c.execute("DELETE FROM campaign_dms")
            for cfg in campaigns:
                c.execute(
                    "INSERT INTO campaigns (slug, name, ruleset, created_at) VALUES (?,?,?,?) "
                    "ON CONFLICT(slug) DO UPDATE SET name = excluded.name, "
                    "ruleset = excluded.ruleset",
                    (cfg.slug, cfg.name, cfg.ruleset, now),
                )
                cid = c.execute("SELECT id FROM campaigns WHERE slug = ?", (cfg.slug,)).fetchone()[
                    0
                ]
                for dm in cfg.dms:
                    c.execute("INSERT INTO campaign_dms VALUES (?, ?)", (cid, dm))
                for b in cfg.channels:
                    c.execute(
                        "INSERT INTO channel_bindings VALUES (?, ?, ?)", (b.channel, cid, b.mode)
                    )

    def campaign(self, slug: str) -> Campaign | None:
        row = self.conn.execute("SELECT * FROM campaigns WHERE slug = ?", (slug,)).fetchone()
        return Campaign(row["id"], row["slug"], row["name"], row["ruleset"]) if row else None

    def binding(self, channel: str) -> Binding | None:
        row = self.conn.execute(
            "SELECT b.channel, b.mode, c.id, c.slug, c.name, c.ruleset FROM channel_bindings b "
            "JOIN campaigns c ON c.id = b.campaign_id WHERE b.channel = ?",
            (channel,),
        ).fetchone()
        if row is None:
            return None
        return Binding(
            row["channel"],
            Campaign(row["id"], row["slug"], row["name"], row["ruleset"]),
            row["mode"],
        )

    def is_dm(self, campaign_id: int, principal_id: int) -> bool:
        return (
            self.conn.execute(
                "SELECT 1 FROM campaign_dms WHERE campaign_id = ? AND principal_id = ?",
                (campaign_id, principal_id),
            ).fetchone()
            is not None
        )

    def dm_ids(self, campaign_id: int) -> set[int]:
        rows = self.conn.execute(
            "SELECT principal_id FROM campaign_dms WHERE campaign_id = ?", (campaign_id,)
        )
        return {r[0] for r in rows}

    # ------------------------------------------------------------------ reads (audience-filtered)

    @staticmethod
    def _entity(row: sqlite3.Row) -> Entity:
        return Entity(
            row["id"],
            row["kind"],
            row["name"],
            row["summary"],
            json.loads(row["details"]),
            row["visibility"],
            row["updated_at"],
        )

    def entities(
        self, campaign_id: int, audience: Audience, kind: str | None = None
    ) -> list[Entity]:
        sql = (
            f"SELECT * FROM entities WHERE campaign_id = ? "
            f"AND visibility IN ({audience.placeholders()})"
        )
        args: list[Any] = [campaign_id, *audience.levels]
        if kind:
            sql += " AND kind = ?"
            args.append(kind)
        sql += " ORDER BY kind, name_key"
        return [self._entity(r) for r in self.conn.execute(sql, args)]

    def find_entity(
        self, campaign_id: int, audience: Audience, kind: str, name: str
    ) -> Entity | None:
        row = self.conn.execute(
            f"SELECT * FROM entities WHERE campaign_id = ? AND kind = ? AND name_key = ? "
            f"AND visibility IN ({audience.placeholders()})",
            (campaign_id, kind, P.name_key(name), *audience.levels),
        ).fetchone()
        return self._entity(row) if row else None

    def facts(self, campaign_id: int, audience: Audience) -> list[Fact]:
        """Facts the audience may see. A fact about an entity the audience cannot
        see is hidden too, even if the fact itself is marked for players."""
        rows = self.conn.execute(
            f"SELECT f.* FROM facts f LEFT JOIN entities e "
            f"ON e.campaign_id = f.campaign_id AND e.id = f.entity_id "
            f"WHERE f.campaign_id = ? AND f.visibility IN ({audience.placeholders()}) "
            f"AND (f.entity_id IS NULL OR e.visibility IN ({audience.placeholders()})) "
            f"ORDER BY f.id",
            (campaign_id, *audience.levels, *audience.levels),
        )
        return [Fact(r["id"], r["entity_id"], r["text"], r["visibility"]) for r in rows]

    def relationships(self, campaign_id: int, audience: Audience) -> list[dict[str, Any]]:
        ph = audience.placeholders()
        rows = self.conn.execute(
            f"SELECT r.kind, r.description, r.from_entity, r.to_entity, r.visibility, "
            f"a.name AS from_name, b.name AS to_name FROM relationships r "
            f"JOIN entities a ON a.campaign_id = r.campaign_id AND a.id = r.from_entity "
            f"JOIN entities b ON b.campaign_id = r.campaign_id AND b.id = r.to_entity "
            f"WHERE r.campaign_id = ? AND r.visibility IN ({ph}) "
            f"AND a.visibility IN ({ph}) AND b.visibility IN ({ph}) ORDER BY r.id",
            (campaign_id, *audience.levels, *audience.levels, *audience.levels),
        )
        return [dict(r) for r in rows]

    def timeline(self, campaign_id: int, audience: Audience, limit: int = 50) -> list[sqlite3.Row]:
        return self.conn.execute(
            f"SELECT * FROM (SELECT * FROM timeline WHERE campaign_id = ? "
            f"AND visibility IN ({audience.placeholders()}) ORDER BY id DESC LIMIT ?) "
            f"ORDER BY id",
            (campaign_id, *audience.levels, limit),
        ).fetchall()

    def events(self, campaign_id: int, audience: Audience, limit: int = 20) -> list[sqlite3.Row]:
        return self.conn.execute(
            f"SELECT * FROM (SELECT * FROM events WHERE campaign_id = ? "
            f"AND visibility IN ({audience.placeholders()}) ORDER BY id DESC LIMIT ?) "
            f"ORDER BY id",
            (campaign_id, *audience.levels, limit),
        ).fetchall()

    def sessions(self, campaign_id: int, limit: int = 3) -> list[sqlite3.Row]:
        """Recent sessions. Titles and summaries are player-visible records."""
        return self.conn.execute(
            "SELECT * FROM (SELECT * FROM sessions WHERE campaign_id = ? "
            "ORDER BY number DESC LIMIT ?) ORDER BY number",
            (campaign_id, limit),
        ).fetchall()

    def current_session(self, campaign_id: int) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.conn.execute(
            "SELECT * FROM sessions WHERE campaign_id = ? AND ended_at IS NULL "
            "ORDER BY number DESC LIMIT 1",
            (campaign_id,),
        ).fetchone()
        return row

    def counts(self, campaign_id: int) -> dict[str, int]:
        q = self.conn.execute
        return {
            "entities": q(
                "SELECT COUNT(*) FROM entities WHERE campaign_id = ?", (campaign_id,)
            ).fetchone()[0],
            "facts": q(
                "SELECT COUNT(*) FROM facts WHERE campaign_id = ?", (campaign_id,)
            ).fetchone()[0],
            "pending": q(
                "SELECT COUNT(*) FROM proposals WHERE campaign_id = ? AND status = 'pending'",
                (campaign_id,),
            ).fetchone()[0],
            "sessions": q(
                "SELECT COUNT(*) FROM sessions WHERE campaign_id = ?", (campaign_id,)
            ).fetchone()[0],
        }

    # ------------------------------------------------------------------ proposals

    def create_proposal(
        self,
        campaign_id: int,
        author_id: int,
        payload: dict[str, Any],
        *,
        origin: str = "human",
        source_channel: str = "",
        source_message_id: int = 0,
    ) -> int:
        clean = P.validate(payload)
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO proposals (campaign_id, author_id, origin, title, payload, "
                "source_channel, source_message_id, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (
                    campaign_id,
                    author_id,
                    origin,
                    P.title(clean),
                    P.dumps(clean),
                    source_channel,
                    source_message_id,
                    self._clock(),
                ),
            )
            return int(cur.lastrowid or 0)

    def proposal(self, campaign_id: int, proposal_id: int) -> Proposal | None:
        row = self.conn.execute(
            "SELECT * FROM proposals WHERE campaign_id = ? AND id = ?", (campaign_id, proposal_id)
        ).fetchone()
        return self._proposal(row) if row else None

    @staticmethod
    def _proposal(row: sqlite3.Row) -> Proposal:
        return Proposal(
            row["id"],
            row["campaign_id"],
            row["author_id"],
            row["origin"],
            row["title"],
            json.loads(row["payload"]),
            row["status"],
            row["created_at"],
            row["decision_note"],
        )

    def proposals(
        self, campaign_id: int, status: str = "pending", limit: int = 25
    ) -> list[Proposal]:
        rows = self.conn.execute(
            "SELECT * FROM proposals WHERE campaign_id = ? AND status = ? ORDER BY id LIMIT ?",
            (campaign_id, status, limit),
        )
        return [self._proposal(r) for r in rows]

    def vote(
        self,
        campaign_id: int,
        proposal_id: int,
        voter_id: int,
        vote: str,
        *,
        required: int = 1,
        allow_self: bool = True,
        note: str = "",
    ) -> tuple[str, int]:
        """Record a DM's vote. Returns (resulting status, approvals so far).

        A single reject rejects. Approval applies the change to canon when the
        number of distinct approving DMs reaches `required`.
        """
        if vote not in ("approve", "reject"):
            raise ValueError(vote)
        with self.tx() as c:
            row = c.execute(
                "SELECT * FROM proposals WHERE campaign_id = ? AND id = ?",
                (campaign_id, proposal_id),
            ).fetchone()
            if row is None:
                raise StoreError(f"there is no proposal #{proposal_id} in this campaign")
            if row["status"] != "pending":
                raise StoreError(f"proposal #{proposal_id} is already {row['status']}")
            if vote == "approve" and not allow_self and row["author_id"] == voter_id:
                raise StoreError("this campaign needs another DM to approve your own proposal")
            now = self._clock()
            c.execute(
                "INSERT INTO proposal_votes VALUES (?,?,?,?) "
                "ON CONFLICT(proposal_id, principal_id) "
                "DO UPDATE SET vote = excluded.vote, at = excluded.at",
                (proposal_id, voter_id, vote, now),
            )
            if vote == "reject":
                c.execute(
                    "UPDATE proposals SET status = 'rejected', decided_by = ?, decided_at = ?, "
                    "decision_note = ? WHERE id = ?",
                    (voter_id, now, note[:500], proposal_id),
                )
                return "rejected", 0
            approvals = c.execute(
                "SELECT COUNT(*) FROM proposal_votes WHERE proposal_id = ? AND vote = 'approve'",
                (proposal_id,),
            ).fetchone()[0]
            if approvals < required:
                return "pending", int(approvals)
            payload = P.validate(json.loads(row["payload"]))
            self._apply(c, campaign_id, payload, voter_id, proposal_id, now)
            c.execute(
                "UPDATE proposals SET status = 'approved', decided_by = ?, decided_at = ?, "
                "decision_note = ? WHERE id = ?",
                (voter_id, now, note[:500], proposal_id),
            )
            return "approved", int(approvals)

    def supersede(
        self,
        campaign_id: int,
        proposal_id: int,
        author_id: int,
        new_payload: dict[str, Any],
        *,
        source_channel: str = "",
        source_message_id: int = 0,
    ) -> int:
        """Revise: a new pending proposal replaces a pending one."""
        old = self.proposal(campaign_id, proposal_id)
        if old is None:
            raise StoreError(f"there is no proposal #{proposal_id} in this campaign")
        if old.status != "pending":
            raise StoreError(f"proposal #{proposal_id} is already {old.status}")
        new_id = self.create_proposal(
            campaign_id,
            author_id,
            new_payload,
            source_channel=source_channel,
            source_message_id=source_message_id,
        )
        with self.tx() as c:
            c.execute(
                "UPDATE proposals SET status = 'superseded', superseded_by = ? "
                "WHERE id = ? AND campaign_id = ? AND status = 'pending'",
                (new_id, proposal_id, campaign_id),
            )
        return new_id

    # ------------------------------------------------------------------ applying to canon

    def _entity_id(
        self,
        c: sqlite3.Connection,
        campaign_id: int,
        ref: dict[str, str],
        *,
        create: bool,
        now: str,
    ) -> int:
        key = P.name_key(ref["name"])
        row = c.execute(
            "SELECT id FROM entities WHERE campaign_id = ? AND kind = ? AND name_key = ?",
            (campaign_id, ref["kind"], key),
        ).fetchone()
        if row:
            return int(row[0])
        if not create:
            raise StoreError(f"no {ref['kind']} named {ref['name']!r} in canon yet")
        cur = c.execute(
            "INSERT INTO entities (campaign_id, kind, name, name_key, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?)",
            (campaign_id, ref["kind"], ref["name"], key, now, now),
        )
        return int(cur.lastrowid or 0)

    def _apply(
        self,
        c: sqlite3.Connection,
        campaign_id: int,
        p: dict[str, Any],
        actor: int,
        proposal_id: int | None,
        now: str,
    ) -> None:
        op = p["op"]
        if op == "upsert_entity":
            key = P.name_key(p["name"])
            row = c.execute(
                "SELECT id, details, summary FROM entities WHERE campaign_id = ? AND kind = ? "
                "AND name_key = ?",
                (campaign_id, p["kind"], key),
            ).fetchone()
            if row is None:
                cur = c.execute(
                    "INSERT INTO entities (campaign_id, kind, name, name_key, summary, details, "
                    "visibility, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (
                        campaign_id,
                        p["kind"],
                        p["name"],
                        key,
                        p["summary"],
                        json.dumps(p["details"], sort_keys=True),
                        p["visibility"],
                        now,
                        now,
                    ),
                )
                entity_id = int(cur.lastrowid or 0)
                action = "entity_created"
            else:
                entity_id = int(row["id"])
                details = {**json.loads(row["details"]), **p["details"]}
                # Updating never changes visibility; that is `reveal`'s job.
                c.execute(
                    "UPDATE entities SET summary = ?, details = ?, revision = revision + 1, "
                    "updated_at = ? WHERE id = ? AND campaign_id = ?",
                    (
                        p["summary"] or row["summary"],
                        json.dumps(details, sort_keys=True),
                        now,
                        entity_id,
                        campaign_id,
                    ),
                )
                action = "entity_updated"
            if p["secret"]:
                c.execute(
                    "INSERT INTO facts (campaign_id, entity_id, text, visibility, proposal_id, "
                    "created_at) VALUES (?,?,?,'dm',?,?)",
                    (campaign_id, entity_id, p["secret"], proposal_id, now),
                )
            detail = f"{p['kind']}:{p['name']}"
        elif op == "add_fact":
            entity_id_or_none = (
                self._entity_id(c, campaign_id, p["entity"], create=False, now=now)
                if p["entity"]
                else None
            )
            c.execute(
                "INSERT INTO facts (campaign_id, entity_id, text, visibility, proposal_id, "
                "created_at) VALUES (?,?,?,?,?,?)",
                (campaign_id, entity_id_or_none, p["text"], p["visibility"], proposal_id, now),
            )
            action, detail = "fact_added", P.title(p)
        elif op == "add_relationship":
            a = self._entity_id(c, campaign_id, p["from"], create=False, now=now)
            b = self._entity_id(c, campaign_id, p["to"], create=False, now=now)
            c.execute(
                "INSERT INTO relationships (campaign_id, from_entity, to_entity, kind, "
                "description, visibility, created_at) VALUES (?,?,?,?,?,?,?)",
                (campaign_id, a, b, p["kind"], p["description"], p["visibility"], now),
            )
            action, detail = "relationship_added", P.title(p)
        elif op == "add_timeline":
            c.execute(
                "INSERT INTO timeline (campaign_id, at_label, text, visibility, created_at) "
                "VALUES (?,?,?,?,?)",
                (campaign_id, p["when"], p["text"], p["visibility"], now),
            )
            action, detail = "timeline_added", p["when"]
        elif op == "session_summary":
            cur = c.execute(
                "UPDATE sessions SET summary = ? WHERE campaign_id = ? AND number = ?",
                (p["summary"], campaign_id, p["session"]),
            )
            if cur.rowcount != 1:
                raise StoreError(f"there is no session {p['session']}")
            action, detail = "session_summarized", str(p["session"])
        else:  # pragma: no cover - validate() rejects unknown ops
            raise StoreError(f"unknown op {op}")
        c.execute(
            "INSERT INTO canon_log (campaign_id, proposal_id, actor_id, action, detail, at) "
            "VALUES (?,?,?,?,?,?)",
            (campaign_id, proposal_id, actor, action, detail[:300], now),
        )

    def reveal(self, campaign_id: int, actor: int, kind: str, name: str) -> Entity:
        """Make an entity (not its secrets) visible to players."""
        now = self._clock()
        with self.tx() as c:
            cur = c.execute(
                "UPDATE entities SET visibility = 'players', updated_at = ? "
                "WHERE campaign_id = ? AND kind = ? AND name_key = ?",
                (now, campaign_id, kind, P.name_key(name)),
            )
            if cur.rowcount != 1:
                raise StoreError(f"no {kind} named {name!r} in canon")
            c.execute(
                "INSERT INTO canon_log (campaign_id, actor_id, action, detail, at) "
                "VALUES (?,?,?,?,?)",
                (campaign_id, actor, "entity_revealed", f"{kind}:{name}"[:300], now),
            )
        entity = self.find_entity(campaign_id, Audience.DM, kind, name)
        assert entity is not None
        return entity

    # ------------------------------------------------------------------ sessions and events

    def start_session(self, campaign_id: int, title: str) -> int:
        with self.tx() as c:
            if c.execute(
                "SELECT 1 FROM sessions WHERE campaign_id = ? AND ended_at IS NULL", (campaign_id,)
            ).fetchone():
                raise StoreError("a session is already running; end it first")
            number = c.execute(
                "SELECT COALESCE(MAX(number), 0) + 1 FROM sessions WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()[0]
            c.execute(
                "INSERT INTO sessions (campaign_id, number, title, started_at) VALUES (?,?,?,?)",
                (campaign_id, number, title, self._clock()),
            )
            return int(number)

    def end_session(self, campaign_id: int) -> int:
        with self.tx() as c:
            row = c.execute(
                "SELECT number FROM sessions WHERE campaign_id = ? AND ended_at IS NULL",
                (campaign_id,),
            ).fetchone()
            if row is None:
                raise StoreError("no session is running")
            c.execute(
                "UPDATE sessions SET ended_at = ? WHERE campaign_id = ? AND number = ?",
                (self._clock(), campaign_id, row[0]),
            )
            return int(row[0])

    def log_event(self, campaign_id: int, author_id: int, text: str, visibility: str) -> int:
        text = P.clean_text(text, "event")
        if visibility not in P.VISIBILITIES:
            raise ValueError(visibility)
        session = self.current_session(campaign_id)
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO events (campaign_id, session_id, text, visibility, author_id, "
                "created_at) VALUES (?,?,?,?,?,?)",
                (
                    campaign_id,
                    session["id"] if session else None,
                    text,
                    visibility,
                    author_id,
                    self._clock(),
                ),
            )
            return int(cur.lastrowid or 0)

    # ------------------------------------------------------------------ bot bookkeeping

    def cursor(self, channel: str) -> int | None:
        row = self.conn.execute(
            "SELECT last_message_id FROM channel_cursors WHERE channel = ?", (channel,)
        ).fetchone()
        return int(row[0]) if row else None

    def set_cursor(self, channel: str, message_id: int) -> None:
        self.conn.execute(
            "INSERT INTO channel_cursors VALUES (?,?,?) ON CONFLICT(channel) DO UPDATE SET "
            "last_message_id = MAX(last_message_id, excluded.last_message_id), "
            "updated_at = excluded.updated_at",
            (channel, message_id, self._clock()),
        )

    def reset_cursor(self, channel: str, message_id: int) -> None:
        """Move a cursor backwards; only for a channel whose history went back.

        Trigger records past the new cursor belong to messages that no longer
        exist; their ids may be reused, so they are dropped with it.
        """
        with self.tx() as c:
            c.execute(
                "UPDATE channel_cursors SET last_message_id = ?, updated_at = ? WHERE channel = ?",
                (message_id, self._clock(), channel),
            )
            c.execute(
                "DELETE FROM triggers WHERE channel = ? AND message_id > ?", (channel, message_id)
            )

    def claim_trigger(self, channel: str, message_id: int, thread_root_id: int) -> bool:
        """Claim a message to act on. False if it was ever claimed (at-most-once)."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO triggers (channel, message_id, thread_root_id, status, at) "
            "VALUES (?,?,?,'claimed',?)",
            (channel, message_id, thread_root_id, self._clock()),
        )
        return cur.rowcount == 1

    def finish_trigger(
        self, channel: str, message_id: int, status: str, reply_message_id: int | None = None
    ) -> None:
        self.conn.execute(
            "UPDATE triggers SET status = ?, reply_message_id = ? WHERE channel = ? "
            "AND message_id = ?",
            (status, reply_message_id, channel, message_id),
        )

    def bot_replied_in_thread(self, channel: str, thread_root_id: int) -> bool:
        return (
            self.conn.execute(
                "SELECT 1 FROM triggers WHERE channel = ? AND thread_root_id = ? "
                "AND status = 'replied' LIMIT 1",
                (channel, thread_root_id),
            ).fetchone()
            is not None
        )

    # ------------------------------------------------------------------ export

    def export(self, campaign_id: int) -> dict[str, Any]:
        """Everything for one campaign, DM-only content included. Local use only."""

        def rows(sql: str) -> list[dict[str, Any]]:
            return [dict(r) for r in self.conn.execute(sql, (campaign_id,))]

        return {
            "entities": rows("SELECT * FROM entities WHERE campaign_id = ? ORDER BY id"),
            "facts": rows("SELECT * FROM facts WHERE campaign_id = ? ORDER BY id"),
            "relationships": rows("SELECT * FROM relationships WHERE campaign_id = ? ORDER BY id"),
            "timeline": rows("SELECT * FROM timeline WHERE campaign_id = ? ORDER BY id"),
            "sessions": rows("SELECT * FROM sessions WHERE campaign_id = ? ORDER BY number"),
            "events": rows("SELECT * FROM events WHERE campaign_id = ? ORDER BY id"),
            "proposals": rows("SELECT * FROM proposals WHERE campaign_id = ? ORDER BY id"),
            "canon_log": rows("SELECT * FROM canon_log WHERE campaign_id = ? ORDER BY id"),
        }
