from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sqlite3
from typing import Any, Optional
import zlib


from dronefly.core.models.workspace import (
    ScopeKey,
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
)
from dronefly.core.workspace.db import (
    connect_sqlite,
    initialize_schema,
    upsert_alias,
    upsert_membership,
    upsert_scope,
    upsert_scope_link,
    upsert_setting,
    upsert_user_profile,
    utcnow_iso,
)
from dronefly.core.workspace.toml_builder import build_from_toml


class WorkspaceController:
    """Async SQLite persistence controller for Schema v5 workspace state."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._lock = asyncio.Lock()

    @classmethod
    def from_path(cls, db_path: str, *, timeout: float = 30.0) -> "WorkspaceController":
        """Create a controller connected to a SQLite database and initialize Schema v5."""
        conn = connect_sqlite(db_path, timeout=timeout)
        initialize_schema(conn)
        return cls(conn)

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    async def _run(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        async with self._lock:
            return await asyncio.to_thread(fn, *args, **kwargs)

    # --- Scopes ---

    def _get_scope_sync(self, scope_key: ScopeKey) -> Optional[ScopeRecord]:
        ns, key = scope_key
        row = self._conn.execute(
            "SELECT * FROM scopes WHERE namespace = ? AND key = ?",
            (ns, key),
        ).fetchone()
        return _row_to_scope(row)

    async def get_scope(self, scope_key: ScopeKey) -> Optional[ScopeRecord]:
        return await self._run(self._get_scope_sync, scope_key)

    def _get_or_create_scope_sync(
        self,
        scope_key: ScopeKey,
        *,
        label: Optional[str] = None,
    ) -> ScopeRecord:
        ns, key = scope_key
        now = utcnow_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO scopes (namespace, key, label, created_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (namespace, key) DO UPDATE SET
                    label = COALESCE(excluded.label, scopes.label)
                """,
                (ns, key, label, now),
            )
            row = self._conn.execute(
                "SELECT * FROM scopes WHERE namespace = ? AND key = ?",
                (ns, key),
            ).fetchone()
        if row is None:
            raise RuntimeError("scope row missing after upsert")
        return _row_to_scope(row)

    async def get_or_create_scope(
        self,
        scope_key: ScopeKey,
        *,
        label: Optional[str] = None,
    ) -> ScopeRecord:
        return await self._run(self._get_or_create_scope_sync, scope_key, label=label)

    # --- Scope Links ---

    def _link_scopes_sync(
        self,
        source_key: ScopeKey,
        target_key: ScopeKey,
        *,
        relation: str = "inherits",
        priority: int = 0,
    ) -> ScopeLinkRecord:
        with self._conn:
            source = self._get_or_create_scope_sync(source_key)
            target = self._get_or_create_scope_sync(target_key)
            self._conn.execute(
                """
                INSERT INTO scope_links (source_scope_id, target_scope_id, relation, priority)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (source_scope_id, target_scope_id, relation) DO UPDATE SET
                    priority = excluded.priority
                """,
                (source.id, target.id, relation, priority),
            )
            row = self._conn.execute(
                """
                SELECT * FROM scope_links
                WHERE source_scope_id = ? AND target_scope_id = ? AND relation = ?
                """,
                (source.id, target.id, relation),
            ).fetchone()
        if row is None:
            raise RuntimeError("scope_link row missing after upsert")
        return _row_to_scope_link(row)

    async def link_scopes(
        self,
        source_key: ScopeKey,
        target_key: ScopeKey,
        *,
        relation: str = "inherits",
        priority: int = 0,
    ) -> ScopeLinkRecord:
        return await self._run(
            self._link_scopes_sync,
            source_key,
            target_key,
            relation=relation,
            priority=priority,
        )

    def _get_linked_scope_keys_sync(
        self, source_key: ScopeKey
    ) -> list[tuple[ScopeKey, int]]:
        rows = self._conn.execute(
            """
            SELECT s.namespace, s.key, l.priority
            FROM scope_links AS l
            JOIN scopes AS src ON src.id = l.source_scope_id
            JOIN scopes AS s ON s.id = l.target_scope_id
            WHERE src.namespace = ? AND src.key = ?
            ORDER BY l.priority ASC, l.id ASC
            """,
            (source_key[0], source_key[1]),
        ).fetchall()
        return [((r["namespace"], r["key"]), int(r["priority"])) for r in rows]

    async def get_linked_scope_keys(
        self, source_key: ScopeKey
    ) -> list[tuple[ScopeKey, int]]:
        """Return linked target scopes and priorities for use as a LinkProvider."""
        return await self._run(self._get_linked_scope_keys_sync, source_key)

    def _unlink_scopes_sync(
        self,
        source_key: ScopeKey,
        target_key: ScopeKey,
        *,
        relation: Optional[str] = None,
    ) -> int:
        with self._conn:
            if relation is None:
                cur = self._conn.execute(
                    """
                    DELETE FROM scope_links
                    WHERE source_scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    AND target_scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    """,
                    (source_key[0], source_key[1], target_key[0], target_key[1]),
                )
            else:
                cur = self._conn.execute(
                    """
                    DELETE FROM scope_links
                    WHERE source_scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    AND target_scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    AND relation = ?
                    """,
                    (
                        source_key[0],
                        source_key[1],
                        target_key[0],
                        target_key[1],
                        relation,
                    ),
                )
            return int(cur.rowcount or 0)

    async def unlink_scopes(
        self,
        source_key: ScopeKey,
        target_key: ScopeKey,
        *,
        relation: Optional[str] = None,
    ) -> int:
        """Delete one or more links from source_key to target_key; returns deleted count."""
        return await self._run(
            self._unlink_scopes_sync,
            source_key,
            target_key,
            relation=relation,
        )

    def _list_links_sync(self, source_key: ScopeKey) -> list[ScopeLinkRecord]:
        rows = self._conn.execute(
            """
            SELECT l.*,
                   src.namespace AS source_namespace, src.key AS source_key,
                   dst.namespace AS target_namespace, dst.key AS target_key
            FROM scope_links AS l
            JOIN scopes AS src ON src.id = l.source_scope_id
            JOIN scopes AS dst ON dst.id = l.target_scope_id
            WHERE src.namespace = ? AND src.key = ?
            ORDER BY l.priority ASC, l.id ASC
            """,
            (source_key[0], source_key[1]),
        ).fetchall()
        return [_row_to_scope_link(r) for r in rows]

    async def list_links(self, source_key: ScopeKey) -> list[ScopeLinkRecord]:
        """List outgoing link records for a source scope."""
        return await self._run(self._list_links_sync, source_key)

    def _list_scopes_sync(
        self, *, namespace: Optional[str] = None
    ) -> list[ScopeRecord]:
        if namespace is None:
            rows = self._conn.execute("SELECT * FROM scopes ORDER BY id ASC").fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM scopes WHERE namespace = ? ORDER BY id ASC",
                (namespace,),
            ).fetchall()
        return [_row_to_scope(r) for r in rows]

    async def list_scopes(
        self, *, namespace: Optional[str] = None
    ) -> list[ScopeRecord]:
        """List all scopes, optionally restricted to one namespace."""
        return await self._run(self._list_scopes_sync, namespace=namespace)

    # --- Scoped Settings ---

    def _get_setting_sync(self, scope_key: ScopeKey, name: str) -> tuple[bool, Any]:
        row = self._conn.execute(
            """
            SELECT st.value_json
            FROM scoped_settings AS st
            JOIN scopes AS sc ON sc.id = st.scope_id
            WHERE sc.namespace = ? AND sc.key = ? AND st.name = ?
            """,
            (scope_key[0], scope_key[1], name),
        ).fetchone()
        if row is None:
            return False, None
        return True, json.loads(row["value_json"])

    async def get_setting(self, scope_key: ScopeKey, name: str) -> tuple[bool, Any]:
        return await self._run(self._get_setting_sync, scope_key, name)

    def _set_setting_sync(
        self,
        scope_key: ScopeKey,
        name: str,
        value: Any,
    ) -> ScopedSettingRecord:
        encoded = json.dumps(value)
        now = utcnow_iso()
        with self._conn:
            scope = self._get_or_create_scope_sync(scope_key)
            self._conn.execute(
                """
                INSERT INTO scoped_settings (scope_id, name, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (scope_id, name) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (scope.id, name, encoded, now),
            )
            row = self._conn.execute(
                "SELECT * FROM scoped_settings WHERE scope_id = ? AND name = ?",
                (scope.id, name),
            ).fetchone()
        if row is None:
            raise RuntimeError("scoped_setting row missing after upsert")
        return _row_to_setting(row)

    async def set_setting(
        self,
        scope_key: ScopeKey,
        name: str,
        value: Any,
    ) -> ScopedSettingRecord:
        return await self._run(self._set_setting_sync, scope_key, name, value)

    def _delete_setting_sync(self, scope_key: ScopeKey, name: str) -> bool:
        with self._conn:
            cur = self._conn.execute(
                """
                DELETE FROM scoped_settings
                WHERE scope_id = (
                    SELECT id FROM scopes WHERE namespace = ? AND key = ?
                )
                AND name = ?
                """,
                (scope_key[0], scope_key[1], name),
            )
            return (cur.rowcount or 0) > 0

    async def delete_setting(self, scope_key: ScopeKey, name: str) -> bool:
        """Delete a setting override from a scope; returns True if a row was removed."""
        return await self._run(self._delete_setting_sync, scope_key, name)

    def _list_settings_sync(self, scope_key: ScopeKey) -> list[ScopedSettingRecord]:
        rows = self._conn.execute(
            """
            SELECT st.*
            FROM scoped_settings AS st
            JOIN scopes AS sc ON sc.id = st.scope_id
            WHERE sc.namespace = ? AND sc.key = ?
            ORDER BY st.name ASC
            """,
            (scope_key[0], scope_key[1]),
        ).fetchall()
        return [_row_to_setting(r) for r in rows]

    async def list_settings(self, scope_key: ScopeKey) -> list[ScopedSettingRecord]:
        """List all SQLite setting records for a scope."""
        return await self._run(self._list_settings_sync, scope_key)

    # --- Scoped Aliases ---

    def _get_alias_sync(
        self,
        scope_key: ScopeKey,
        kind: str,
        alias: str,
    ) -> Optional[ScopedAliasRecord]:
        row = self._conn.execute(
            """
            SELECT al.*
            FROM scoped_aliases AS al
            JOIN scopes AS sc ON sc.id = al.scope_id
            WHERE sc.namespace = ? AND sc.key = ? AND al.kind = ? AND al.alias = ?
            """,
            (scope_key[0], scope_key[1], kind, alias),
        ).fetchone()
        return _row_to_alias(row) if row else None

    async def get_alias(
        self,
        scope_key: ScopeKey,
        kind: str,
        alias: str,
    ) -> Optional[ScopedAliasRecord]:
        return await self._run(self._get_alias_sync, scope_key, kind, alias)

    def _set_alias_sync(
        self,
        scope_key: ScopeKey,
        kind: str,
        alias: str,
        *,
        target_id: Optional[int] = None,
        target_slug: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> ScopedAliasRecord:
        metadata_json = json.dumps(metadata) if metadata else None

        with self._conn:
            scope = self._get_or_create_scope_sync(scope_key)
            self._conn.execute(
                """
                INSERT INTO scoped_aliases (
                    scope_id, kind, alias, target_id, target_slug, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (scope_id, kind, alias) DO UPDATE SET
                    target_id = excluded.target_id,
                    target_slug = excluded.target_slug,
                    metadata_json = excluded.metadata_json
                """,
                (scope.id, kind, alias, target_id, target_slug, metadata_json),
            )
            row = self._conn.execute(
                """
                SELECT * FROM scoped_aliases
                WHERE scope_id = ? AND kind = ? AND alias = ?
                """,
                (scope.id, kind, alias),
            ).fetchone()
        if row is None:
            raise RuntimeError("scoped_alias row missing after upsert")

        return _row_to_alias(row)

    async def set_alias(
        self,
        scope_key: ScopeKey,
        kind: str,
        alias: str,
        *,
        target_id: Optional[int] = None,
        target_slug: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> ScopedAliasRecord:
        return await self._run(
            self._set_alias_sync,
            scope_key,
            kind,
            alias,
            target_id=target_id,
            target_slug=target_slug,
            metadata=metadata,
        )

    def _delete_alias_sync(self, scope_key: ScopeKey, kind: str, alias: str) -> bool:
        with self._conn:
            cur = self._conn.execute(
                """
                DELETE FROM scoped_aliases
                WHERE scope_id = (
                    SELECT id FROM scopes WHERE namespace = ? AND key = ?
                )
                AND kind = ?
                AND alias = ?
                """,
                (scope_key[0], scope_key[1], kind, alias),
            )
            return (cur.rowcount or 0) > 0

    async def delete_alias(self, scope_key: ScopeKey, kind: str, alias: str) -> bool:
        """Delete an alias from a scope; returns True if a row was removed."""
        return await self._run(self._delete_alias_sync, scope_key, kind, alias)

    def _list_aliases_sync(
        self,
        scope_key: ScopeKey,
        *,
        kind: Optional[str] = None,
    ) -> list[ScopedAliasRecord]:
        if kind is None:
            rows = self._conn.execute(
                """
                SELECT al.*
                FROM scoped_aliases AS al
                JOIN scopes AS sc ON sc.id = al.scope_id
                WHERE sc.namespace = ? AND sc.key = ?
                ORDER BY al.kind ASC, al.alias ASC
                """,
                (scope_key[0], scope_key[1]),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT al.*
                FROM scoped_aliases AS al
                JOIN scopes AS sc ON sc.id = al.scope_id
                WHERE sc.namespace = ? AND sc.key = ? AND al.kind = ?
                ORDER BY al.alias ASC
                """,
                (scope_key[0], scope_key[1], kind),
            ).fetchall()
        return [_row_to_alias(r) for r in rows]

    async def list_aliases(
        self,
        scope_key: ScopeKey,
        *,
        kind: Optional[str] = None,
    ) -> list[ScopedAliasRecord]:
        """List aliases for a scope, optionally filtered by alias kind."""
        return await self._run(self._list_aliases_sync, scope_key, kind=kind)

    # --- User Profiles ---

    def _get_user_profile_sync(
        self, user_scope_key: ScopeKey
    ) -> Optional[UserProfileRecord]:
        row = self._conn.execute(
            """
            SELECT up.*
            FROM user_profiles AS up
            JOIN scopes AS sc ON sc.id = up.user_scope_id
            WHERE sc.namespace = ? AND sc.key = ?
            """,
            (user_scope_key[0], user_scope_key[1]),
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["known_all"] = bool(data["known_all"])
        return UserProfileRecord(**data)

    async def get_user_profile(
        self, user_scope_key: ScopeKey
    ) -> Optional[UserProfileRecord]:
        return await self._run(self._get_user_profile_sync, user_scope_key)

    def _upsert_user_profile_sync(
        self,
        user_scope_key: ScopeKey,
        *,
        inat_user_id: Optional[int] = None,
        inat_place_id: Optional[int] = None,
        lang: Optional[str] = None,
        known_all: Optional[bool] = None,
    ) -> UserProfileRecord:
        known_all_int = None if known_all is None else int(bool(known_all))
        now = utcnow_iso()
        with self._conn:
            scope = self._get_or_create_scope_sync(user_scope_key)
            self._conn.execute(
                """
                INSERT INTO user_profiles (
                    user_scope_id, inat_user_id, inat_place_id, lang, known_all, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_scope_id) DO UPDATE SET
                    inat_user_id = COALESCE(excluded.inat_user_id, user_profiles.inat_user_id),
                    inat_place_id = COALESCE(excluded.inat_place_id, user_profiles.inat_place_id),
                    lang = COALESCE(excluded.lang, user_profiles.lang),
                    known_all = COALESCE(excluded.known_all, user_profiles.known_all),
                    updated_at = excluded.updated_at
                """,
                (
                    scope.id,
                    inat_user_id,
                    inat_place_id,
                    lang,
                    0 if known_all_int is None else known_all_int,
                    now,
                ),
            )
            row = self._conn.execute(
                "SELECT * FROM user_profiles WHERE user_scope_id = ?",
                (scope.id,),
            ).fetchone()
        if row is None:
            raise RuntimeError("user_profile row missing after upsert")
        data = dict(row)
        data["known_all"] = bool(data["known_all"])
        return UserProfileRecord(**data)

    async def upsert_user_profile(
        self,
        user_scope_key: ScopeKey,
        *,
        inat_user_id: Optional[int] = None,
        inat_place_id: Optional[int] = None,
        lang: Optional[str] = None,
        known_all: Optional[bool] = None,
    ) -> UserProfileRecord:
        return await self._run(
            self._upsert_user_profile_sync,
            user_scope_key,
            inat_user_id=inat_user_id,
            inat_place_id=inat_place_id,
            lang=lang,
            known_all=known_all,
        )

    def _list_user_profiles_sync(self) -> list[UserProfileRecord]:
        rows = self._conn.execute("""
            SELECT up.*, sc.namespace, sc.key
            FROM user_profiles AS up
            JOIN scopes AS sc ON sc.id = up.user_scope_id
            ORDER BY up.id ASC
            """).fetchall()
        records: list[UserProfileRecord] = []
        for row in rows:
            data = dict(row)
            namespace = data.pop("namespace")
            key = data.pop("key")
            data["known_all"] = bool(data["known_all"])
            data["user_scope_key"] = (namespace, key)
            data["user_key"] = key
            records.append(UserProfileRecord(**data))
        return records

    async def list_user_profiles(self) -> list[UserProfileRecord]:
        """List every persisted user profile with its user scope key."""
        return await self._run(self._list_user_profiles_sync)

    def _update_user_profile_sync(
        self, user_scope_key: ScopeKey, **changes: Any
    ) -> UserProfileRecord:
        allowed = {"inat_user_id", "inat_place_id", "lang", "known_all"}
        unknown = set(changes) - allowed
        if unknown:
            raise ValueError(f"Unknown user profile fields: {sorted(unknown)!r}")
        now = utcnow_iso()
        with self._conn:
            scope = self._get_or_create_scope_sync(user_scope_key)
            self._conn.execute(
                "INSERT OR IGNORE INTO user_profiles (user_scope_id, updated_at) VALUES (?, ?)",
                (scope.id, now),
            )
            if changes:
                values = [
                    int(bool(v)) if name == "known_all" and v is not None else v
                    for name, v in changes.items()
                ]
                sql = ", ".join(f"{name} = ?" for name in changes)
                sql_statement = (
                    f"UPDATE user_profiles SET {sql}, updated_at = ?"  # nosec B608
                    " WHERE user_scope_id = ?"
                )
                self._conn.execute(sql_statement, (*values, now, scope.id))
            row = self._conn.execute(
                "SELECT * FROM user_profiles WHERE user_scope_id = ?",
                (scope.id,),
            ).fetchone()
        if row is None:
            raise RuntimeError("user_profile row missing after update")
        data = dict(row)
        data["known_all"] = bool(data["known_all"])
        return UserProfileRecord(**data)

    async def update_user_profile(
        self, user_scope_key: ScopeKey, **changes: Any
    ) -> UserProfileRecord:
        """Set explicit profile fields, including clearing fields with None.

        Unlike ``upsert_user_profile``, None is written as NULL instead of
        preserving the old value. Omitted fields are left unchanged.
        """
        return await self._run(
            self._update_user_profile_sync, user_scope_key, **changes
        )

    def _delete_user_profile_sync(self, user_scope_key: ScopeKey) -> bool:
        with self._conn:
            cur = self._conn.execute(
                """
                DELETE FROM user_profiles
                WHERE user_scope_id = (
                    SELECT id FROM scopes WHERE namespace = ? AND key = ?
                )
                """,
                (user_scope_key[0], user_scope_key[1]),
            )
            return (cur.rowcount or 0) > 0

    async def delete_user_profile(self, user_scope_key: ScopeKey) -> bool:
        """Delete a user profile by user scope key; returns True if removed."""
        return await self._run(self._delete_user_profile_sync, user_scope_key)

    def _find_user_by_inat_id_sync(
        self, inat_user_id: int
    ) -> Optional[UserProfileRecord]:
        row = self._conn.execute(
            "SELECT * FROM user_profiles WHERE inat_user_id = ?",
            (inat_user_id,),
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["known_all"] = bool(data["known_all"])
        return UserProfileRecord(**data)

    async def find_user_by_inat_id(
        self, inat_user_id: int
    ) -> Optional[UserProfileRecord]:
        """Look up a stored user profile by immutable iNaturalist user ID."""
        return await self._run(self._find_user_by_inat_id_sync, inat_user_id)

    def _find_users_by_inat_id_sync(self, inat_user_id: int) -> list[UserProfileRecord]:
        rows = self._conn.execute(
            "SELECT * FROM user_profiles WHERE inat_user_id = ? ORDER BY id ASC",
            (inat_user_id,),
        ).fetchall()
        result: list[UserProfileRecord] = []
        for row in rows:
            data = dict(row)
            data["known_all"] = bool(data["known_all"])
            result.append(UserProfileRecord(**data))
        return result

    async def find_users_by_inat_id(self, inat_user_id: int) -> list[UserProfileRecord]:
        """Return all user profiles linked to an immutable iNaturalist user ID."""
        return await self._run(self._find_users_by_inat_id_sync, inat_user_id)

    # --- Scope Memberships ---

    def _upsert_membership_sync(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: str = "member",
        token: Optional[str] = None,
        active: bool = True,
    ) -> ScopeMembershipRecord:
        now = utcnow_iso()
        with self._conn:
            scope = self._get_or_create_scope_sync(scope_key)
            member_scope = self._get_or_create_scope_sync(member_scope_key)
            self._conn.execute(
                """
                INSERT INTO scope_memberships (
                    scope_id, member_scope_id, role, token, active, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (scope_id, member_scope_id, role) DO UPDATE SET
                    token = COALESCE(excluded.token, scope_memberships.token),
                    active = excluded.active,
                    updated_at = excluded.updated_at
                """,
                (scope.id, member_scope.id, role, token, int(bool(active)), now),
            )
            row = self._conn.execute(
                """
                SELECT * FROM scope_memberships
                WHERE scope_id = ? AND member_scope_id = ? AND role = ?
                """,
                (scope.id, member_scope.id, role),
            ).fetchone()
        if row is None:
            raise RuntimeError("scope_membership row missing after upsert")
        data = dict(row)
        data["active"] = bool(data["active"])
        return ScopeMembershipRecord(**data)

    async def upsert_membership(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: str = "member",
        token: Optional[str] = None,
        active: bool = True,
    ) -> ScopeMembershipRecord:
        return await self._run(
            self._upsert_membership_sync,
            scope_key,
            member_scope_key,
            role=role,
            token=token,
            active=active,
        )

    def _get_membership_sync(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: str = "member",
    ) -> Optional[ScopeMembershipRecord]:
        row = self._conn.execute(
            """
            SELECT m.*
            FROM scope_memberships AS m
            JOIN scopes AS sc ON sc.id = m.scope_id
            JOIN scopes AS ms ON ms.id = m.member_scope_id
            WHERE sc.namespace = ? AND sc.key = ?
              AND ms.namespace = ? AND ms.key = ?
              AND m.role = ?
            """,
            (
                scope_key[0],
                scope_key[1],
                member_scope_key[0],
                member_scope_key[1],
                role,
            ),
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["active"] = bool(data["active"])
        return ScopeMembershipRecord(**data)

    async def get_membership(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: str = "member",
    ) -> Optional[ScopeMembershipRecord]:
        return await self._run(
            self._get_membership_sync,
            scope_key,
            member_scope_key,
            role=role,
        )

    def _remove_membership_sync(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: Optional[str] = None,
    ) -> int:
        with self._conn:
            if role is None:
                cur = self._conn.execute(
                    """
                    DELETE FROM scope_memberships
                    WHERE scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    AND member_scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    """,
                    (
                        scope_key[0],
                        scope_key[1],
                        member_scope_key[0],
                        member_scope_key[1],
                    ),
                )
            else:
                cur = self._conn.execute(
                    """
                    DELETE FROM scope_memberships
                    WHERE scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    AND member_scope_id = (
                        SELECT id FROM scopes WHERE namespace = ? AND key = ?
                    )
                    AND role = ?
                    """,
                    (
                        scope_key[0],
                        scope_key[1],
                        member_scope_key[0],
                        member_scope_key[1],
                        role,
                    ),
                )
            return int(cur.rowcount or 0)

    async def remove_membership(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: Optional[str] = None,
    ) -> int:
        """Delete membership row(s) for a member scope within a scope; returns count removed."""
        return await self._run(
            self._remove_membership_sync,
            scope_key,
            member_scope_key,
            role=role,
        )

    def _list_memberships_sync(
        self,
        scope_key: ScopeKey,
        *,
        role: Optional[str] = None,
        active_only: bool = False,
    ) -> list[ScopeMembershipRecord]:
        params: list[Any] = [scope_key[0], scope_key[1]]

        if role is not None:
            params.append(role)

        # Build from static literals only; user values are always bound
        # as parameters, never interpolated into the SQL text.
        if role is not None and active_only:
            sql = """
                SELECT m.*
                FROM scope_memberships AS m
                JOIN scopes AS sc ON sc.id = m.scope_id
                WHERE sc.namespace = ? AND sc.key = ? AND m.role = ? AND m.active = 1
                ORDER BY m.id ASC
            """
        elif role is not None:
            sql = """
                SELECT m.*
                FROM scope_memberships AS m
                JOIN scopes AS sc ON sc.id = m.scope_id
                WHERE sc.namespace = ? AND sc.key = ? AND m.role = ?
                ORDER BY m.id ASC
            """
        elif active_only:
            sql = """
                SELECT m.*
                FROM scope_memberships AS m
                JOIN scopes AS sc ON sc.id = m.scope_id
                WHERE sc.namespace = ? AND sc.key = ? AND m.active = 1
                ORDER BY m.id ASC
            """
        else:
            sql = """
                SELECT m.*
                FROM scope_memberships AS m
                JOIN scopes AS sc ON sc.id = m.scope_id
                WHERE sc.namespace = ? AND sc.key = ?
                ORDER BY m.id ASC
            """
        rows = self._conn.execute(sql, params).fetchall()
        result: list[ScopeMembershipRecord] = []
        for row in rows:
            data = dict(row)
            data["active"] = bool(data["active"])
            result.append(ScopeMembershipRecord(**data))
        return result

    async def list_memberships(
        self,
        scope_key: ScopeKey,
        *,
        role: Optional[str] = None,
        active_only: bool = False,
    ) -> list[ScopeMembershipRecord]:
        """List memberships belonging to a scope."""
        return await self._run(
            self._list_memberships_sync,
            scope_key,
            role=role,
            active_only=active_only,
        )

    def _list_memberships_for_member_sync(
        self, member_scope_key: ScopeKey, *, scope_namespace: Optional[str] = None
    ) -> list[ScopeMembershipRecord]:
        sql = """
            SELECT m.*, sc.namespace AS scope_namespace, sc.key AS scope_key
            FROM scope_memberships AS m
            JOIN scopes AS sc ON sc.id = m.scope_id
            JOIN scopes AS ms ON ms.id = m.member_scope_id
            WHERE ms.namespace = ? AND ms.key = ?
        """
        params: list[Any] = [member_scope_key[0], member_scope_key[1]]
        if scope_namespace is not None:
            sql += " AND sc.namespace = ?"
            params.append(scope_namespace)
        sql += " ORDER BY m.id ASC"
        rows = self._conn.execute(sql, params).fetchall()
        records: list[ScopeMembershipRecord] = []
        for row in rows:
            data = dict(row)
            namespace = data.pop("scope_namespace")
            key = data.pop("scope_key")
            data["active"] = bool(data["active"])
            data["scope_key"] = (namespace, key)
            data["member_scope_key"] = member_scope_key
            records.append(ScopeMembershipRecord(**data))
        return records

    async def list_memberships_for_member(
        self, member_scope_key: ScopeKey, *, scope_namespace: Optional[str] = None
    ) -> list[ScopeMembershipRecord]:
        """List a member's memberships, optionally in one scope namespace."""
        return await self._run(
            self._list_memberships_for_member_sync,
            member_scope_key,
            scope_namespace=scope_namespace,
        )

    # --- Menu Sessions (posted menu state across restarts) ---

    @staticmethod
    def _encode_menu_session(state: dict[str, Any]) -> bytes:
        return zlib.compress(json.dumps(state).encode("utf-8"))

    @staticmethod
    def _decode_menu_session(blob: bytes) -> Optional[dict[str, Any]]:
        try:
            return json.loads(zlib.decompress(blob).decode("utf-8"))
        except (TypeError, ValueError, zlib.error):
            return None

    def _get_menu_session_sync(self, message_key: str) -> Optional[dict[str, Any]]:
        row = self._conn.execute(
            "SELECT menu_kind, state_blob, expires_at, created_at, updated_at "
            "FROM menu_sessions WHERE message_key = ?",
            (message_key,),
        ).fetchone()
        if row is None:
            return None
        state = self._decode_menu_session(row["state_blob"])
        if state is None:
            return None
        return {
            "menu_kind": row["menu_kind"],
            "state": state,
            "expires_at": row["expires_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    async def get_menu_session(self, message_key: str) -> Optional[dict[str, Any]]:
        """Return a posted menu's persisted session, if any."""
        return await self._run(self._get_menu_session_sync, message_key)

    def _set_menu_session_sync(
        self,
        message_key: str,
        menu_kind: str,
        state: dict[str, Any],
        expires_at: str,
    ) -> None:
        now = utcnow_iso()
        blob = self._encode_menu_session(state)
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO menu_sessions (
                    message_key, menu_kind, state_blob, expires_at,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (message_key) DO UPDATE SET
                    menu_kind = excluded.menu_kind,
                    state_blob = excluded.state_blob,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                """,
                (message_key, menu_kind, blob, expires_at, now, now),
            )

    async def set_menu_session(
        self,
        message_key: str,
        menu_kind: str,
        state: dict[str, Any],
        expires_at: str,
    ) -> None:
        """Insert or update a posted menu session."""
        await self._run(
            self._set_menu_session_sync, message_key, menu_kind, state, expires_at
        )

    def _list_menu_sessions_sync(self) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT message_key, menu_kind, state_blob, expires_at, "
            "created_at, updated_at FROM menu_sessions "
            "ORDER BY created_at ASC"
        ).fetchall()
        sessions: dict[str, dict[str, Any]] = {}
        for row in rows:
            sessions[row["message_key"]] = {
                "menu_kind": row["menu_kind"],
                "state": self._decode_menu_session(row["state_blob"]),
                "expires_at": row["expires_at"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        return sessions

    async def list_menu_sessions(self) -> dict[str, dict[str, Any]]:
        """Return all posted menu sessions keyed by message key."""
        return await self._run(self._list_menu_sessions_sync)

    def _delete_menu_session_sync(self, message_key: str) -> bool:
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM menu_sessions WHERE message_key = ?",
                (message_key,),
            )
            return (cur.rowcount or 0) > 0

    async def delete_menu_session(self, message_key: str) -> bool:
        """Delete a posted menu session; returns True if a row was removed."""
        return await self._run(self._delete_menu_session_sync, message_key)

    def _prune_menu_sessions_sync(self, before: str) -> int:
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM menu_sessions WHERE expires_at < ?", (before,)
            )
            return cur.rowcount or 0

    async def prune_menu_sessions(self, before: str) -> int:
        """Delete menu sessions that expired before the ISO-8601 timestamp."""
        return await self._run(self._prune_menu_sessions_sync, before)

    # --- Workspace Bundles ---

    def _apply_bundle_sync(self, bundle: Any) -> None:
        """Apply a WorkspaceBundle to SQLite using dronefly.core.workspace.db upserts."""
        with self._conn:
            for scope in bundle.scopes:
                upsert_scope(self._conn, scope)

            for link in bundle.links:
                upsert_scope_link(self._conn, link)

            for setting in bundle.settings:
                upsert_setting(self._conn, setting)

            for alias in bundle.aliases:
                upsert_alias(self._conn, alias)

            for profile in bundle.profiles:
                upsert_user_profile(self._conn, profile)

            for membership in getattr(bundle, "memberships", ()):
                upsert_membership(self._conn, membership)

    async def apply_bundle(self, bundle: Any) -> None:
        """Persist a WorkspaceBundle into SQLite asynchronously."""
        await self._run(self._apply_bundle_sync, bundle)

    async def load_toml(self, toml_path: str | Path) -> Any:
        """Build a WorkspaceBundle from a TOML file and apply it to SQLite."""
        bundle = await asyncio.to_thread(build_from_toml, toml_path)
        await self.apply_bundle(bundle)
        return bundle


def _row_to_scope(row: sqlite3.Row) -> ScopeRecord:
    raw_meta = row["metadata_json"] if "metadata_json" in row.keys() else None
    metadata = json.loads(raw_meta) if raw_meta else {}
    return ScopeRecord(
        id=row["id"],
        namespace=row["namespace"],
        key=row["key"],
        label=row["label"],
        created_at=row["created_at"],
        updated_at=row["updated_at"] if "updated_at" in row.keys() else None,
        metadata=metadata,
    )


def _row_to_scope_link(row: sqlite3.Row) -> ScopeLinkRecord:
    raw_meta = row["metadata_json"] if "metadata_json" in row.keys() else None
    metadata = json.loads(raw_meta) if raw_meta else {}
    return ScopeLinkRecord(
        id=row["id"],
        source_scope_id=row["source_scope_id"],
        target_scope_id=row["target_scope_id"],
        source_scope_key=(
            (str(row["source_namespace"]), str(row["source_key"]))
            if "source_namespace" in row.keys()
            else None
        ),
        target_scope_key=(
            (str(row["target_namespace"]), str(row["target_key"]))
            if "target_namespace" in row.keys()
            else None
        ),
        relation=row["relation"],
        priority=row["priority"],
        metadata=metadata,
    )


def _row_to_setting(row: sqlite3.Row) -> ScopedSettingRecord:
    return ScopedSettingRecord(
        id=row["id"],
        scope_id=row["scope_id"],
        name=row["name"],
        value=json.loads(row["value_json"]),
        updated_at=row["updated_at"],
    )


def _row_to_alias(row: sqlite3.Row) -> ScopedAliasRecord:
    raw_meta = row["metadata_json"] if "metadata_json" in row.keys() else None
    metadata = json.loads(raw_meta) if raw_meta else {}
    return ScopedAliasRecord(
        id=row["id"],
        scope_id=row["scope_id"],
        kind=row["kind"],
        alias=row["alias"],
        target_id=row["target_id"],
        target_slug=row["target_slug"],
        metadata=metadata,
    )
