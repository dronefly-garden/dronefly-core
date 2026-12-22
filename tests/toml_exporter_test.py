from __future__ import annotations

import json
from pathlib import Path
import tomllib

from dronefly.core.workspace.db import (
    connect_sqlite,
    initialize_schema,
    server_event_scope_key,
    upsert_alias,
    upsert_membership,
    upsert_scope,
    upsert_scope_link,
    upsert_setting,
    upsert_user_profile,
)
from dronefly.core.workspace.red_json_importer import build_from_red_settings_json
from dronefly.core.workspace.toml_builder import build_from_toml
from dronefly.core.workspace.toml_exporter import (
    export_workspace_to_toml,
    export_workspace_to_toml_text,
)
from dronefly.core.models.workspace import (
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
    scope_key_to_path,
    scope_path_to_key,
)


def _make_db() -> object:
    conn = connect_sqlite(":memory:")
    initialize_schema(conn)
    return conn


def test_export_empty_workspace_produces_valid_toml() -> None:
    conn = _make_db()
    try:
        text = export_workspace_to_toml_text(conn)
        parsed = tomllib.loads(text)
        assert isinstance(parsed, dict)
    finally:
        conn.close()


def test_workspace_toml_overlay_reads_canonical_toml(tmp_path: Path) -> None:
    """ReadOnlyTomlOverlay reads the same TOML layout the exporter writes."""
    from dronefly.core.controllers.scope_resolver import ReadOnlyTomlOverlay

    toml_path = tmp_path / "config.toml"
    toml_path.write_text(
        """
[defaults]
per_page = 20

[aliases.place]
blufftrail = 888
""",
        encoding="utf-8",
    )

    overlay = ReadOnlyTomlOverlay.from_file(toml_path)
    found, value = overlay.get_setting(("workspace", "global"), "per_page")
    assert found is True
    assert value == 20

    rec = overlay.get_alias(("workspace", "global"), "place", "blufftrail")
    assert rec is not None
    assert rec.target_id == 888

    miss_found, _ = overlay.get_setting(("workspace", "global"), "missing")
    assert miss_found is False
    assert overlay.get_alias(("workspace", "global"), "place", "nope") is None


def test_non_structural_link_round_trip(tmp_path: Path) -> None:
    """Non-structural [[link]] entries (path form) survive a TOML round trip."""
    src = tmp_path / "workspace.toml"
    src.write_text(
        """
[workspace.1]

[[link]]
source = "workspace.1"
target = "workspace.global"
relation = "review"
priority = 5
""",
        encoding="utf-8",
    )
    bundle = build_from_toml(src)
    assert any(
        link.relation == "review"
        and link.priority == 5
        and link.source_scope_key == ("workspace", "1")
        and link.target_scope_key == ("workspace", "global")
        for link in bundle.links
    )

    conn = _make_db()
    try:
        for sc in bundle.scopes:
            upsert_scope(conn, sc)
        for link in bundle.links:
            if link.relation not in {"contains", "inherits", "owns_event"}:
                upsert_scope_link(conn, link)
        text = export_workspace_to_toml_text(conn)
        parsed = tomllib.loads(text)
        link_tables = parsed.get("link", [])
        if isinstance(link_tables, dict):
            link_tables = [link_tables]
        assert any(
            entry.get("source") == "workspace.1"
            and entry.get("target") == "workspace.global"
            for entry in link_tables
        )
        assert "member" not in text
    finally:
        conn.close()


