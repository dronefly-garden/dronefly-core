from __future__ import annotations

from collections.abc import Generator

import pytest

from dronefly.core.controllers.workspace_controller import WorkspaceController
from dronefly.core.models.workspace_db import connect_sqlite, initialize_schema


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
        home_place_id=99,
        lang="en",
        known_all=True,
    )
    p2 = await controller.upsert_user_profile(u2, inat_user_id=42)

    assert p1.inat_user_id == 42
    assert p1.home_place_id == 99
    assert p1.lang == "en"
    assert p1.known_all is True
    assert not hasattr(p1, "inat_login")

    matches = await controller.find_users_by_inat_id(42)
    assert [m.user_scope_id for m in matches] == [p1.user_scope_id, p2.user_scope_id]

    assert await controller.delete_user_profile(u2) is True
    assert await controller.get_user_profile(u2) is None
    assert await controller.delete_user_profile(u2) is False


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
    assert await controller.unlink_scopes(guild, parent) == 1
    assert await controller.get_linked_scope_keys(guild) == []

    user = ("discord.user", "777")
    mem = await controller.upsert_membership(guild, user, role="member", active=True)
    assert mem.active is True
    assert await controller.remove_membership(guild, user, role="member") == 1
    assert await controller.get_membership(guild, user, role="member") is None
