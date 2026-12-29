from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
import json
from pathlib import Path
import sqlite3

from ..constants import WORKSPACE_DB_NAME
from ..models.workspace import (
    ScopeKey,
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
)

SCHEMA_VERSION = 5


class SchemaVersionError(RuntimeError):
    """Raised when a database was written by a newer schema version.

    Refusing is deliberate: an older build cannot know how to read (let alone
    write) higher-version data, so continuing would silently corrupt it.
    """


def workspace_db_path(data_dir: str | Path) -> Path:
    """Return the workspace DB path inside a caller-supplied data directory.

    The Red bot passes its cog data dir, which keeps the file inside the
    instance's Red data (and therefore inside `redbot-setup backup`) and gives
    every instance its own database. Standalone tools use `WORKSPACE_DB_PATH`.
    """
    return Path(data_dir) / WORKSPACE_DB_NAME


def utcnow_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def _resolve_timestamp(value: str | None, fallback: str | None = None) -> str | None:
    if value is not None:
        return value
    return fallback


def _effective_now(timestamp: str | None) -> str:
    return timestamp if timestamp is not None else utcnow_iso()


def server_event_scope_key(server_id: str | int, event_id: str | int) -> ScopeKey:
    """Build a ScopeKey for a Discord server event unique to that server."""
    return ("event", f"{server_id}:{event_id}")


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
    metadata_json TEXT,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE (namespace, key)
);

CREATE TABLE IF NOT EXISTS scope_links (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    target_scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    relation TEXT NOT NULL DEFAULT 'inherits',
    priority INTEGER NOT NULL DEFAULT 0,
    metadata_json TEXT,
    UNIQUE (source_scope_id, target_scope_id, relation)
);

