from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import tomllib

from dronefly.core.workspace.db import connect_sqlite, initialize_schema
from dronefly.core.workspace.toml_builder import build_from_toml, event_scope_key
from dronefly.core.workspace.toml_exporter import export_workspace_to_toml_text


def _seed_bundle(conn: sqlite3.Connection, bundle) -> None:
    """Minimal helper to verify WorkspaceBundle records upsert cleanly into SQLite."""
    scope_ids: dict[tuple[str, str], int] = {}

    with conn:
        for sc in bundle.scopes:
            meta_json = json.dumps(sc.metadata) if sc.metadata else None
            conn.execute(
                """
                INSERT INTO scopes (namespace, key, label, metadata_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (namespace, key) DO UPDATE SET
                    label = COALESCE(excluded.label, scopes.label),
                    metadata_json = COALESCE(excluded.metadata_json, scopes.metadata_json),
                    updated_at = COALESCE(excluded.updated_at, scopes.updated_at)
                """,
                (
                    sc.namespace,
                    sc.key,
                    sc.label,
                    meta_json,
                    sc.created_at,
                    sc.updated_at,
                ),
            )
            row = conn.execute(
                "SELECT id FROM scopes WHERE namespace = ? AND key = ?",
                (sc.namespace, sc.key),
            ).fetchone()
            assert row is not None
            scope_ids[(sc.namespace, sc.key)] = int(row["id"])

        for link in bundle.links:
            if link.source_scope_key is None or link.target_scope_key is None:
                continue
            src_id = scope_ids[link.source_scope_key]
            tgt_id = scope_ids[link.target_scope_key]
            meta_json = json.dumps(link.metadata) if link.metadata else None
            conn.execute(
                """
                INSERT INTO scope_links (
                    source_scope_id, target_scope_id, relation, priority, metadata_json
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (source_scope_id, target_scope_id, relation) DO UPDATE SET
                    priority = excluded.priority,
                    metadata_json = COALESCE(excluded.metadata_json, scope_links.metadata_json)
                """,
                (src_id, tgt_id, link.relation, link.priority, meta_json),
            )

        for st in bundle.settings:
            if st.scope_key is None:
                continue
            sid = scope_ids[st.scope_key]
            conn.execute(
                """
                INSERT INTO scoped_settings (scope_id, name, value_json, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (scope_id, name) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = COALESCE(excluded.updated_at, scoped_settings.updated_at)
                """,
                (sid, st.name, json.dumps(st.value), st.updated_at),
            )

        for al in bundle.aliases:
            if al.scope_key is None:
                continue
            sid = scope_ids[al.scope_key]
            meta_json = json.dumps(al.metadata) if al.metadata else None
            conn.execute(
                """
                INSERT INTO scoped_aliases (
                    scope_id, kind, alias, target_id, target_slug, metadata_json
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (scope_id, kind, alias) DO UPDATE SET
                    target_id = excluded.target_id,
                    target_slug = excluded.target_slug,
                    metadata_json = COALESCE(excluded.metadata_json, scoped_aliases.metadata_json)
                """,
                (sid, al.kind, al.alias, al.target_id, al.target_slug, meta_json),
            )

        for prof in bundle.profiles:
            if prof.user_scope_key is None:
                continue
            uid = scope_ids[prof.user_scope_key]
            conn.execute(
                """
                INSERT INTO user_profiles (
                    user_scope_id, inat_user_id, inat_place_id, lang, known_all,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_scope_id) DO UPDATE SET
                    inat_user_id = COALESCE(excluded.inat_user_id, user_profiles.inat_user_id),
                    inat_place_id = COALESCE(excluded.inat_place_id, user_profiles.inat_place_id),
                    lang = COALESCE(excluded.lang, user_profiles.lang),
                    known_all = excluded.known_all,
                    updated_at = COALESCE(excluded.updated_at, user_profiles.updated_at)
                """,
                (
                    uid,
                    prof.inat_user_id,
                    prof.inat_place_id,
                    prof.lang,
                    int(bool(prof.known_all)),
                    prof.created_at,
                    prof.updated_at,
                ),
            )