def test_export_includes_scopes_aliases_profiles_events_and_tokens() -> None:
    conn = _make_db()
    try:
        upsert_scope(
            conn,
            ScopeRecord(
                namespace="workspace",
                key="global",
                label="Global Config",
                created_at="2026-12-01T00:00:00Z",
                metadata={"env": "prod"},
            ),
        )
        upsert_setting(
            conn,
            ScopedSettingRecord(
                scope_key=("workspace", "global"),
                name="default_locale",
                value="en-CA",
            ),
        )
        upsert_alias(
            conn,
            ScopedAliasRecord(
                scope_key=("workspace", "global"),
                kind="place",
                alias="ns",
                target_id=6789,
                target_slug="nova-scotia-ca",
                metadata={"region": "atlantic"},
            ),
        )

        upsert_scope(
            conn,
            ScopeRecord(namespace="user", key="1001", label="benarmstrong"),
        )
        upsert_user_profile(
            conn,
            UserProfileRecord(
                user_scope_key=("user", "1001"),
                inat_user_id=424242,
                inat_place_id=6789,
                lang="en",
                known_all=True,
            ),
        )
        upsert_setting(
            conn,
            ScopedSettingRecord(
                scope_key=("user", "1001"),
                name="digest_mode",
                value="daily",
            ),
        )

        srv_id = "9876543210"
        ev_local_id = "1"
        proj_id = 29487
        ev_key = server_event_scope_key(srv_id, ev_local_id)
        upsert_scope(
            conn, ScopeRecord(namespace="workspace", key=srv_id, label="iNat Server")
        )
        upsert_setting(
            conn,
            ScopedSettingRecord(
                scope_key=("workspace", srv_id), name="prefix", value="!"
            ),
        )
        upsert_scope(
            conn,
            ScopeRecord(
                namespace=ev_key[0], key=ev_key[1], label="Team Rainbow Lorikeets"
            ),
        )
        upsert_setting(
            conn,
            ScopedSettingRecord(
                scope_key=ev_key, name="inat_project_id", value=proj_id
            ),
        )
        upsert_alias(
            conn,
            ScopedAliasRecord(
                scope_key=ev_key,
                kind="event",
                alias="lorikeets",
                target_id=proj_id,
            ),
        )
        upsert_alias(
            conn,
            ScopedAliasRecord(
                scope_key=ev_key,
                kind="event",
                alias="loris",
                target_id=proj_id,
            ),
        )

        upsert_scope_link(
            conn,
            ScopeLinkRecord(
                source_scope_key=("workspace", srv_id),
                target_scope_key=("workspace", "global"),
                relation="inherits",
                priority=10,
            ),
        )

        # Public role/sign-up token granting team color & blitz channel access
        upsert_membership(
            conn,
            ScopeMembershipRecord(
                scope_key=ev_key,
                member_scope_key=("user", "1001"),
                role="participant",
                token="role-lorikeet-team",
                active=True,
            ),
        )

        text = export_workspace_to_toml_text(conn)
        parsed = tomllib.loads(text)

        assert parsed["_label"] == "Global Config"
        assert parsed["_env"] == "prod"
        assert parsed["default_locale"] == "en-CA"
        assert parsed["aliases"]["place"]["ns"] == {
            "id": 6789,
            "slug": "nova-scotia-ca",
            "region": "atlantic",
        }
        assert parsed["user"]["1001"]["inat_user_id"] == 424242
        assert parsed["user"]["1001"]["known_all"] is True
        assert parsed["user"]["1001"]["digest_mode"] == "daily"

        ws_section = parsed["workspace"][srv_id]
        assert ws_section["prefix"] == "!"
        ev_section = ws_section["event"][ev_local_id]
        assert ev_section["_label"] == "Team Rainbow Lorikeets"
        assert ev_section["inat_project_id"] == proj_id
        assert ev_section["alias"] == ["lorikeets", "loris"]

        # Memberships are nested under their owning event section
        nested_memberships = ev_section.get("membership", [])
        if isinstance(nested_memberships, dict):
            nested_memberships = [nested_memberships]
        assert any(
            m.get("token") == "role-lorikeet-team"
            and m.get("active") is True
            and m.get("member") == "user.1001"
            for m in nested_memberships
        )
        # Structural links are derived from nesting and not exported
        assert "link" not in parsed
    finally:
        conn.close()


