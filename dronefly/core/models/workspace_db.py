from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
import sqlite3
from typing import Optional

import attrs

SCHEMA_VERSION = 5
ScopeKey = tuple[str, str]


def utcnow_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


class AliasKind(str, Enum):
    """Portable named mappings scoped to a particular scope."""

    PLACE = "place"
    PROJECT = "project"
    EVENT = "event"
    KEYWORD = "keyword"


class MembershipRole(str, Enum):
    """Policy-neutral tag/token role within a scope."""

    MEMBER = "member"
    PARTICIPANT = "participant"
    MANAGER = "manager"


SCHEMA_V5_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS schema_meta (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    schema_version INTEGER NOT NULL DEFAULT 5,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scopes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    namespace TEXT NOT NULL,
    key TEXT NOT NULL,
    label TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (namespace, key)
);

CREATE TABLE IF NOT EXISTS scope_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    target_scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    relation TEXT NOT NULL DEFAULT 'inherits',
    priority INTEGER NOT NULL DEFAULT 0,
    UNIQUE (source_scope_id, target_scope_id, relation)
);

CREATE TABLE IF NOT EXISTS scoped_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (scope_id, name)
);

CREATE TABLE IF NOT EXISTS scoped_aliases (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    alias TEXT NOT NULL,
    target_id INTEGER,
    target_slug TEXT,
    metadata_json TEXT,
    UNIQUE (scope_id, kind, alias)
);

CREATE TABLE IF NOT EXISTS user_profiles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_scope_id INTEGER NOT NULL UNIQUE REFERENCES scopes(id) ON DELETE CASCADE,
    inat_user_id INTEGER,
    inat_place_id INTEGER,
    lang TEXT,
    known_all INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scope_memberships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    member_scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member',
    token TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    UNIQUE (scope_id, member_scope_id, role)
);

CREATE INDEX IF NOT EXISTS idx_scope_links_source
    ON scope_links (source_scope_id);
CREATE INDEX IF NOT EXISTS idx_scope_links_target
    ON scope_links (target_scope_id);
CREATE INDEX IF NOT EXISTS idx_scoped_settings_scope_name
    ON scoped_settings (scope_id, name);
CREATE INDEX IF NOT EXISTS idx_scoped_aliases_scope_kind_alias
    ON scoped_aliases (scope_id, kind, alias);
CREATE INDEX IF NOT EXISTS idx_user_profiles_inat_user_id
    ON user_profiles (inat_user_id);
CREATE INDEX IF NOT EXISTS idx_scope_memberships_member
    ON scope_memberships (member_scope_id);
"""


@attrs.define(frozen=True)
class ScopeRecord:
    id: int
    namespace: str
    key: str
    label: Optional[str]
    created_at: str

    @property
    def scope_key(self) -> ScopeKey:
        return (self.namespace, self.key)


@attrs.define(frozen=True)
class ScopeLinkRecord:
    id: int
    source_scope_id: int
    target_scope_id: int
    relation: str
    priority: int


@attrs.define(frozen=True)
class ScopedSettingRecord:
    id: int
    scope_id: int
    name: str
    value_json: str
    updated_at: str


@attrs.define(frozen=True)
class ScopedAliasRecord:
    id: int
    scope_id: int
    kind: str
    alias: str
    target_id: Optional[int]
    target_slug: Optional[str]
    metadata_json: Optional[str]


@attrs.define(frozen=True)
class UserProfileRecord:
    id: int
    user_scope_id: int
    inat_user_id: Optional[int]
    inat_place_id: Optional[int]
    lang: Optional[str]
    known_all: bool
    updated_at: str


@attrs.define(frozen=True)
class ScopeMembershipRecord:
    id: int
    scope_id: int
    member_scope_id: int
    role: str
    token: Optional[str]
    active: bool
    updated_at: str


def _is_file_database(db_target: str | Path) -> bool:
    if isinstance(db_target, Path):
        return True
    lowered = db_target.strip().lower()
    if lowered == ":memory:" or "mode=memory" in lowered:
        return False
    return True


def connect_sqlite(db_path: str | Path, *, timeout: float = 30.0) -> sqlite3.Connection:
    """Create a configured sqlite3 connection with foreign keys enabled."""
    is_uri = isinstance(db_path, str) and db_path.startswith("file:")
    target = db_path if is_uri else str(db_path)
    conn = sqlite3.connect(target, timeout=timeout, check_same_thread=False, uri=is_uri)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    if _is_file_database(db_path):
        conn.execute("PRAGMA journal_mode = WAL;")
    return conn


def initialize_schema(conn: sqlite3.Connection) -> int:
    """Apply Schema v5 DDL and ensure schema_meta is initialized."""
    with conn:
        conn.executescript(SCHEMA_V5_SQL)
        row = conn.execute(
            "SELECT schema_version FROM schema_meta WHERE id = 1"
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO schema_meta (id, schema_version, updated_at)
                VALUES (1, ?, ?)
                """,
                (SCHEMA_VERSION, utcnow_iso()),
            )
            return SCHEMA_VERSION
        return int(row["schema_version"])