def test_workspace_toml_schema_round_trip(tmp_path: Path) -> None:
    """TOML -> bundle -> DB -> TOML -> bundle is lossless for the schema spec."""
    src = tmp_path / "workspace.toml"
    src.write_text(
        """
[defaults]
default_user = 1
inat_place_id = 6712

[cli]
per_page = 20

[user.1]
inat_user_id = 424242
inat_place_id = 6789
lang = "en"
known_all = true

[aliases.place]
can = 6712

[workspace.1]
_label = "Halifax"
member_event = 1

[workspace.1.defaults]
inat_place_id = 130864

[workspace.1.aliases.place]
hfx = 27573

[workspace.1.event.1]
_label = "ever"
alias = "ever"
inat_project_id = 29487
main = true
emoji = ["😆"]

[[workspace.1.event.1.membership]]
member = ["user", 1]
role = "member"
""",
        encoding="utf-8",
    )

    bundle = build_from_toml(src)

    # member_event expands from the bare local id to the DB scope key
    assert any(
        s.scope_key == ("workspace", "1")
        and s.name == "member_event"
        and s.value == ["event", "1:1"]
        for s in bundle.settings
    )
    # default_user expands to the user scope key
    assert any(
        s.scope_key == ("workspace", "global")
        and s.name == "default_user"
        and s.value == ["user", "1"]
        for s in bundle.settings
    )
    # event aliases point at the iNat project id, not the local event id
    assert any(
        a.scope_key == ("event", "1:1")
        and a.kind == "event"
        and a.alias == "ever"
        and a.target_id == 29487
        for a in bundle.aliases
    )
    assert any(
        m.scope_key == ("event", "1:1") and m.member_scope_key == ("user", "1")
        for m in bundle.memberships
    )
    # workspace defaults were merged as plain settings, not a dict setting
    assert not any(
        s.scope_key == ("workspace", "1") and s.name == "defaults"
        for s in bundle.settings
    )
    assert any(
        s.scope_key == ("workspace", "1")
        and s.name == "inat_place_id"
        and s.value == 130864
        for s in bundle.settings
    )

    conn = connect_sqlite(":memory:")
    initialize_schema(conn)
    ctrl_applyBundle(conn, bundle)

    first = export_workspace_to_toml_text(conn)
    parsed = tomllib.loads(first)
    assert parsed["workspace"]["1"]["member_event"] == 1
    # membership member renders as a child-scope reference; "user" is not a
    # child of the event scope so it uses the dotted path form
    assert parsed["workspace"]["1"]["event"]["1"]["membership"][0]["member"] == "user.1"
    assert parsed["workspace"]["1"]["event"]["1"]["inat_project_id"] == 29487
    # [defaults] merged into the global scope, and [cli] rendered back
    assert parsed["default_user"] == 1
    assert parsed["cli"]["per_page"] == 20
    assert parsed["aliases"]["place"]["can"] == {"id": 6712}

    second = tmp_path / "reexport.toml"
    second.write_text(first, encoding="utf-8")
    bundle2 = build_from_toml(second)
    conn.close()

    assert {
        (s.scope_key, s.name, json.dumps(s.value, sort_keys=True))
        for s in bundle2.settings
    } == {
        (s.scope_key, s.name, json.dumps(s.value, sort_keys=True))
        for s in bundle.settings
    }
    assert {
        (a.scope_key, a.kind, a.alias, a.target_id, a.target_slug)
        for a in bundle2.aliases
    } == {
        (a.scope_key, a.kind, a.alias, a.target_id, a.target_slug)
        for a in bundle.aliases
    }
    assert {
        (m.scope_key, m.member_scope_key, m.role, m.active) for m in bundle2.memberships
    } == {
        (m.scope_key, m.member_scope_key, m.role, m.active) for m in bundle.memberships
    }


