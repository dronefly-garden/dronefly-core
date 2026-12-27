"""Test the capability -> role-setting policy and its resolvers."""

from __future__ import annotations

import pytest

from dronefly.core.models.workspace import LayeredWorkspace
from dronefly.core.permissions import (
    CAPABILITY_POLICIES,
    ROLE_SETTINGS,
    Capability,
    check_capability,
    membership_known_in,
    membership_role_holder,
)
from dronefly.core.workspace.db import MembershipRole


def test_capability_policies_and_role_settings() -> None:
    assert ROLE_SETTINGS == {
        Capability.MANAGE_PLACES: "manage_places_role",
        Capability.MANAGE_PROJECTS: "manage_projects_role",
        Capability.MANAGE_USERS: "manage_users_role",
    }
    places = CAPABILITY_POLICIES[Capability.MANAGE_PLACES]
    projects = CAPABILITY_POLICIES[Capability.MANAGE_PROJECTS]
    users = CAPABILITY_POLICIES[Capability.MANAGE_USERS]
    assert places.member_grants and places.known_in_when_role_unset
    assert projects.member_grants and projects.known_in_when_role_unset
    assert not users.member_grants
    assert not users.known_in_when_role_unset


@pytest.mark.asyncio
async def test_member_grant_is_places_and_projects_only() -> None:
    for capability in (Capability.MANAGE_PLACES, Capability.MANAGE_PROJECTS):
        assert await check_capability(capability, is_member=lambda: True) is True
    assert (
        await check_capability(Capability.MANAGE_USERS, is_member=lambda: True) is False
    )


@pytest.mark.asyncio
async def test_role_grant_is_independent_of_membership() -> None:
    """A role holder may manage places without being a full member (and vice versa)."""

    allowed = await check_capability(
        Capability.MANAGE_PLACES,
        role_value=42,
        is_member=lambda: False,
        role_holder=lambda value: value == 42,
    )
    assert allowed is True
    # A full member without the configured role still gets the member grant.
    member_allowed = await check_capability(
        Capability.MANAGE_PLACES,
        role_value=42,
        is_member=lambda: True,
        role_holder=lambda value: False,
    )
    assert member_allowed is True


@pytest.mark.asyncio
async def test_configured_role_denies_when_not_held() -> None:
    """When a role is configured, known_in alone no longer grants the capability."""

    denied = await check_capability(
        Capability.MANAGE_PLACES,
        role_value=42,
        is_member=lambda: False,
        is_known=lambda: True,
        role_holder=lambda value: False,
    )
    assert denied is False


@pytest.mark.asyncio
async def test_unresolvable_role_fails_closed() -> None:
    """A configured role that no longer resolves must not fall back to known_in."""

    # A Discord resolver returns False when guild.get_role(id) is None.
    assert (
        await check_capability(
            Capability.MANAGE_PLACES,
            role_value=999,
            is_known=lambda: True,
            role_holder=lambda value: False,
        )
        is False
    )
    # A missing resolver fails closed too.
    assert (
        await check_capability(
            Capability.MANAGE_PLACES, role_value=999, is_known=lambda: True
        )
        is False
    )


@pytest.mark.asyncio
async def test_known_in_default_when_role_unset() -> None:
    """No configured role: places/projects trust known_in users; users do not."""

    for capability in (Capability.MANAGE_PLACES, Capability.MANAGE_PROJECTS):
        assert await check_capability(capability, is_known=lambda: True) is True
        assert await check_capability(capability, is_known=lambda: False) is False
    assert (
        await check_capability(Capability.MANAGE_USERS, is_known=lambda: True) is False
    )


@pytest.mark.asyncio
async def test_role_grant_for_users() -> None:
    assert (
        await check_capability(
            Capability.MANAGE_USERS, role_value=7, role_holder=lambda value: value == 7
        )
        is True
    )
    assert (
        await check_capability(
            Capability.MANAGE_USERS, role_value=7, role_holder=lambda value: False
        )
        is False
    )
    # A full member never gets user management without the role.
    assert (
        await check_capability(
            Capability.MANAGE_USERS,
            role_value=7,
            is_member=lambda: True,
            role_holder=lambda value: False,
        )
        is False
    )


@pytest.mark.asyncio
async def test_membership_resolvers_for_non_discord_ports() -> None:
    store = LayeredWorkspace.from_paths(":memory:")
    try:
        workspace_key = ("workspace", "1")
        other_key = ("workspace", "2")
        user_key = ("user", "1")
        for key in (workspace_key, other_key, user_key):
            await store.get_or_create_scope(key)
        await store.upsert_membership(workspace_key, user_key, role="manager")

        holder = membership_role_holder(store, workspace_key, user_key)
        known = membership_known_in(store, workspace_key, user_key)

        assert await holder("manager") is True
        assert await holder(MembershipRole.MANAGER) is True
        assert await holder("member") is False
        assert await holder(None) is False
        assert await known() is True

        # A different workspace does not match.
        other_holder = membership_role_holder(store, other_key, user_key)
        other_known = membership_known_in(store, other_key, user_key)
        assert await other_holder("manager") is False
        assert await other_known() is False

        # Active membership: the manager grant resolves through the policy.
        assert (
            await check_capability(
                Capability.MANAGE_PLACES,
                role_value="manager",
                role_holder=holder,
                is_known=known,
            )
            is True
        )
        # Inactive membership loses both the role grant and known_in.
        await store.remove_membership(workspace_key, user_key, role="manager")
        assert await holder("manager") is False
        assert await known() is False
    finally:
        store.close()