CREATE TABLE IF NOT EXISTS scoped_settings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    value_json TEXT NOT NULL,
    updated_at TEXT,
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
    created_at TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS scope_memberships (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    member_scope_id INTEGER NOT NULL REFERENCES scopes(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'member',
    token TEXT,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT,
    updated_at TEXT,
    UNIQUE (scope_id, member_scope_id, role)
);

-- Posted Discord menu state (compressed JSON) so button menus survive a bot
-- restart until their timeout. Per-instance runtime state, never exported.
CREATE TABLE IF NOT EXISTS menu_sessions (
    message_key TEXT NOT NULL PRIMARY KEY,
    menu_kind TEXT NOT NULL,
    state_blob BLOB NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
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
CREATE INDEX IF NOT EXISTS idx_menu_sessions_expires_at
    ON menu_sessions (expires_at);
"""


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


def _read_schema_version(conn: sqlite3.Connection) -> int | None:
    """Return the stored schema version, or None if the database is empty."""
    try:
        row = conn.execute(
            "SELECT schema_version FROM schema_meta WHERE id = 1"
        ).fetchone()
    except sqlite3.OperationalError:
        # No schema_meta table yet: a fresh database.
        return None
    return int(row["schema_version"]) if row is not None else None


def initialize_schema(conn: sqlite3.Connection) -> int:
    """Apply Schema v5 DDL and ensure schema_meta is initialized.

    Raises:
        SchemaVersionError: the database was written by a newer schema version.
            Checked before any DDL runs so an old build never touches a newer
            database.
    """
    found = _read_schema_version(conn)
    if found is not None and found > SCHEMA_VERSION:
        raise SchemaVersionError(
            f"workspace database uses schema v{found}, but this build supports "
            f"up to v{SCHEMA_VERSION}; upgrade dronefly-core (or restore a "
            "backup made by a matching version)"
        )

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


def get_scope_id(conn: sqlite3.Connection, scope_key: ScopeKey) -> int | None:
    """Look up the scopes.id for a (namespace, key) tuple."""
    namespace, key = scope_key
    row = conn.execute(
        "SELECT id FROM scopes WHERE namespace = ? AND key = ?",
        (namespace, key),
    ).fetchone()
    return int(row["id"]) if row is not None else None


def _require_scope_id(
    conn: sqlite3.Connection,
    scope_id: int | None,
    scope_key: ScopeKey | None,
    *,
    label: str = "scope",
) -> int:
    if scope_id is not None:
        return scope_id
    if scope_key is not None:
        resolved = get_scope_id(conn, scope_key)
        if resolved is not None:
            return resolved
        raise KeyError(f"Unknown {label} scope_key: {scope_key!r}")
    raise ValueError(f"Missing {label} scope_id and scope_key")


def upsert_scope(
    conn: sqlite3.Connection,
    record: ScopeRecord,
    *,
    timestamp: str | None = None,
) -> ScopeRecord:
    """Insert or update a ScopeRecord and return a record hydrated with DB id."""
    now = _effective_now(timestamp)
    existing = conn.execute(
        "SELECT id, created_at FROM scopes WHERE namespace = ? AND key = ?",
        (record.namespace, record.key),
    ).fetchone()

    created_at = _resolve_timestamp(
        record.created_at,
        existing["created_at"] if existing is not None else now,
    )
    updated_at = _resolve_timestamp(record.updated_at, now)
    meta_json = json.dumps(record.metadata) if record.metadata else None

    with conn:
        if existing is None:
            cur = conn.execute(
                """
                INSERT INTO scopes (namespace, key, label, metadata_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record.namespace,
                    record.key,
                    record.label,
                    meta_json,
                    created_at,
                    updated_at,
                ),
            )
            row_id = int(cur.lastrowid)
        else:
            row_id = int(existing["id"])
            conn.execute(
                """
                UPDATE scopes
                   SET label = ?,
                       metadata_json = ?,
                       created_at = ?,
                       updated_at = ?
                 WHERE id = ?
                """,
                (record.label, meta_json, created_at, updated_at, row_id),
            )

    return ScopeRecord(
        id=row_id,
        namespace=record.namespace,
        key=record.key,
        label=record.label,
        path=record.path,
        parent_scope_key=record.parent_scope_key,
        created_at=created_at,
        updated_at=updated_at,
        metadata=dict(record.metadata),
    )


def upsert_scope_link(
    conn: sqlite3.Connection,
    record: ScopeLinkRecord,
) -> ScopeLinkRecord:
    """Insert or update a ScopeLinkRecord using IDs or ScopeKeys."""
    source_id = _require_scope_id(
        conn, record.source_scope_id, record.source_scope_key, label="source"
    )
    target_id = _require_scope_id(
        conn, record.target_scope_id, record.target_scope_key, label="target"
    )
    meta_json = json.dumps(record.metadata) if record.metadata else None

    with conn:
        conn.execute(
            """
            INSERT INTO scope_links (
                source_scope_id, target_scope_id, relation, priority, metadata_json
            )
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (source_scope_id, target_scope_id, relation)
            DO UPDATE SET
                priority = excluded.priority,
                metadata_json = excluded.metadata_json
            """,
            (source_id, target_id, record.relation, record.priority, meta_json),
        )
        row = conn.execute(
            """
            SELECT id FROM scope_links
             WHERE source_scope_id = ? AND target_scope_id = ? AND relation = ?
            """,
            (source_id, target_id, record.relation),
        ).fetchone()

    return ScopeLinkRecord(
        id=int(row["id"]) if row is not None else record.id,
        source_scope_id=source_id,
        target_scope_id=target_id,
        source_scope_key=record.source_scope_key,
        target_scope_key=record.target_scope_key,
        source_path=record.source_path,
        target_path=record.target_path,
        relation=record.relation,
        priority=record.priority,
        metadata=dict(record.metadata),
    )


def upsert_setting(
    conn: sqlite3.Connection,
    record: ScopedSettingRecord,
    *,
    timestamp: str | None = None,
) -> ScopedSettingRecord:
    """Insert or update a ScopedSettingRecord, serializing value to JSON."""
    scope_id = _require_scope_id(conn, record.scope_id, record.scope_key)
    updated_at = _resolve_timestamp(record.updated_at, _effective_now(timestamp))
    value_json = json.dumps(record.value)

    with conn:
        conn.execute(
            """
            INSERT INTO scoped_settings (scope_id, name, value_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT (scope_id, name)
            DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
            """,
            (scope_id, record.name, value_json, updated_at),
        )
        row = conn.execute(
            "SELECT id FROM scoped_settings WHERE scope_id = ? AND name = ?",
            (scope_id, record.name),
        ).fetchone()

    return ScopedSettingRecord(
        id=int(row["id"]) if row is not None else record.id,
        scope_id=scope_id,
        scope_key=record.scope_key,
        scope_path=record.scope_path,
        name=record.name,
        value=record.value,
        updated_at=updated_at,
    )


def upsert_alias(
    conn: sqlite3.Connection,
    record: ScopedAliasRecord,
) -> ScopedAliasRecord:
    """Insert or update a ScopedAliasRecord, serializing metadata to JSON."""
    scope_id = _require_scope_id(conn, record.scope_id, record.scope_key)
    meta_json = json.dumps(record.metadata) if record.metadata else None

    with conn:
        conn.execute(
            """
            INSERT INTO scoped_aliases (
                scope_id, kind, alias, target_id, target_slug, metadata_json
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (scope_id, kind, alias)
            DO UPDATE SET
                target_id = excluded.target_id,
                target_slug = excluded.target_slug,
                metadata_json = excluded.metadata_json
            """,
            (
                scope_id,
                record.kind,
                record.alias,
                record.target_id,
                record.target_slug,
                meta_json,
            ),
        )
        row = conn.execute(
            """
            SELECT id FROM scoped_aliases
             WHERE scope_id = ? AND kind = ? AND alias = ?
            """,
            (scope_id, record.kind, record.alias),
        ).fetchone()

    return ScopedAliasRecord(
        id=int(row["id"]) if row is not None else record.id,
        scope_id=scope_id,
        scope_key=record.scope_key,
        scope_path=record.scope_path,
        kind=record.kind,
        alias=record.alias,
        target_id=record.target_id,
        target_slug=record.target_slug,
        metadata=dict(record.metadata),
    )


def upsert_user_profile(
    conn: sqlite3.Connection,
    record: UserProfileRecord,
    *,
    timestamp: str | None = None,
) -> UserProfileRecord:
    """Insert or update a UserProfileRecord tied to a user scope."""
    now = _effective_now(timestamp)
    user_scope_id = _require_scope_id(
        conn, record.user_scope_id, record.user_scope_key, label="user"
    )
    existing = conn.execute(
        "SELECT id, created_at FROM user_profiles WHERE user_scope_id = ?",
        (user_scope_id,),
    ).fetchone()

    created_at = _resolve_timestamp(
        record.created_at,
        existing["created_at"] if existing is not None else now,
    )
    updated_at = _resolve_timestamp(record.updated_at, now)

    with conn:
        if existing is None:
            cur = conn.execute(
                """
                INSERT INTO user_profiles (
                    user_scope_id, inat_user_id, inat_place_id, lang, known_all,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_scope_id,
                    record.inat_user_id,
                    record.inat_place_id,
                    record.lang,
                    int(bool(record.known_all)),
                    created_at,
                    updated_at,
                ),
            )
            row_id = int(cur.lastrowid)
        else:
            row_id = int(existing["id"])
            conn.execute(
                """
                UPDATE user_profiles
                   SET inat_user_id = ?,
                       inat_place_id = ?,
                       lang = ?,
                       known_all = ?,
                       created_at = ?,
                       updated_at = ?
                 WHERE id = ?
                """,
                (
                    record.inat_user_id,
                    record.inat_place_id,
                    record.lang,
                    int(bool(record.known_all)),
                    created_at,
                    updated_at,
                    row_id,
                ),
            )

    return UserProfileRecord(
        id=row_id,
        user_key=record.user_key,
        user_scope_id=user_scope_id,
        user_scope_key=record.user_scope_key,
        inat_user_id=record.inat_user_id,
        inat_place_id=record.inat_place_id,
        lang=record.lang,
        known_all=bool(record.known_all),
        created_at=created_at,
        updated_at=updated_at,
        metadata=dict(record.metadata),
    )


def upsert_membership(
    conn: sqlite3.Connection,
    record: ScopeMembershipRecord,
    *,
    timestamp: str | None = None,
) -> ScopeMembershipRecord:
    """Insert or update a ScopeMembershipRecord between a scope and a member scope."""
    now = _effective_now(timestamp)
    scope_id = _require_scope_id(conn, record.scope_id, record.scope_key)
    member_scope_id = _require_scope_id(
        conn, record.member_scope_id, record.member_scope_key, label="member"
    )
    existing = conn.execute(
        """
        SELECT id, created_at FROM scope_memberships
         WHERE scope_id = ? AND member_scope_id = ? AND role = ?
        """,
        (scope_id, member_scope_id, record.role),
    ).fetchone()

    created_at = _resolve_timestamp(
        record.created_at,
        existing["created_at"] if existing is not None else now,
    )
    updated_at = _resolve_timestamp(record.updated_at, now)

    with conn:
        if existing is None:
            cur = conn.execute(
                """
                INSERT INTO scope_memberships (
                    scope_id, member_scope_id, role, token, active,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scope_id,
                    member_scope_id,
                    record.role,
                    record.token,
                    int(bool(record.active)),
                    created_at,
                    updated_at,
                ),
            )
            row_id = int(cur.lastrowid)
        else:
            row_id = int(existing["id"])
            conn.execute(
                """
                UPDATE scope_memberships
                   SET token = ?,
                       active = ?,
                       created_at = ?,
                       updated_at = ?
                 WHERE id = ?
                """,
                (
                    record.token,
                    int(bool(record.active)),
                    created_at,
                    updated_at,
                    row_id,
                ),
            )

    return ScopeMembershipRecord(
        id=row_id,
        scope_id=scope_id,
        member_scope_id=member_scope_id,
        scope_key=record.scope_key,
        member_scope_key=record.member_scope_key,
        role=record.role,
        token=record.token,
        active=bool(record.active),
        created_at=created_at,
        updated_at=updated_at,
        metadata=dict(record.metadata),
    )


def get_setting(
    conn: sqlite3.Connection,
    scope_key: ScopeKey,
    name: str,
) -> ScopedSettingRecord | None:
    """Fetch a setting for a ScopeKey and deserialize value_json into value."""
    scope_id = get_scope_id(conn, scope_key)
    if scope_id is None:
        return None
    row = conn.execute(
        """
        SELECT id, scope_id, name, value_json, updated_at
          FROM scoped_settings
         WHERE scope_id = ? AND name = ?
        """,
        (scope_id, name),
    ).fetchone()
    if row is None:
        return None
    return ScopedSettingRecord(
        id=int(row["id"]),
        scope_id=int(row["scope_id"]),
        scope_key=scope_key,
        name=str(row["name"]),
        value=json.loads(row["value_json"]),
        updated_at=row["updated_at"],
    )