def test_export_to_file_and_round_trip_via_toml_builder(tmp_path: Path) -> None:
    conn = _make_db()
    try:
        upsert_scope(
            conn, ScopeRecord(namespace="workspace", key="global", label="Root")
        )
        upsert_setting(
            conn,
            ScopedSettingRecord(
                scope_key=("workspace", "global"), name="flag", value=True
            ),
        )
        upsert_alias(
            conn,
            ScopedAliasRecord(
                scope_key=("workspace", "global"),
                kind="place",
                alias="ns",
                target_id=6789,
                target_slug="nova-scotia-ca",
            ),
        )

        exported_file = export_workspace_to_toml(
            conn, tmp_path / "exported" / "workspace.toml"
        )
        assert exported_file.is_file()

        rebuilt = build_from_toml(exported_file)
        assert any(
            st.scope_key == ("workspace", "global")
            and st.name == "flag"
            and st.value is True
            for st in rebuilt.settings
        )
        assert any(
            al.kind == "place" and al.alias == "ns" and al.target_id == 6789
            for al in rebuilt.aliases
        )
    finally:
        conn.close()


def test_format_handles_keys_with_dots_and_slashes() -> None:
    conn = _make_db()
    try:
        upsert_scope(conn, ScopeRecord(namespace="workspace", key="global"))
        upsert_setting(
            conn,
            ScopedSettingRecord(
                scope_key=("workspace", "global"),
                name="inat.api/timeout",
                value=30,
            ),
        )

        text = export_workspace_to_toml_text(conn)
        parsed = tomllib.loads(text)
        assert parsed["inat.api/timeout"] == 30
    finally:
        conn.close()


def test_port_scopes_path_round_trip() -> None:
    """channel/member paths use the same composite-key convention as events."""
    assert scope_path_to_key(("channel", "123")) == ("channel", "123")
    assert scope_key_to_path(("channel", "123")) == ("channel", "123")
    assert scope_path_to_key(("member", "111", "222")) == ("member", "111:222")
    assert scope_key_to_path(("member", "111:222")) == ("member", "111", "222")


def test_channel_and_member_scopes_round_trip(tmp_path: Path) -> None:
    """Opaque port-specific scopes survive build -> DB -> export -> build."""
    src = tmp_path / "workspace.toml"
    src.write_text(
        """
[channel.987654321]
autoobs = true
autoobs_preview = false
dot_taxon = false

[member.111.222]
auto_respond = true

[member.111.333]
auto_respond = false
""",
        encoding="utf-8",
    )

    bundle = build_from_toml(src)
    assert any(sc.scope_key == ("channel", "987654321") for sc in bundle.scopes)
    assert any(sc.scope_key == ("member", "111:222") for sc in bundle.scopes)
    assert any(
        s.scope_key == ("channel", "987654321")
        and s.name == "autoobs"
        and s.value is True
        for s in bundle.settings
    )
    assert any(
        s.scope_key == ("member", "111:222")
        and s.name == "auto_respond"
        and s.value is True
        for s in bundle.settings
    )

    conn = _make_db()
    try:
        for sc in bundle.scopes:
            upsert_scope(conn, sc)
        for st in bundle.settings:
            if st.scope_key is not None:
                upsert_setting(conn, st)

        text = export_workspace_to_toml_text(conn)
        parsed = tomllib.loads(text)
        assert parsed["channel"]["987654321"]["autoobs"] is True
        assert parsed["channel"]["987654321"]["dot_taxon"] is False  # type: ignore[operator]
        assert parsed["member"]["111"]["222"]["auto_respond"] is True
        assert parsed["member"]["111"]["333"]["auto_respond"] is False  # type: ignore[operator]

        second = tmp_path / "reexport.toml"
        second.write_text(text, encoding="utf-8")
        bundle2 = build_from_toml(second)
        assert {
            (s.scope_key, s.name, json.dumps(s.value, sort_keys=True))
            for s in bundle2.settings
        } == {
            (s.scope_key, s.name, json.dumps(s.value, sort_keys=True))
            for s in bundle.settings
        }

        # The skip flags omit the port-specific sections entirely.
        text_no_port = export_workspace_to_toml_text(
            conn, include_channel_scopes=False, include_member_scopes=False
        )
        parsed_no_port = tomllib.loads(text_no_port)
        assert "channel" not in parsed_no_port
        assert "member" not in parsed_no_port
    finally:
        conn.close()


