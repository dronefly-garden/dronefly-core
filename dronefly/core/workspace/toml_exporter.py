from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

from dronefly.core.models.workspace import (
    ScopeKey,
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
    scope_key_to_path,
)
from dronefly.core.workspace.toml_builder import (
    STRUCTURAL_RELATIONS,
    is_scope_ref_setting,
)


def _toml_escape_string(val: str) -> str:
    """Escape a Python string as a TOML basic string (\"...\" with escapes)."""
    out: list[str] = []
    for ch in val:
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\b":
            out.append("\\b")
        elif ch == "\f":
            out.append("\\f")
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _format_toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, str):
        return _toml_escape_string(val)
    if isinstance(val, (list, tuple)):
        inner = ", ".join(_format_toml_value(item) for item in val)
        return f"[{inner}]"
    if isinstance(val, dict):
        parts = [
            f"{_format_toml_key(str(k))} = {_format_toml_value(v)}"
            for k, v in val.items()
        ]
        return "{ " + ", ".join(parts) + " }"
    raise TypeError(f"Unsupported TOML value type: {type(val).__name__}")


def _format_toml_key(part: str) -> str:
    if part and all(ch.isalnum() or ch in ("_", "-") for ch in part):
        return part
    return _toml_escape_string(part)


def _emit_table_header(parts: list[str]) -> str:
    return "[" + ".".join(_format_toml_key(p) for p in parts) + "]"


def _emit_array_table_header(parts: list[str]) -> str:
    return "[[" + ".".join(_format_toml_key(p) for p in parts) + "]]"