def ctrl_applyBundle(conn, bundle):  # helper alias kept short for test clarity
    from dronefly.core.workspace.db import (
        upsert_alias,
        upsert_membership,
        upsert_scope,
        upsert_setting,
        upsert_user_profile,
    )

    for sc in bundle.scopes:
        upsert_scope(conn, sc)
    for st in bundle.settings:
        if st.scope_key is not None:
            upsert_setting(conn, st)
    for al in bundle.aliases:
        if al.scope_key is not None:
            upsert_alias(conn, al)
    for prof in bundle.profiles:
        if prof.user_scope_key is not None:
            upsert_user_profile(conn, prof)
    for mem in bundle.memberships:
        if mem.scope_key is not None and mem.member_scope_key is not None:
            upsert_membership(conn, mem)


def test_build_from_toml_and_seed_sqlite(tmp_path: Path) -> None:
    places_dir = tmp_path / "places"
    places_dir.mkdir()
    (places_dir / "canada.toml").write_text(
        """
        [aliases.place]
        ns = { id = 6789, slug = "nova-scotia-ca", region = "atlantic" }
        """,
        encoding="utf-8",
    )

    root_toml = tmp_path / "workspace.toml"
    root_toml.write_text(
        """
        _label = "Global Config"
        _created_at = "2026-12-01T00:00:00Z"
        default_locale = "en-CA"

        [aliases]
        place = "./places/canada.toml"

        [user.1001]
        _label = "benarmstrong"
        inat_user_id = 424242
        inat_place_id = 6789
        lang = "en"
        known_all = true
        digest_mode = "daily"

        [workspace.9876543210]
        _label = "iNat Server"
        prefix = "!"

        [workspace.9876543210.event.1]
        _label = "Team Rainbow Lorikeets"
        alias = ["lorikeets", "loris"]
        inat_project_id = 29487
        active = true
        """,
        encoding="utf-8",
    )

    bundle = build_from_toml(root_toml)

    # Verify compound server + local event key and aliases. The section key
    # is the local event id, so the DB key is "<server>:<event>".
    ev_key = event_scope_key(9876543210, 1)
    assert ev_key == ("event", "9876543210:1")
    assert any(
        sc.namespace == ev_key[0]
        and sc.key == ev_key[1]
        and sc.label == "Team Rainbow Lorikeets"
        for sc in bundle.scopes
    )

    ev_aliases = {
        al.alias: al.target_id for al in bundle.aliases if al.scope_key == ev_key
    }
    assert ev_aliases == {"lorikeets": 29487, "loris": 29487}

    # Verify included alias file resolved relative to root_toml
    place_aliases = {al.alias: al for al in bundle.aliases if al.kind == "place"}
    assert "ns" in place_aliases
    assert place_aliases["ns"].target_id == 6789
    assert place_aliases["ns"].target_slug == "nova-scotia-ca"
    assert place_aliases["ns"].metadata == {
        "source_file": "places/canada.toml",
        "region": "atlantic",
    }

    # Verify user profile and extra user setting separation
    assert len(bundle.profiles) == 1
    assert bundle.profiles[0].inat_user_id == 424242
    assert bundle.profiles[0].known_all is True
    assert any(
        st.scope_key == ("user", "1001")
        and st.name == "digest_mode"
        and st.value == "daily"
        for st in bundle.settings
    )

    # Verify bundle seeds cleanly into SQLite
    conn = connect_sqlite(":memory:")
    initialize_schema(conn)
    _seed_bundle(conn, bundle)

    row = conn.execute("""
        SELECT al.target_id, al.metadata_json
        FROM scoped_aliases AS al
        JOIN scopes AS sc ON sc.id = al.scope_id
        WHERE sc.namespace = 'workspace' AND sc.key = 'global'
          AND al.kind = 'place' AND al.alias = 'ns'
        """).fetchone()
    assert row is not None
    assert row["target_id"] == 6789
    assert json.loads(row["metadata_json"]) == {
        "source_file": "places/canada.toml",
        "region": "atlantic",
    }
    conn.close()