def test_red_json_import_preserves_every_section(tmp_path: Path) -> None:
    """Every Red INatCog section and key lands in the bundle; nothing is lost."""
    red_json = {
        "1607": {
            "GLOBAL": {"home": 97394, "schema_version": 4},
            "GUILD": {
                "111": {
                    "autoobs": True,
                    "autoobs_preview": False,
                    "listen": True,
                    "active_role": 555,
                    "bot_prefixes": ["!"],
                    "server": 999,
                    "home": 4242,
                    "places": {"can": 6712},
                    "projects": {"big": 29487},
                    "event_projects": {
                        "ever": {
                            "project_id": 29487,
                            "main": True,
                            "role": None,
                            "emoji": None,
                            "teams": None,
                        }
                    },
                }
            },
            "TEXTCHANNEL": {
                "555": {"autoobs": True, "autoobs_preview": False, "dot_taxon": True}
            },
            "MEMBER": {"111": {"222": {"auto_respond": True}}},
            "USER": {
                # full profile incl. lang and DM marker
                "222": {
                    "inat_user_id": 424242,
                    "home": 6789,
                    "known_in": [111, 0],
                    "known_all": False,
                    "lang": "en",
                },
                # only lang: must not be dropped
                "333": {"lang": "de"},
                # banned only
                "444": {"banned": True},
            },
        }
    }
    settings_path = tmp_path / "settings.json"
    settings_path.write_text(json.dumps(red_json), encoding="utf-8")

    bundle = build_from_red_settings_json(settings_path)

    def setting(scope_key, name):
        for s in bundle.settings:
            if s.scope_key == scope_key and s.name == name:
                return s.value
        return None

    # GLOBAL -> ("workspace", "global"); schema_version is bot state, skipped
    assert setting(("workspace", "global"), "home") == 97394
    assert setting(("workspace", "global"), "inat_place_id") == 97394
    assert setting(("workspace", "global"), "schema_version") is None

    # GUILD -> ("workspace", gid): untouched keys stored verbatim
    ws = ("workspace", "111")
    assert setting(ws, "autoobs") is True
    assert setting(ws, "listen") is True
    assert setting(ws, "active_role") == 555
    assert setting(ws, "bot_prefixes") == ["!"]
    assert setting(ws, "server") == ["workspace", "999"]
    assert setting(ws, "inat_place_id") == 4242
    assert any(
        a.scope_key == ws and a.kind == "place" and a.target_id == 6712
        for a in bundle.aliases
    )
    assert any(
        a.scope_key == ws and a.kind == "project" and a.target_id == 29487
        for a in bundle.aliases
    )

    # TEXTCHANNEL -> ("channel", cid)
    assert setting(("channel", "555"), "autoobs") is True
    assert setting(("channel", "555"), "dot_taxon") is True

    # MEMBER -> ("member", "gid:uid")
    assert setting(("member", "111:222"), "auto_respond") is True
    assert ("member", "111:222") in {(sc.namespace, sc.key) for sc in bundle.scopes}

    # USER: lang is a profile column now; the DM marker is a setting, and
    # lang-only / banned-only users are kept
    assert any(
        p.user_scope_key == ("user", "222")
        and p.inat_user_id == 424242
        and p.lang == "en"
        for p in bundle.profiles
    )
    assert setting(("user", "222"), "known_dm") is True
    assert any(
        m.scope_key == ws and m.member_scope_key == ("user", "222")
        for m in bundle.memberships
    )
    assert ("workspace", "0") not in {(sc.namespace, sc.key) for sc in bundle.scopes}
    assert any(
        p.user_scope_key == ("user", "333") and p.lang == "de" for p in bundle.profiles
    )
    assert setting(("user", "444"), "banned") is True
