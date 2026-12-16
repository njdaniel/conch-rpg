"""SQLite connection and schema migrations.

Isolation is enforced in the schema, not only in queries: every content table
carries campaign_id, and every reference to an entity is a composite foreign
key (campaign_id, entity_id), so a row in one campaign cannot point at another
campaign's entity even through a bug in the query layer.

Visibility is a column on every content row: 'dm' (DM-only) or 'players'.
"""

from __future__ import annotations

import contextlib
import sqlite3
from pathlib import Path

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE campaigns (
        id          INTEGER PRIMARY KEY,
        slug        TEXT NOT NULL UNIQUE,
        name        TEXT NOT NULL,
        ruleset     TEXT NOT NULL,
        created_at  TEXT NOT NULL
    );

    -- Synced from config on every start: config is the authority for bindings and DMs.
    CREATE TABLE channel_bindings (
        channel     TEXT PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        mode        TEXT NOT NULL CHECK (mode IN ('workshop', 'assistant', 'play'))
    );

    CREATE TABLE campaign_dms (
        campaign_id  INTEGER NOT NULL REFERENCES campaigns(id),
        principal_id INTEGER NOT NULL,
        PRIMARY KEY (campaign_id, principal_id)
    );

    CREATE TABLE entities (
        id          INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        kind        TEXT NOT NULL,
        name        TEXT NOT NULL,
        name_key    TEXT NOT NULL,
        summary     TEXT NOT NULL DEFAULT '',
        details     TEXT NOT NULL DEFAULT '{}',
        visibility  TEXT NOT NULL DEFAULT 'dm' CHECK (visibility IN ('dm', 'players')),
        revision    INTEGER NOT NULL DEFAULT 1,
        created_at  TEXT NOT NULL,
        updated_at  TEXT NOT NULL,
        UNIQUE (campaign_id, kind, name_key),
        UNIQUE (campaign_id, id)
    );

    CREATE TABLE facts (
        id          INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        entity_id   INTEGER,
        text        TEXT NOT NULL,
        visibility  TEXT NOT NULL CHECK (visibility IN ('dm', 'players')),
        proposal_id INTEGER,
        created_at  TEXT NOT NULL,
        FOREIGN KEY (campaign_id, entity_id) REFERENCES entities(campaign_id, id)
    );

    CREATE TABLE relationships (
        id          INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        from_entity INTEGER NOT NULL,
        to_entity   INTEGER NOT NULL,
        kind        TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        visibility  TEXT NOT NULL CHECK (visibility IN ('dm', 'players')),
        created_at  TEXT NOT NULL,
        FOREIGN KEY (campaign_id, from_entity) REFERENCES entities(campaign_id, id),
        FOREIGN KEY (campaign_id, to_entity) REFERENCES entities(campaign_id, id)
    );

    CREATE TABLE timeline (
        id          INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        at_label    TEXT NOT NULL,
        text        TEXT NOT NULL,
        visibility  TEXT NOT NULL CHECK (visibility IN ('dm', 'players')),
        created_at  TEXT NOT NULL
    );

    CREATE TABLE sessions (
        id          INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        number      INTEGER NOT NULL,
        title       TEXT NOT NULL DEFAULT '',
        summary     TEXT NOT NULL DEFAULT '',
        started_at  TEXT NOT NULL,
        ended_at    TEXT,
        UNIQUE (campaign_id, number)
    );

    CREATE TABLE events (
        id          INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        session_id  INTEGER REFERENCES sessions(id),
        text        TEXT NOT NULL,
        visibility  TEXT NOT NULL CHECK (visibility IN ('dm', 'players')),
        author_id   INTEGER NOT NULL,
        created_at  TEXT NOT NULL
    );

    -- Brainstorming lives here until a DM approves it. Nothing here is canon.
    CREATE TABLE proposals (
        id                INTEGER PRIMARY KEY,
        campaign_id       INTEGER NOT NULL REFERENCES campaigns(id),
        author_id         INTEGER NOT NULL,
        origin            TEXT NOT NULL CHECK (origin IN ('human', 'ai')),
        title             TEXT NOT NULL,
        payload           TEXT NOT NULL,
        status            TEXT NOT NULL DEFAULT 'pending'
                          CHECK (status IN ('pending', 'approved', 'rejected', 'superseded')),
        source_channel    TEXT NOT NULL DEFAULT '',
        source_message_id INTEGER NOT NULL DEFAULT 0,
        superseded_by     INTEGER REFERENCES proposals(id),
        decided_by        INTEGER,
        decided_at        TEXT,
        decision_note     TEXT NOT NULL DEFAULT '',
        created_at        TEXT NOT NULL
    );
    CREATE INDEX proposals_pending ON proposals (campaign_id, status);

    CREATE TABLE proposal_votes (
        proposal_id  INTEGER NOT NULL REFERENCES proposals(id),
        principal_id INTEGER NOT NULL,
        vote         TEXT NOT NULL CHECK (vote IN ('approve', 'reject')),
        at           TEXT NOT NULL,
        PRIMARY KEY (proposal_id, principal_id)
    );

    -- Append-only record of every change to canon.
    CREATE TABLE canon_log (
        id          INTEGER PRIMARY KEY,
        campaign_id INTEGER NOT NULL REFERENCES campaigns(id),
        proposal_id INTEGER REFERENCES proposals(id),
        actor_id    INTEGER NOT NULL,
        action      TEXT NOT NULL,
        detail      TEXT NOT NULL,
        at          TEXT NOT NULL
    );
    CREATE TRIGGER canon_log_no_update BEFORE UPDATE ON canon_log
        BEGIN SELECT RAISE(ABORT, 'canon_log is append-only'); END;
    CREATE TRIGGER canon_log_no_delete BEFORE DELETE ON canon_log
        BEGIN SELECT RAISE(ABORT, 'canon_log is append-only'); END;

    -- Where the bot has read up to, per channel: survives restarts.
    CREATE TABLE channel_cursors (
        channel         TEXT PRIMARY KEY,
        last_message_id INTEGER NOT NULL,
        updated_at      TEXT NOT NULL
    );

    -- One row per message the bot acted on: at-most-once replies across restarts.
    CREATE TABLE triggers (
        channel          TEXT NOT NULL,
        message_id       INTEGER NOT NULL,
        thread_root_id   INTEGER NOT NULL,
        status           TEXT NOT NULL
                         CHECK (status IN ('claimed', 'replied', 'dropped', 'failed')),
        reply_message_id INTEGER,
        at               TEXT NOT NULL,
        PRIMARY KEY (channel, message_id)
    );
    CREATE INDEX triggers_threads ON triggers (channel, thread_root_id);
    """,
]


def connect(path: Path | str) -> sqlite3.Connection:
    """Open (creating if needed) and migrate the database."""
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(str(path), isolation_level=None)  # explicit transactions
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if str(path) != ":memory:":
        conn.execute("PRAGMA journal_mode = WAL")
        with contextlib.suppress(OSError):
            Path(path).chmod(0o600)
    migrate(conn)
    return conn


def migrate(conn: sqlite3.Connection) -> int:
    version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    if version > len(MIGRATIONS):
        raise RuntimeError(
            f"database schema v{version} is newer than this conch-rpg (v{len(MIGRATIONS)})"
        )
    for index in range(version, len(MIGRATIONS)):
        conn.execute("BEGIN IMMEDIATE")
        try:
            for statement in _split(MIGRATIONS[index]):
                conn.execute(statement)
            conn.execute(f"PRAGMA user_version = {index + 1}")
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return len(MIGRATIONS)


def _split(script: str) -> list[str]:
    """Split a migration into statements, keeping trigger bodies whole."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("--") and not buffer.strip():
            continue
        buffer += line
        if sqlite3.complete_statement(buffer):
            if buffer.strip():
                statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        statements.append(buffer.strip())
    return statements
