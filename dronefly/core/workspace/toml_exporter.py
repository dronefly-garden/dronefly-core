from __future__ import annotations

import json
from pathlib import Path
import sqlite3
from typing import Any

from ..models.workspace import (
    ScopeKey,
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
)


def _format_toml_key(part: str) -> str:
    if part and all(ch.isalnum() or ch in ("_", "-") for ch in part):
        return part
    return json.dumps(part)


def _format_toml_value(val: Any) -> str:
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, int):
        return str(val)
    if isinstance(val, float):
        return repr(val)
    if isinstance(val, str):
        return json.dumps(val)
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


def _emit_table_header(parts: list[str]) -> str:
    return "[" + ".".join(_format_toml_key(p) for p in parts) + "]"


def _emit_array_table_header(parts: list[str]) -> str:
    return "[[" + ".".join(_format_toml_key(p) for p in parts) + "]]"


def export_workspace_to_toml_text(
    conn: sqlite3.Connection,
    *,
    root_scope_key: ScopeKey = ("workspace", "global"),
) -> str:
    """Serialize SQLite Schema v5 workspace state into a TOML document string."""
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

    def emit_scope_meta_and_settings(sc: ScopeRecord | None, skey: ScopeKey) -> None:
        if sc is not None:
            if sc.label is not None:
                lines.append(f"_label = {_format_toml_value(sc.label)}")
            if sc.created_at is not None:
                lines.append(f"_created_at = {_format_toml_value(sc.created_at)}")
            if sc.updated_at is not None:
                lines.append(f"_updated_at = {_format_toml_value(sc.updated_at)}")
            for mk, mv in sc.metadata.items():
                lines.append(
                    f"{_format_toml_key('_' + str(mk))} = {_format_toml_value(mv)}"
                )
        for st in settings_by_scope.get(skey, []):
            lines.append(
                f"{_format_toml_key(st.name)} = {_format_toml_value(st.value)}"
            )

    # Root scope settings/metadata at top level
    emit_scope_meta_and_settings(scopes_by_key.get(root_scope_key), root_scope_key)

    # Root scope aliases grouped under [aliases.<kind>]
    aliases_by_kind: dict[str, list[ScopedAliasRecord]] = {}
    for al in aliases_by_scope.get(root_scope_key, []):
        aliases_by_kind.setdefault(al.kind, []).append(al)
    for kind, items in aliases_by_kind.items():
        lines.append("")
        lines.append(_emit_table_header(["aliases", kind]))
        for al in items:
            entry: dict[str, Any] = {}
            if al.target_id is not None:
                entry["id"] = al.target_id
            if al.target_slug is not None:
                entry["slug"] = al.target_slug
            entry.update(al.metadata)
            lines.append(f"{_format_toml_key(al.alias)} = {_format_toml_value(entry)}")

    # User profiles under [user.<key>]
    for prof in profiles:
        if prof.user_scope_key is None or prof.user_scope_key[0] != "user":
            continue
        ukey = prof.user_scope_key[1]
        sc = scopes_by_key.get(prof.user_scope_key)
        lines.append("")
        lines.append(_emit_table_header(["user", ukey]))
        lines.append(f"_created_at = {_format_toml_value(prof.created_at)}")
        lines.append(f"_updated_at = {_format_toml_value(prof.updated_at)}")
        if sc and sc.label is not None:
            lines.append(f"_label = {_format_toml_value(sc.label)}")
        if prof.inat_user_id is not None:
            lines.append(f"inat_user_id = {_format_toml_value(prof.inat_user_id)}")
        if prof.inat_place_id is not None:
            lines.append(f"inat_place_id = {_format_toml_value(prof.inat_place_id)}")
        if prof.lang is not None:
            lines.append(f"lang = {_format_toml_value(prof.lang)}")
        lines.append(f"known_all = {_format_toml_value(prof.known_all)}")
        for st in settings_by_scope.get(prof.user_scope_key, []):
            lines.append(
                f"{_format_toml_key(st.name)} = {_format_toml_value(st.value)}"
            )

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

    for ws in workspace_scopes:
        ws_key = (ws.namespace, ws.key)
        lines.append("")
        lines.append(_emit_table_header(["workspace", ws.key]))
        emit_scope_meta_and_settings(ws, ws_key)

        for ev_id, ev_sc in events_by_server.get(ws.key, []):
            ev_key = (ev_sc.namespace, ev_sc.key)
            lines.append("")
            lines.append(_emit_table_header(["workspace", ws.key, "event", ev_id]))
            emit_scope_meta_and_settings(ev_sc, ev_key)
            ev_aliases = aliases_by_scope.get(ev_key, [])
            if ev_aliases:
                alias_names = [a.alias for a in ev_aliases]
                target_ids = {
                    a.target_id for a in ev_aliases if a.target_id is not None
                }
                if len(target_ids) == 1:
                    lines.append(
                        f"project_id = {_format_toml_value(next(iter(target_ids)))}"
                    )
                lines.append(f"alias = {_format_toml_value(alias_names)}")

    # Links & memberships if present
    for link in links:
        if link.source_scope_key and link.target_scope_key:
            lines.append("")
            lines.append(_emit_array_table_header(["link"]))
            lines.append(f"source = {_format_toml_value(list(link.source_scope_key))}")
            lines.append(f"target = {_format_toml_value(list(link.target_scope_key))}")
            lines.append(f"relation = {_format_toml_value(link.relation)}")
            lines.append(f"priority = {_format_toml_value(link.priority)}")

    for mem in memberships:
        if mem.scope_key and mem.member_scope_key:
            lines.append("")
            lines.append(_emit_array_table_header(["membership"]))
            lines.append(f"_created_at = {_format_toml_value(mem.created_at)}")
            lines.append(f"_updated_at = {_format_toml_value(mem.updated_at)}")
            lines.append(f"scope = {_format_toml_value(list(mem.scope_key))}")
            lines.append(f"member = {_format_toml_value(list(mem.member_scope_key))}")
            lines.append(f"role = {_format_toml_value(mem.role)}")
            lines.append(f"active = {_format_toml_value(mem.active)}")
            if mem.token is not None:
                lines.append(f"token = {_format_toml_value(mem.token)}")

    return "\n".join(lines).lstrip() + ("\n" if lines else "")


def export_workspace_to_toml(
    conn: sqlite3.Connection,
    out_path: str | Path,
    *,
    root_scope_key: ScopeKey = ("workspace", "global"),
) -> Path:
    """Write exported TOML workspace state to disk and return the output Path."""
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        export_workspace_to_toml_text(conn, root_scope_key=root_scope_key),
        encoding="utf-8",
    )
    return target
