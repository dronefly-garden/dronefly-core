from __future__ import annotations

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
