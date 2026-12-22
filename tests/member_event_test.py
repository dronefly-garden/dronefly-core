from __future__ import annotations

import asyncio
from pathlib import Path

from dronefly.core.models.workspace import LayeredWorkspace
from dronefly.core.workspace.db import connect_sqlite, initialize_schema
from dronefly.core.workspace.toml_builder import build_from_toml


def test_layered_workspace_user_place_project_lookups(tmp_path: Path) -> None:
    """LayeredWorkspace user/place/project lookups resolve from the DB."""
    toml_path = tmp_path / "workspace.toml"
    toml_path.write_text(
        """
[workspace.1]
_label = "Halifax"

[workspace.1.aliases.place]
ns = 6853
hfx = 27573

[workspace.1.aliases.project]
ever = 48611

[workspace.2]
_label = "Hub"
server = ["workspace", "1"]
""",
        encoding="utf-8",
    )
    db_path = tmp_path / "state.db"
    conn = connect_sqlite(str(db_path))
    initialize_schema(conn)
    bundle = build_from_toml(toml_path)
    from dronefly.core.workspace.db import (
        upsert_alias,
        upsert_scope,
        upsert_setting,
    )

    for sc in bundle.scopes:
        upsert_scope(conn, sc)
    for st in bundle.settings:
        if st.scope_key is not None:
            upsert_setting(conn, st)
    for al in bundle.aliases:
        if al.scope_key is not None:
            upsert_alias(conn, al)
    conn.close()

    ws = LayeredWorkspace.from_paths(db_path, config_path=toml_path)
    try:
        # Seed a user profile keyed by Discord id (as the Red importer does)
        asyncio.run(
            ws.upsert_user_profile(
                ("user", "999"),
                inat_user_id=424242,
                inat_place_id=6789,
                lang="en",
            )
        )
        asyncio.run(ws.set_setting(("workspace", "1"), "inat_place_id", 130864))
        asyncio.run(ws.set_setting(("workspace", "global"), "inat_place_id", 6712))

        # user() resolves Discord object, local key, and iNat id
        class FakeDiscordUser:
            def __init__(self, id):
                self.id = id

        record = asyncio.run(ws.user(FakeDiscordUser(999)))
        assert record["inat_user_id"] == 424242
        assert record["inat_place_id"] == 6789
        assert record["lang"] == "en"

        record = asyncio.run(ws.user(424242))  # iNat id
        assert record["inat_user_id"] == 424242

        record = asyncio.run(ws.user("#999"))
        assert record["inat_user_id"] == 424242

        assert asyncio.run(ws.user(12345)) is None

        # place_id: numeric, alias, home (user -> workspace -> global)
        assert asyncio.run(ws.place_id("ns", scope_key=("workspace", "1"))) == 6853
        assert asyncio.run(ws.place_id(555, scope_key=("workspace", "1"))) == 555
        assert (
            asyncio.run(
                ws.place_id("home", FakeDiscordUser(999), scope_key=("workspace", "1"))
            )
            == 6789
        )
        assert asyncio.run(ws.place_id("home", scope_key=("workspace", "1"))) == 130864
        assert (
            asyncio.run(ws.place_id("home", scope_key=("workspace", "2"))) == 6712
        )  # via hub fallback to global

        # project_id: alias then hub fallback
        assert asyncio.run(ws.project_id("ever", scope_key=("workspace", "1"))) == 48611
        assert (
            asyncio.run(ws.project_id("missing", scope_key=("workspace", "1"))) is None
        )

        # get_event_projects via owns_event links
        asyncio.run(ws.get_or_create_scope(("workspace", "1")))
        asyncio.run(ws.get_or_create_scope(("event", "1:1")))
        asyncio.run(
            ws.link_scopes(("workspace", "1"), ("event", "1:1"), relation="owns_event")
        )
        asyncio.run(ws.set_setting(("event", "1:1"), "inat_project_id", 29487))
        asyncio.run(ws.set_setting(("event", "1:1"), "main", True))
        asyncio.run(ws.set_alias(("event", "1:1"), "event", "ever", target_id=29487))
        events = asyncio.run(ws.get_event_projects(scope_key=("workspace", "1")))
        assert events["ever"]["project_id"] == 29487
        assert events["ever"]["main"] is True
    finally:
        ws.close()


