"""Write capabilities and the roles that grant them (port-neutral policy).

The workspace holds one role setting per capability (``manage_places_role``,
``manage_projects_role``, ``manage_users_role``). Which role values a user
holds, and how the authority is consulted, is port policy:

- Discord: the value is a role id resolved against the live guild member
  (``guild.get_role(id)`` in ``member.roles``).
- Non-Discord (e.g. ``dronefly-cli``): the value is a role token checked
  against the user's active ``scope_memberships`` on the workspace scope
  (:func:`membership_role_holder`).

Core imports no transport. Ports inject the external authorities as
callbacks, as they do for ``LayeredWorkspace.is_member()``.

Grants are independent:

- port owner/mod (bot owner, guild owner, configured admin role) is checked
  by the port before calling :func:`check_capability`;
- full workspace membership (``member_grants``) grants shared-resource writes
  (place/project aliases), never user management;
- holding the configured role grants the capability;
- places and projects *additionally* allow users known in the workspace
  (``known_in``) when **no** role is configured. Leaving the role setting
  unset is how a server configures "trust our registered users"; user
  management has no such default - it requires the role or the port's
  owner/mod permission.

Role settings that do not grant capabilities: ``active_role`` /
``inactive_role`` (user-list filtering), ``beta_role`` (early access), event
``role`` / ``teams`` (participation) and the ``member`` membership role.
Discord's own admin/mod-gated commands (``manage_roles``,
``manage_messages``) remain port-level policy.
"""

from __future__ import annotations

from enum import Enum
import inspect
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Optional, Union

from attrs import define

if TYPE_CHECKING:
    from .models.workspace import LayeredWorkspace, ScopeKey


class Capability(str, Enum):
    """A writable workspace capability gated by a configured role."""

    MANAGE_PLACES = "manage_places"
    MANAGE_PROJECTS = "manage_projects"
    MANAGE_USERS = "manage_users"


@define(frozen=True)
class CapabilityPolicy:
    """How one write capability is granted."""

    role_setting: str
    member_grants: bool = False
    known_in_when_role_unset: bool = False


CAPABILITY_POLICIES: dict[Capability, CapabilityPolicy] = {
    Capability.MANAGE_PLACES: CapabilityPolicy(
        role_setting="manage_places_role",
        member_grants=True,
        known_in_when_role_unset=True,
    ),
    Capability.MANAGE_PROJECTS: CapabilityPolicy(
        role_setting="manage_projects_role",
        member_grants=True,
        known_in_when_role_unset=True,
    ),
    Capability.MANAGE_USERS: CapabilityPolicy(role_setting="manage_users_role"),
}

ROLE_SETTINGS: dict[Capability, str] = {
    capability: policy.role_setting
    for capability, policy in CAPABILITY_POLICIES.items()
}

MemberCheck = Callable[[], Union[Awaitable[bool], bool]]
RoleHolder = Callable[[Any], Union[Awaitable[bool], bool]]


async def _resolve(value: Union[Awaitable[Any], Any]) -> Any:
    """Await ``value`` when it is awaitable, else return it (as core does)."""
    if inspect.isawaitable(value):
        return await value
    return value


async def check_capability(
    capability: Capability,
    *,
    role_value: Any = None,
    is_member: Optional[MemberCheck] = None,
    is_known: Optional[MemberCheck] = None,
    role_holder: Optional[RoleHolder] = None,
) -> bool:
    """Return whether the acting user holds ``capability`` in this workspace.

    Precedence:

    1. full membership (``member_grants`` only);
    2. a configured role (``role_value`` truthy): holding it grants the
       capability and anything else denies. A configured value that cannot
       be resolved (e.g. a deleted Discord role) does **not** fall through
       to the known-in default;
    3. no role configured: capabilities whose policy allows it grant users
       known in the workspace (``known_in``); others deny.

    Callers check port-level owner/mod permissions first. Missing callbacks
    fail closed.
    """
    policy = CAPABILITY_POLICIES[capability]
    if policy.member_grants and is_member is not None:
        if await _resolve(is_member()):
            return True
    if role_value:
        if role_holder is None:
            return False
        return bool(await _resolve(role_holder(role_value)))
    if policy.known_in_when_role_unset and is_known is not None:
        return bool(await _resolve(is_known()))
    return False


def membership_role_holder(
    store: "LayeredWorkspace",
    scope_key: "ScopeKey",
    user_scope_key: "ScopeKey",
) -> RoleHolder:
    """Return a ``role_holder`` resolving a role token from the workspace DB.

    For ports without a live role authority (CLI, Bombus): the role value
    stored in the capability's setting is a membership role token (see
    ``MembershipRole``) matched against the user's active membership rows on
    ``scope_key``.
    """

    async def holder(role_value: Any) -> bool:
        if not role_value:
            return False
        role = getattr(role_value, "value", role_value)
        memberships = await store.list_memberships_for_member(
            user_scope_key, scope_namespace=scope_key[0]
        )
        return any(
            membership.active
            and membership.scope_key == scope_key
            and membership.role == str(role)
            for membership in memberships
        )

    return holder


def membership_known_in(
    store: "LayeredWorkspace",
    scope_key: "ScopeKey",
    user_scope_key: "ScopeKey",
) -> MemberCheck:
    """Return an ``is_known`` check from the user's workspace membership.

    The same predicate as ``LayeredWorkspace.is_member()``'s ``known_in``
    criterion: an active membership row on ``scope_key``. ``known_all`` never
    counts.
    """

    async def known() -> bool:
        memberships = await store.list_memberships_for_member(
            user_scope_key, scope_namespace=scope_key[0]
        )
        return any(
            membership.active and membership.scope_key == scope_key
            for membership in memberships
        )

    return known
