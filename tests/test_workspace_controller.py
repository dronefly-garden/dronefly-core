from __future__ import annotations

from collections.abc import Generator

import pytest

from dronefly.core.controllers.workspace_controller import WorkspaceController
from dronefly.core.workspace.db import connect_sqlite, initialize_schema


@pytest.fixture
def controller() -> Generator[WorkspaceController, None, None]:
    conn = connect_sqlite(":memory:")
    initialize_schema(conn)
    ctrl = WorkspaceController(conn)
    yield ctrl
    ctrl.close()


@pytest.mark.asyncio
async def test_user_profile_crud_and_multi_user_same_inat_id(
    controller: WorkspaceController,
) -> None:
    u1 = ("discord.user", "1001")
    u2 = ("discord.user", "1002")

    p1 = await controller.upsert_user_profile(
        u1,
        inat_user_id=42,
        inat_place_id=99,
        lang="en",
        known_all=True,
    )
    p2 = await controller.upsert_user_profile(u2, inat_user_id=42)

    assert p1.inat_user_id == 42
    assert p1.inat_place_id == 99
    assert p1.lang == "en"
    assert p1.known_all is True
    assert not hasattr(p1, "inat_login")

    matches = await controller.find_users_by_inat_id(42)
    assert [m.user_scope_id for m in matches] == [p1.user_scope_id, p2.user_scope_id]

    assert await controller.delete_user_profile(u2) is True
    assert await controller.get_user_profile(u2) is None
    assert await controller.delete_user_profile(u2) is False


@pytest.mark.asyncio
async def test_scope_listing_and_profile_field_updates(controller) -> None:
    user_key = ("user", "1001")
    profile = await controller.update_user_profile(
        user_key, inat_user_id=42, lang="en", known_all=True
    )
    assert profile.known_all is True
    profile = await controller.update_user_profile(
        user_key, lang=None, inat_user_id=None
    )
    assert profile.lang is None
    assert profile.inat_user_id is None
    assert profile.known_all is True
    assert not hasattr(profile, "inat_login")
    assert await controller.list_user_profiles() != []
    assert [p.user_scope_key for p in await controller.list_user_profiles()] == [
        user_key
    ]
    assert ("user", "1001") in [sc.scope_key for sc in await controller.list_scopes()]

    ws = ("workspace", "500")
    await controller.upsert_membership(ws, user_key)
    memberships = await controller.list_memberships_for_member(
        user_key, scope_namespace="workspace"
    )
    assert [(m.scope_key, m.member_scope_key) for m in memberships] == [(ws, user_key)]


@pytest.mark.asyncio
async def test_settings_aliases_links_and_memberships(
    controller: WorkspaceController,
) -> None:
    guild = ("discord.guild", "500")
    parent = ("global", "defaults")

    await controller.set_setting(guild, "lang", "fr")
    found, val = await controller.get_setting(guild, "lang")
    assert found is True
    assert val == "fr"
    assert await controller.delete_setting(guild, "lang") is True
    assert await controller.get_setting(guild, "lang") == (False, None)

    await controller.set_alias(guild, "place", "bluff", target_id=12345)
    alias_rec = await controller.get_alias(guild, "place", "bluff")
    assert alias_rec is not None
    assert alias_rec.target_id == 12345
    assert await controller.delete_alias(guild, "place", "bluff") is True
    assert await controller.get_alias(guild, "place", "bluff") is None

    await controller.link_scopes(guild, parent, relation="inherits", priority=10)
    assert await controller.get_linked_scope_keys(guild) == [(parent, 10)]
    links = await controller.list_links(guild)
    assert [(link.source_scope_key, link.target_scope_key) for link in links] == [
        (guild, parent)
    ]
    assert await controller.unlink_scopes(guild, parent) == 1
    assert await controller.get_linked_scope_keys(guild) == []

    user = ("discord.user", "777")
    mem = await controller.upsert_membership(guild, user, role="member", active=True)
    assert mem.active is True
    assert await controller.remove_membership(guild, user, role="member") == 1
    assert await controller.get_membership(guild, user, role="member") is None


@pytest.mark.asyncio
async def test_menu_session_crud_and_prune(controller: WorkspaceController) -> None:
    key = "500-600-700"
    state = {"version": 1, "menu_kind": "taxon", "nested": {"a": 1}}
    await controller.set_menu_session(key, "taxon", state, "2030-01-01T00:00:00+00:00")

    row = await controller.get_menu_session(key)
    assert row is not None
    assert row["menu_kind"] == "taxon"
    assert row["state"] == state
    assert row["expires_at"] == "2030-01-01T00:00:00+00:00"

    updated = {"version": 1, "menu_kind": "taxon", "changed": True}
    await controller.set_menu_session(
        key, "count", updated, "2030-01-02T00:00:00+00:00"
    )
    sessions = await controller.list_menu_sessions()
    assert list(sessions) == [key]
    assert sessions[key]["menu_kind"] == "count"
    assert sessions[key]["state"] == updated
    assert sessions[key]["expires_at"] == "2030-01-02T00:00:00+00:00"

    assert await controller.prune_menu_sessions("2029-01-01T00:00:00+00:00") == 0
    assert await controller.prune_menu_sessions("2030-01-03T00:00:00+00:00") == 1
    assert await controller.get_menu_session(key) is None

    await controller.set_menu_session(key, "taxon", state, "2030-01-01T00:00:00+00:00")
    assert await controller.delete_menu_session(key) is True
    assert await controller.delete_menu_session(key) is False


@pytest.mark.asyncio
async def test_corrupt_menu_session_is_surfaced_for_cleanup(
    controller: WorkspaceController,
) -> None:
    key = "500-600-701"
    await controller.set_menu_session(
        key,
        "taxon",
        {"version": 1, "menu_kind": "taxon"},
        "2030-01-01T00:00:00+00:00",
    )
    controller._conn.execute(
        "UPDATE menu_sessions SET state_blob = ? WHERE message_key = ?",
        (b"not compressed json", key),
    )
    controller._conn.commit()

    assert await controller.get_menu_session(key) is None
    sessions = await controller.list_menu_sessions()
    assert sessions[key]["state"] is None