def export_workspace_to_toml_text(
    conn: sqlite3.Connection,
    *,
    root_scope_key: ScopeKey = ("workspace", "global"),
    include_channel_scopes: bool = True,
    include_member_scopes: bool = True,
) -> str:
    """Serialize SQLite Schema v5 workspace state into a TOML document string.

    ``include_channel_scopes`` / ``include_member_scopes`` control the
    port-specific opaque namespaces. They are exported by default so a dump
    is lossless; pass ``False`` to omit them (e.g. for a portable TOML config
    that must not mention Discord ids).
    """
    scope_rows = conn.execute("SELECT * FROM scopes ORDER BY id ASC").fetchall()
    scopes_by_id: dict[int, ScopeRecord] = {}
    scopes_by_key: dict[ScopeKey, ScopeRecord] = {}

    for r in scope_rows:
        meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
        rec = ScopeRecord(
            id=int(r["id"]),
            namespace=str(r["namespace"]),
            key=str(r["key"]),
            label=r["label"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            metadata=meta,
        )
        scopes_by_id[rec.id] = rec
        scopes_by_key[(rec.namespace, rec.key)] = rec

    setting_rows = conn.execute(
        "SELECT * FROM scoped_settings ORDER BY scope_id ASC, name ASC"
    ).fetchall()
    settings_by_scope: dict[ScopeKey, list[ScopedSettingRecord]] = {}
    for r in setting_rows:
        sc = scopes_by_id.get(int(r["scope_id"]))
        if sc is None:
            continue
        skey = (sc.namespace, sc.key)
        st = ScopedSettingRecord(
            id=int(r["id"]),
            scope_id=int(r["scope_id"]),
            scope_key=skey,
            name=str(r["name"]),
            value=json.loads(r["value_json"]),
            updated_at=r["updated_at"],
        )
        settings_by_scope.setdefault(skey, []).append(st)

    alias_rows = conn.execute(
        "SELECT * FROM scoped_aliases ORDER BY scope_id ASC, kind ASC, alias ASC"
    ).fetchall()
    aliases_by_scope: dict[ScopeKey, list[ScopedAliasRecord]] = {}
    for r in alias_rows:
        sc = scopes_by_id.get(int(r["scope_id"]))
        if sc is None:
            continue
        skey = (sc.namespace, sc.key)
        meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
        al = ScopedAliasRecord(
            id=int(r["id"]),
            scope_id=int(r["scope_id"]),
            scope_key=skey,
            kind=str(r["kind"]),
            alias=str(r["alias"]),
            target_id=r["target_id"],
            target_slug=r["target_slug"],
            metadata=meta,
        )
        aliases_by_scope.setdefault(skey, []).append(al)

    profile_rows = conn.execute("""
        SELECT up.*, sc.namespace, sc.key
        FROM user_profiles AS up
        JOIN scopes AS sc ON sc.id = up.user_scope_id
        ORDER BY up.id ASC
        """).fetchall()
    profiles: list[UserProfileRecord] = [
        UserProfileRecord(
            id=int(r["id"]),
            user_scope_id=int(r["user_scope_id"]),
            user_scope_key=(str(r["namespace"]), str(r["key"])),
            inat_user_id=r["inat_user_id"],
            inat_place_id=r["inat_place_id"],
            lang=r["lang"],
            known_all=bool(r["known_all"]),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
        for r in profile_rows
    ]

    link_rows = conn.execute("SELECT * FROM scope_links ORDER BY id ASC").fetchall()
    links: list[ScopeLinkRecord] = []
    for r in link_rows:
        src = scopes_by_id.get(int(r["source_scope_id"]))
        tgt = scopes_by_id.get(int(r["target_scope_id"]))
        meta = json.loads(r["metadata_json"]) if r["metadata_json"] else {}
        links.append(
            ScopeLinkRecord(
                id=int(r["id"]),
                source_scope_id=int(r["source_scope_id"]),
                target_scope_id=int(r["target_scope_id"]),
                source_scope_key=(src.namespace, src.key) if src else None,
                target_scope_key=(tgt.namespace, tgt.key) if tgt else None,
                relation=str(r["relation"]),
                priority=int(r["priority"]),
                metadata=meta,
            )
        )

    membership_rows = conn.execute("""
        SELECT m.*, sc.namespace AS ns, sc.key AS skey,
               ms.namespace AS mns, ms.key AS mkey
        FROM scope_memberships AS m
        JOIN scopes AS sc ON sc.id = m.scope_id
        JOIN scopes AS ms ON ms.id = m.member_scope_id
        ORDER BY m.id ASC
        """).fetchall()
    memberships: list[ScopeMembershipRecord] = [
        ScopeMembershipRecord(
            id=int(r["id"]),
            scope_id=int(r["scope_id"]),
            member_scope_id=int(r["member_scope_id"]),
            scope_key=(str(r["ns"]), str(r["skey"])),
            member_scope_key=(str(r["mns"]), str(r["mkey"])),
            role=str(r["role"]),
            token=r["token"],
            active=bool(r["active"]),
            created_at=r["created_at"],
            updated_at=r["updated_at"],
        )
        for r in membership_rows
    ]

    lines: list[str] = []

    def _render_setting_value(
        name: str, value: Any, owner_path: tuple[str, ...]
    ) -> Any:
        if not is_scope_ref_setting(name, value):
            return value
        ns, key = value
        # Property names that imply the namespace use a bare id (default_user,
        # member_event) -- this is the canonical form in the TOML schema
        if name == "default_user" and ns == "user":
            return int(key) if str(key).isdigit() else str(key)
        if name == "member_event" and ns == "event" and ":" in str(key):
            server_id, event_id = str(key).split(":", 1)
            if tuple(owner_path) == ("workspace", server_id):
                return int(event_id) if str(event_id).isdigit() else str(event_id)
        try:
            kind_path = scope_key_to_path((ns, str(key)))
        except ValueError:
            return [ns, str(key)]
        if len(kind_path) > len(owner_path) and kind_path[: len(owner_path)] == tuple(
            owner_path
        ):
            child_ns, child_key = (
                kind_path[len(owner_path)],
                kind_path[len(owner_path) + 1],
            )
            return [
                child_ns,
                int(child_key) if str(child_key).isdigit() else str(child_key),
            ]
        return ".".join(kind_path)

    def emit_scope_meta_and_settings(
        sc: ScopeRecord | None, skey: ScopeKey, owner_path: tuple[str, ...]
    ) -> None:
        if sc is not None:
            lines.append(f"_created_at = {_format_toml_value(sc.created_at)}")
            lines.append(f"_updated_at = {_format_toml_value(sc.updated_at)}")
            if sc.label is not None:
                lines.append(f"_label = {_format_toml_value(sc.label)}")
            for mk, mv in sc.metadata.items():
                lines.append(
                    f"{_format_toml_key('_' + str(mk))} = {_format_toml_value(mv)}"
                )
        for st in settings_by_scope.get(skey, []):
            rendered = _render_setting_value(st.name, st.value, owner_path)
            lines.append(
                f"{_format_toml_key(st.name)} = {_format_toml_value(rendered)}"
            )

    def emit_plain_scopes(
        namespace: str,
        path_parts: list[str],
        *,
        include_aliases: bool,
    ) -> None:
        """Emit opaque port-specific scopes ([<namespace>.<key>] sections).

        Core knows nothing about these namespaces; it round-trips their
        scopes, settings, aliases and memberships verbatim. ``include_aliases``
        is false for the ``channel`` namespace, whose settings are verbatim
        Red channel config (a ``places`` style dict would otherwise be
        mistaken for an alias table on re-import).
        """
        for sc in sorted(
            (s for s in scopes_by_id.values() if s.namespace == namespace),
            key=lambda s: s.key,
        ):
            skey = (sc.namespace, sc.key)
            try:
                header = [*path_parts, *scope_key_to_path(skey)[1:]]
            except ValueError:
                # Malformed key for a known composite namespace (e.g. a
                # member key without "<guild>:<user>"); skip rather than
                # failing the whole export.
                continue
            lines.append("")
            lines.append(_emit_table_header(header))
            emit_scope_meta_and_settings(sc, skey, scope_key_to_path(skey))
            if include_aliases:
                emit_aliases(skey, header)
            emit_memberships(skey, header, scope_key_to_path(skey))

    emit_scope_meta_and_settings(
        scopes_by_key.get(root_scope_key), root_scope_key, ("workspace", "global")
    )

    def emit_aliases(scope_key: ScopeKey, path_parts: list[str]) -> None:
        aliases_by_kind: dict[str, list[ScopedAliasRecord]] = {}
        for al in aliases_by_scope.get(scope_key, []):
            aliases_by_kind.setdefault(al.kind, []).append(al)
        for kind, items in aliases_by_kind.items():
            lines.append("")
            lines.append(_emit_table_header([*path_parts, kind]))
            for al in items:
                entry: dict[str, Any] = {}
                if al.target_id is not None:
                    entry["id"] = al.target_id
                if al.target_slug is not None:
                    entry["slug"] = al.target_slug
                entry.update(al.metadata)
                lines.append(
                    f"{_format_toml_key(al.alias)} = {_format_toml_value(entry)}"
                )

    emit_aliases(root_scope_key, ["aliases"])

    cli_key = ("cli", "default")
    if (
        cli_key in scopes_by_key
        or cli_key in settings_by_scope
        or cli_key in aliases_by_scope
    ):
        lines.append("")
        lines.append(_emit_table_header(["cli"]))
        emit_scope_meta_and_settings(scopes_by_key.get(cli_key), cli_key, ("cli",))
        emit_aliases(cli_key, ["cli", "aliases"])

    # User profiles under [user.<key>]
    for prof in profiles:
        if prof.user_scope_key is None or prof.user_scope_key[0] != "user":
            continue
        ukey = prof.user_scope_key[1]
        sc = scopes_by_key.get(prof.user_scope_key)
        lines.append("")
        lines.append(_emit_table_header(["user", ukey]))
        if sc and sc.label is not None:
            lines.append(f"_label = {_format_toml_value(sc.label)}")
        lines.append(f"_created_at = {_format_toml_value(prof.created_at)}")
        lines.append(f"_updated_at = {_format_toml_value(prof.updated_at)}")
        if prof.inat_user_id is not None:
            lines.append(f"inat_user_id = {_format_toml_value(prof.inat_user_id)}")
        if prof.inat_place_id is not None:
            lines.append(f"inat_place_id = {_format_toml_value(prof.inat_place_id)}")
        if prof.lang is not None:
            lines.append(f"lang = {_format_toml_value(prof.lang)}")
        lines.append(f"known_all = {_format_toml_value(prof.known_all)}")
        skip_setting_names = set()
        if prof.inat_user_id is not None:
            skip_setting_names.add("inat_user_id")
        if prof.inat_place_id is not None:
            skip_setting_names.add("inat_place_id")
        if prof.lang is not None:
            skip_setting_names.add("lang")
        for st in settings_by_scope.get(prof.user_scope_key, []):
            if st.name in skip_setting_names:
                continue
            rendered = _render_setting_value(st.name, st.value, ("user", ukey))
            lines.append(
                f"{_format_toml_key(st.name)} = {_format_toml_value(rendered)}"
            )
        emit_aliases(prof.user_scope_key, ["user", ukey, "aliases"])

    # Workspace scopes and nested server events ("event", f"{server_id}:{event_id}")
    workspace_scopes = [
        sc
        for sc in scopes_by_id.values()
        if sc.namespace == "workspace" and (sc.namespace, sc.key) != root_scope_key
    ]
    events_by_server: dict[str, list[tuple[str, ScopeRecord]]] = {}
    for sc in scopes_by_id.values():
        if sc.namespace == "event" and ":" in sc.key:
            srv_id, ev_id = sc.key.split(":", 1)
            events_by_server.setdefault(srv_id, []).append((ev_id, sc))

    # Memberships grouped by their owning scope for nested emission
    memberships_by_scope: dict[ScopeKey, list[ScopeMembershipRecord]] = {}
    for mem in memberships:
        if mem.scope_key:
            memberships_by_scope.setdefault(mem.scope_key, []).append(mem)

    def emit_memberships(
        scope_key: ScopeKey, path_parts: list[str], owner_path: tuple[str, ...]
    ) -> None:
        for mem in memberships_by_scope.get(scope_key, []):
            if mem.member_scope_key is None:
                continue
            lines.append("")
            lines.append(_emit_array_table_header([*path_parts, "membership"]))
            try:
                member_path = scope_key_to_path(mem.member_scope_key)
            except ValueError:
                member_path = None
            member_value: Any
            if (
                member_path
                and len(member_path) > len(owner_path)
                and member_path[: len(owner_path)] == tuple(owner_path)
            ):
                child_ns, child_key = (
                    member_path[len(owner_path)],
                    member_path[len(owner_path) + 1],
                )
                member_value = [
                    child_ns,
                    int(child_key) if str(child_key).isdigit() else str(child_key),
                ]
            elif member_path:
                member_value = ".".join(member_path)
            else:
                member_value = [
                    mem.member_scope_key[0],
                    str(mem.member_scope_key[1]),
                ]
            if mem.scope_key != scope_key:
                scope_value = _render_setting_value(
                    "scope", list(mem.scope_key), owner_path
                )
                lines.append(f"scope = {_format_toml_value(scope_value)}")
            lines.append(f"member = {_format_toml_value(member_value)}")
            lines.append(f"role = {_format_toml_value(mem.role)}")
            lines.append(f"active = {_format_toml_value(mem.active)}")
            if mem.token is not None:
                lines.append(f"token = {_format_toml_value(mem.token)}")
            if mem.created_at is not None:
                lines.append(f"_created_at = {_format_toml_value(mem.created_at)}")
            if mem.updated_at is not None:
                lines.append(f"_updated_at = {_format_toml_value(mem.updated_at)}")

    for ws in workspace_scopes:
        ws_key = (ws.namespace, ws.key)
        lines.append("")
        lines.append(_emit_table_header(["workspace", ws.key]))
        emit_scope_meta_and_settings(ws, ws_key, ("workspace", ws.key))
        emit_aliases(ws_key, ["workspace", ws.key, "aliases"])
        emit_memberships(ws_key, ["workspace", ws.key], ("workspace", ws.key))

        for ev_id, ev_sc in events_by_server.get(ws.key, []):
            ev_key = (ev_sc.namespace, ev_sc.key)
            lines.append("")
            lines.append(_emit_table_header(["workspace", ws.key, "event", ev_id]))
            emit_scope_meta_and_settings(
                ev_sc, ev_key, ("workspace", ws.key, "event", ev_id)
            )
            ev_aliases = aliases_by_scope.get(ev_key, [])
            if ev_aliases:
                alias_names = [a.alias for a in ev_aliases]
                lines.append(f"alias = {_format_toml_value(alias_names)}")
            emit_aliases(ev_key, ["workspace", ws.key, "event", ev_id, "aliases"])
            emit_memberships(
                ev_key,
                ["workspace", ws.key, "event", ev_id],
                ("workspace", ws.key, "event", ev_id),
            )

    # Port-specific opaque scopes (Discord-owned channel/member prefs)
    if include_channel_scopes:
        emit_plain_scopes("channel", ["channel"], include_aliases=False)
    if include_member_scopes:
        emit_plain_scopes("member", ["member"], include_aliases=True)

    # Non-structural links only; structural contains/owns_event/inherits links
    # are derived from section nesting and would duplicate data
    for link in links:
        if link.relation in STRUCTURAL_RELATIONS:
            continue
        if link.source_scope_key and link.target_scope_key:
            lines.append("")
            lines.append(_emit_array_table_header(["link"]))
            source_value = _render_setting_value(
                "source", list(link.source_scope_key), ("workspace", "global")
            )
            target_value = _render_setting_value(
                "target", list(link.target_scope_key), ("workspace", "global")
            )
            lines.append(f"source = {_format_toml_value(source_value)}")
            lines.append(f"target = {_format_toml_value(target_value)}")
            lines.append(f"relation = {_format_toml_value(link.relation)}")
            lines.append(f"priority = {_format_toml_value(link.priority)}")
            for mk, mv in link.metadata.items():
                lines.append(f"{_format_toml_key(str(mk))} = {_format_toml_value(mv)}")

    return "\n".join(lines).lstrip() + ("\n" if lines else "")


def export_workspace_to_toml(
    conn: sqlite3.Connection,
    out_path: str | Path,
    *,
    root_scope_key: ScopeKey = ("workspace", "global"),
    include_channel_scopes: bool = True,
    include_member_scopes: bool = True,
) -> Path:
    """Write exported TOML workspace state to disk and return the output Path."""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        export_workspace_to_toml_text(
            conn,
            root_scope_key=root_scope_key,
            include_channel_scopes=include_channel_scopes,
            include_member_scopes=include_member_scopes,
        ),
        encoding="utf-8",
    )
    return target
