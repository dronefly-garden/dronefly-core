from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from dronefly.core.workspace.db import connect_sqlite, initialize_schema
from dronefly.core.workspace.toml_builder import build_from_toml, event_scope_key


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

        [workspace.9876543210.event.29487]
        _label = "Team Rainbow Lorikeets"
        alias = ["lorikeets", "loris"]
        active = true
        """,
        encoding="utf-8",
    )

    bundle = build_from_toml(root_toml)

    # Verify compound server + project event key and aliases
    ev_key = event_scope_key(9876543210, 29487)
    assert ev_key == ("event", "9876543210:29487")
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