def test_layered_workspace_event_lookup_ignores_non_event_links(tmp_path: Path) -> None:
    """Only owns_event links contribute events, not arbitrary outgoing links."""
    ws = LayeredWorkspace.from_paths(tmp_path / "state.db")

    async def scenario():
        ws_key = ("workspace", "1")
        event_key = ("event", "1:1")
        other_key = ("workspace", "2")
        await ws.link_scopes(ws_key, event_key, relation="owns_event")
        await ws.link_scopes(ws_key, other_key, relation="inherits")
        await ws.set_setting(event_key, "inat_project_id", 29487)
        await ws.set_alias(event_key, "event", "ever", target_id=29487)
        await ws.set_alias(other_key, "event", "not_an_event", target_id=999)
        events = await ws.get_event_projects(scope_key=ws_key)
        assert events["ever"]["project_id"] == 29487
        assert "not_an_event" not in events

    try:
        asyncio.run(scenario())
    finally:
        ws.close()


def test_member_event_resolution_and_membership(tmp_path: Path) -> None:
    """member_event / is_member resolve through computed authority checks."""

    async def scenario():
        toml_path = tmp_path / "workspace.toml"
        toml_path.write_text(
            """
[workspace.1]
_label = "Halifax"
member_event = 1

[workspace.1.event.1]
alias = "ever"
inat_project_id = 29487
main = true
emoji = ["🦆"]
""",
            encoding="utf-8",
        )
        db_path = tmp_path / "state.db"
        ws = LayeredWorkspace.from_paths(db_path)
        try:
            bundle = build_from_toml(toml_path)

            async def apply(bundle: object) -> None:
                await ws.apply_bundle(bundle)

            await apply(bundle)
            await ws.upsert_user_profile(
                ("user", "1"), inat_user_id=424242, known_all=False
            )
            await ws.upsert_user_profile(
                ("user", "2"), inat_user_id=999333, known_all=True
            )
            await ws.upsert_membership(("workspace", "1"), ("user", "1"), active=True)
            await ws.upsert_membership(("workspace", "1"), ("user", "2"), active=True)

            member_key = await ws.member_event(("workspace", "1"))
            assert member_key == ("event", "1:1")
            abbrev = await ws.member_event_abbrev(("workspace", "1"))
            assert abbrev == "ever"
            settings = await ws.member_event_settings(("workspace", "1"))
            assert settings["inat_project_id"] == 29487
            assert settings["main"] is True
            assert settings["emoji"] == ["🦆"]

            # No stored event membership is consulted. Badge requires:
            # Discord member AND known_in AND iNat project observed-by.
            assert (
                await ws.is_member(
                    "1",
                    scope_key=("workspace", "1"),
                    discord_guild_member=lambda discord_id: True,
                    project_observed_by_ids=lambda _pid: [424242],
                )
                is True
            )
            assert (
                await ws.is_member(
                    "1",
                    scope_key=("workspace", "1"),
                    discord_guild_member=lambda discord_id: None,
                    project_observed_by_ids=lambda _pid: [424242],
                )
                is False
            )
            assert (
                await ws.is_member(
                    "1",
                    scope_key=("workspace", "1"),
                    discord_guild_member=lambda discord_id: True,
                    project_observed_by_ids=lambda _pid: [],
                )
                is False
            )

            # known_all alone cannot be used for the computed badge.
            assert (
                await ws.is_member(
                    "2",
                    scope_key=("workspace", "1"),
                    discord_guild_member=lambda discord_id: True,
                    project_observed_by_ids=lambda _pid: [999333],
                )
                is True
            )
            await ws.remove_membership(("workspace", "1"), ("user", "2"))
            assert (
                await ws.is_member(
                    "2",
                    scope_key=("workspace", "1"),
                    discord_guild_member=lambda discord_id: True,
                    project_observed_by_ids=lambda _pid: [999333],
                )
                is False
            )
        finally:
            ws.close()

    asyncio.run(scenario())
