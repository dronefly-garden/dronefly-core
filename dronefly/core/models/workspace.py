from __future__ import annotations

from pathlib import Path
import inspect
import tomllib
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Iterable, Optional, Union

from attrs import define, field

from ..constants import CONFIG_PATH

if TYPE_CHECKING:
    from ..controllers.scope_resolver import (
        ReadOnlyTomlOverlay,
        ResolvedValue,
        ScopeResolver,
    )
    from ..controllers.workspace_controller import WorkspaceController

ScopeKey = tuple[str, str]
ScopePath = tuple[str, ...]
MetadataDict = dict[str, Any]
DiscordGuildMember = Callable[[int], Any]
ProjectObservedByIds = Callable[[int], Awaitable[Iterable[int]] | Iterable[int]]


def parse_scope_key(raw: str) -> ScopeKey:
    """Parse a 'namespace:key' or 'namespace.key' identifier into a ScopeKey."""
    for sep in (":", "."):
        if sep in raw:
            ns, key = raw.split(sep, 1)
            return (ns, key)
    raise ValueError(f"Invalid scope key format: {raw!r}")


def scope_path_to_key(path: ScopePath) -> ScopeKey:
    """Build a ScopeKey from a TOML dotted path.

    Workspace TOML paths (see ``docs/workspace-toml-schema.md``) are:
    ``(workspace, global)``, ``(cli,)``, ``(user, <id>)``,
    ``(workspace, <id>)`` and ``(workspace, <id>, event, <local event id>)``.
    Nested event scopes use the DB key ``<workspace id>:<local event id>``,
    e.g. ``(event, "1:1")``.

    Port-specific namespaces are opaque to core and follow the same
    composite-key convention: ``(channel, <channel id>)`` and
    ``(member, <guild id>, <discord user id>)``, the latter stored as the DB
    key ``"<guild id>:<discord user id>"``.
    """
    if not path:
        raise ValueError("Empty scope path")
    if path[0] == "user" and len(path) == 2:
        return ("user", str(path[1]))
    if path[0] == "workspace" and len(path) == 2:
        return ("workspace", str(path[1]))
    if path[0] == "workspace" and len(path) == 4 and path[2] == "event":
        return ("event", f"{path[1]}:{path[3]}")
    if path[0] == "channel" and len(path) == 2:
        return ("channel", str(path[1]))
    if path[0] == "member" and len(path) == 3:
        return ("member", f"{path[1]}:{path[2]}")
    if path[0] == "cli" and len(path) == 1:
        return ("cli", "default")
    raise ValueError(f"Unrecognized scope path: {path!r}")


def scope_key_to_path(scope_key: ScopeKey) -> ScopePath:
    """Build a TOML dotted path from a ScopeKey (inverse of scope_path_to_key)."""
    namespace, key = scope_key
    if namespace == "workspace":
        return ("workspace", str(key))
    if namespace == "user":
        return ("user", str(key))
    if namespace == "channel":
        return ("channel", str(key))
    if namespace == "member" and ":" in key:
        guild_id, discord_user_id = key.split(":", 1)
        return ("member", guild_id, discord_user_id)
    if namespace == "cli" and key == "default":
        return ("cli",)
    if namespace == "event" and ":" in key:
        server_id, event_id = key.split(":", 1)
        return ("workspace", server_id, "event", event_id)
    raise ValueError(f"Unrecognized scope key: {scope_key!r}")


@define(frozen=True)
class ScopeRecord:
    namespace: str
    key: str
    id: Optional[int] = None
    label: Optional[str] = None
    path: Optional[ScopePath] = None
    parent_scope_key: Optional[ScopeKey] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)

    @property
    def scope_key(self) -> ScopeKey:
        return (self.namespace, self.key)


@define(frozen=True)
class ScopeLinkRecord:
    source_scope_id: Optional[int] = None
    target_scope_id: Optional[int] = None
    id: Optional[int] = None
    source_scope_key: Optional[ScopeKey] = None
    target_scope_key: Optional[ScopeKey] = None
    source_path: Optional[ScopePath] = None
    target_path: Optional[ScopePath] = None
    relation: str = "inherits"
    priority: int = 0
    metadata: MetadataDict = field(factory=dict)


@define(frozen=True)
class ScopedSettingRecord:
    name: str
    value: Any
    id: Optional[int] = None
    scope_id: Optional[int] = None
    scope_key: Optional[ScopeKey] = None
    scope_path: Optional[ScopePath] = None
    updated_at: Optional[str] = None


@define(frozen=True)
class ScopedAliasRecord:
    kind: str
    alias: str
    id: Optional[int] = None
    scope_id: Optional[int] = None
    scope_key: Optional[ScopeKey] = None
    scope_path: Optional[ScopePath] = None
    target_id: Optional[int] = None
    target_slug: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)


@define(frozen=True)
class UserProfileRecord:
    id: Optional[int] = None
    user_key: Optional[str] = None
    user_scope_id: Optional[int] = None
    user_scope_key: Optional[ScopeKey] = None
    inat_user_id: Optional[int] = None
    inat_place_id: Optional[int] = None
    lang: Optional[str] = None
    known_all: bool = False
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)


@define(frozen=True)
class ScopeMembershipRecord:
    id: Optional[int] = None
    scope_id: Optional[int] = None
    member_scope_id: Optional[int] = None
    scope_key: Optional[ScopeKey] = None
    member_scope_key: Optional[ScopeKey] = None
    role: str = "member"
    token: Optional[str] = None
    active: bool = True
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    metadata: MetadataDict = field(factory=dict)


class BaseWorkspace:
    """Interface for configurable lookup of iNat-related settings within a workspace."""

    async def user(self, name_or_id: Union[str, int]) -> Optional[dict]:
        """Return Dronefly user record for name_or_id if configured."""
        raise NotImplementedError

    async def inat_user_id(
        self, name_or_id: Union[str, int]
    ) -> Optional[Union[int, str]]:
        """Return iNat user id for name_or_id if configured."""
        raise NotImplementedError

    async def inat_place_id(
        self, abbrev: Union[str, int], user: Optional[Union[str, int]] = None
    ) -> Optional[int]:
        """Return iNat place id if abbrev is defined (including 'home' resolution)."""
        raise NotImplementedError

    async def inat_project_id(self, abbrev: str) -> Optional[int]:
        """Return iNat project id if abbrev is defined."""
        raise NotImplementedError

    async def get_event_projects(self) -> dict[str, dict]:
        """Return configured event projects mapping."""
        raise NotImplementedError

    async def is_member(self, user: Union[str, int]) -> bool:
        """Return True if the given user belongs to this workspace."""
        raise NotImplementedError

    async def resolve_local_user(self, user_ref: Union[str, int]) -> Optional[ScopeKey]:
        raise NotImplementedError


@define(slots=False)
class Workspace(BaseWorkspace):
    """Domain model representing a logical workspace (e.g., guild or CLI environment)."""

    event_projects: dict[str, dict] = field(factory=dict)
    places: dict[str, int] = field(factory=dict)
    projects: dict[str, int] = field(factory=dict)
    users: dict[str, dict] = field(factory=dict)
    default_inat_place_id: Optional[int] = None
    default_user: Optional[Union[str, int]] = None
    parent: Optional["Workspace"] = None

    async def user(self, user_ref: Union[str, int]) -> Optional[dict]:
        key = str(user_ref).lstrip("#")
        found = self.users.get(key)
        if found is None and self.parent:
            found = await self.parent.user(key)
        return found

    async def inat_user_id(
        self, user_ref: Union[str, int]
    ) -> Optional[Union[int, str]]:
        record = await self.user(user_ref)
        return record.get("inat_user_id") if record else None

    async def inat_place_id(
        self, abbrev: Union[str, int], user: Optional[Union[str, int]] = None
    ) -> Optional[int]:
        if isinstance(abbrev, int) or (isinstance(abbrev, str) and abbrev.isnumeric()):
            return int(abbrev)

        key = abbrev.lower()
        if key == "home":
            target_user = user if user is not None else self.default_user
            if target_user is not None:
                record = await self.user(target_user)
                if record and record.get("inat_place_id"):
                    return record["inat_place_id"]
            if self.default_inat_place_id is not None:
                return self.default_inat_place_id
            return await self.parent.inat_place_id("home") if self.parent else None

        found = self.places.get(key)
        if found is None and self.parent:
            found = await self.parent.inat_place_id(key)
        return found

    async def inat_project_id(self, abbrev: str) -> Optional[int]:
        key = abbrev.lower()
        found = self.projects.get(key)
        if found is None and self.parent:
            found = await self.parent.inat_project_id(key)
        return found

    async def user_id(
        self, user_ref: Union[str, int], anywhere: bool = True
    ) -> Optional[Union[int, str]]:
        """Discord-facing alias for `inat_user_id`.

        Accepts a local user key or a Discord-style object with an `id`
        attribute. `anywhere` is accepted for interface compatibility;
        scoping is workspace-specific.
        """
        return await self.inat_user_id(getattr(user_ref, "id", user_ref))

    async def place_id(self, abbrev: str, discord_user=None) -> Optional[int]:
        """Discord-facing alias for `inat_place_id` with Discord-style user refs."""
        user = (
            getattr(discord_user, "id", discord_user)
            if discord_user is not None
            else None
        )
        return await self.inat_place_id(abbrev, user)

    async def get_event_projects(self) -> dict[str, dict]:
        if self.event_projects:
            return self.event_projects
        if self.parent:
            return await self.parent.get_event_projects()
        return {}

    async def is_member(self, user_ref: Union[str, int]) -> bool:
        record = await self.user(user_ref)
        return bool(record.get("is_member", False)) if record is not None else False


@define(slots=False)
class CoreConfigWorkspace(Workspace):
    """Workspace loaded from Dronefly's TOML config."""

    @classmethod
    def from_toml(cls, data: Optional[str] = None) -> "CoreConfigWorkspace":
        raw = {}
        try:
            if data:
                raw = tomllib.loads(data)
            else:
                with open(CONFIG_PATH, "rb") as config_file:
                    raw = tomllib.load(config_file)
        except FileNotFoundError:
            pass
        return cls(**raw)


def load_workspace(data: Optional[str] = None) -> CoreConfigWorkspace:
    return CoreConfigWorkspace.from_toml(data)


class LayeredWorkspace:
    """Writable SQLite workspace paired with a read-only TOML seed/override layer."""

    def __init__(
        self,
        controller: WorkspaceController,
        *,
        toml_overlay: Optional[ReadOnlyTomlOverlay] = None,
        resolver: Optional[ScopeResolver] = None,
    ) -> None:
        from ..controllers.scope_resolver import ReadOnlyTomlOverlay, ScopeResolver

        self._controller = controller
        self._toml_overlay = toml_overlay or ReadOnlyTomlOverlay()
        self._resolver = resolver or ScopeResolver(
            link_provider=self._controller.get_linked_scope_keys,
            toml_overlay=self._toml_overlay,
        )

    @classmethod
    def from_paths(
        cls,
        db_path: str | Path,
        *,
        config_path: Optional[str | Path] = None,
        timeout: float = 30.0,
    ) -> "LayeredWorkspace":
        """Open a workspace from a SQLite database path and optional read-only TOML file."""
        from ..controllers.scope_resolver import ReadOnlyTomlOverlay
        from ..controllers.workspace_controller import WorkspaceController

        controller = WorkspaceController.from_path(str(db_path), timeout=timeout)
        overlay = (
            ReadOnlyTomlOverlay.from_file(config_path)
            if config_path is not None
            else ReadOnlyTomlOverlay()
        )
        return cls(controller, toml_overlay=overlay)

    @property
    def controller(self) -> WorkspaceController:
        return self._controller

    @property
    def resolver(self) -> ScopeResolver:
        return self._resolver

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._controller.close()

    # --- Scope & Link Operations ---

    async def list_scopes(
        self, *, namespace: Optional[str] = None
    ) -> list[ScopeRecord]:
        return await self._controller.list_scopes(namespace=namespace)

    async def get_or_create_scope(
        self,
        scope_key: ScopeKey,
        *,
        label: Optional[str] = None,
    ) -> ScopeRecord:
        return await self._controller.get_or_create_scope(scope_key, label=label)

    async def link_scopes(
        self,
        source_key: ScopeKey,
        target_key: ScopeKey,
        *,
        relation: str = "inherits",
        priority: int = 0,
    ) -> ScopeLinkRecord:
        return await self._controller.link_scopes(
            source_key,
            target_key,
            relation=relation,
            priority=priority,
        )

    async def unlink_scopes(
        self,
        source_key: ScopeKey,
        target_key: ScopeKey,
        *,
        relation: Optional[str] = None,
    ) -> int:
        return await self._controller.unlink_scopes(
            source_key,
            target_key,
            relation=relation,
        )

    async def list_links(self, source_key: ScopeKey) -> list[ScopeLinkRecord]:
        return await self._controller.list_links(source_key)

    # --- Settings (Resolve + Write/Delete) ---

    async def resolve_setting(
        self,
        name: str,
        seed_scopes: Iterable[ScopeKey],
        *,
        follow_links: bool = True,
        max_depth: Optional[int] = None,
        default: Any = None,
    ) -> ResolvedValue:
        return await self._resolver.resolve_setting(
            name,
            seed_scopes,
            self._controller.get_setting,
            follow_links=follow_links,
            max_depth=max_depth,
            default=default,
        )

    async def set_setting(
        self,
        scope_key: ScopeKey,
        name: str,
        value: Any,
    ) -> ScopedSettingRecord:
        return await self._controller.set_setting(scope_key, name, value)

    async def delete_setting(self, scope_key: ScopeKey, name: str) -> bool:
        return await self._controller.delete_setting(scope_key, name)

    async def list_settings(self, scope_key: ScopeKey) -> list[ScopedSettingRecord]:
        return await self._controller.list_settings(scope_key)

    # --- Menu Sessions (posted menu state across restarts) ---

    async def get_menu_session(self, message_key: str) -> Optional[dict[str, Any]]:
        return await self._controller.get_menu_session(message_key)

    async def set_menu_session(
        self,
        message_key: str,
        menu_kind: str,
        state: dict[str, Any],
        expires_at: str,
    ) -> None:
        await self._controller.set_menu_session(
            message_key, menu_kind, state, expires_at
        )

    async def list_menu_sessions(self) -> dict[str, dict[str, Any]]:
        return await self._controller.list_menu_sessions()

    async def delete_menu_session(self, message_key: str) -> bool:
        return await self._controller.delete_menu_session(message_key)

    async def prune_menu_sessions(self, before: str) -> int:
        return await self._controller.prune_menu_sessions(before)

    # --- Aliases (Resolve + Write/Delete) ---

    async def resolve_alias(
        self,
        kind: str,
        alias: str,
        seed_scopes: Iterable[ScopeKey],
        *,
        follow_links: bool = True,
        max_depth: Optional[int] = None,
    ) -> Optional[tuple[ScopedAliasRecord, str, ScopeKey]]:
        return await self._resolver.resolve_alias(
            kind,
            alias,
            seed_scopes,
            self._controller.get_alias,
            follow_links=follow_links,
            max_depth=max_depth,
        )

    async def set_alias(
        self,
        scope_key: ScopeKey,
        kind: str,
        alias: str,
        *,
        target_id: Optional[int] = None,
        target_slug: Optional[str] = None,
        metadata: Optional[dict[str, Any]] = None,
    ) -> ScopedAliasRecord:
        return await self._controller.set_alias(
            scope_key,
            kind,
            alias,
            target_id=target_id,
            target_slug=target_slug,
            metadata=metadata,
        )

    async def delete_alias(self, scope_key: ScopeKey, kind: str, alias: str) -> bool:
        return await self._controller.delete_alias(scope_key, kind, alias)

    async def list_aliases(
        self,
        scope_key: ScopeKey,
        *,
        kind: Optional[str] = None,
    ) -> list[ScopedAliasRecord]:
        return await self._controller.list_aliases(scope_key, kind=kind)

    # --- User Profiles ---

    async def get_user_profile(
        self, user_scope_key: ScopeKey
    ) -> Optional[UserProfileRecord]:
        return await self._controller.get_user_profile(user_scope_key)

    async def find_users_by_inat_id(self, inat_user_id: int) -> list[UserProfileRecord]:
        return await self._controller.find_users_by_inat_id(inat_user_id)

    async def upsert_user_profile(
        self,
        user_scope_key: ScopeKey,
        *,
        inat_user_id: Optional[int] = None,
        inat_place_id: Optional[int] = None,
        lang: Optional[str] = None,
        known_all: Optional[bool] = None,
    ) -> UserProfileRecord:
        return await self._controller.upsert_user_profile(
            user_scope_key,
            inat_user_id=inat_user_id,
            inat_place_id=inat_place_id,
            lang=lang,
            known_all=known_all,
        )

    async def list_user_profiles(self) -> list[UserProfileRecord]:
        return await self._controller.list_user_profiles()

    async def update_user_profile(
        self, user_scope_key: ScopeKey, **changes: Any
    ) -> UserProfileRecord:
        return await self._controller.update_user_profile(user_scope_key, **changes)

    async def delete_user_profile(self, user_scope_key: ScopeKey) -> bool:
        return await self._controller.delete_user_profile(user_scope_key)

    # --- Memberships ---

    async def get_membership(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: str = "member",
    ) -> Optional[ScopeMembershipRecord]:
        return await self._controller.get_membership(
            scope_key,
            member_scope_key,
            role=role,
        )

    async def upsert_membership(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: str = "member",
        token: Optional[str] = None,
        active: bool = True,
    ) -> ScopeMembershipRecord:
        return await self._controller.upsert_membership(
            scope_key,
            member_scope_key,
            role=role,
            token=token,
            active=active,
        )

    async def remove_membership(
        self,
        scope_key: ScopeKey,
        member_scope_key: ScopeKey,
        *,
        role: Optional[str] = None,
    ) -> int:
        return await self._controller.remove_membership(
            scope_key,
            member_scope_key,
            role=role,
        )

    async def list_memberships(
        self,
        scope_key: ScopeKey,
        *,
        role: Optional[str] = None,
        active_only: bool = False,
    ) -> list[ScopeMembershipRecord]:
        return await self._controller.list_memberships(
            scope_key,
            role=role,
            active_only=active_only,
        )

    # --- User lookups (DB-backed, mirrors Workspace contract) ---

    async def resolve_local_user(
        self,
        user_ref: Union[str, int],
    ) -> Optional[ScopeKey]:
        """Map a user reference to its user scope key.

        Accepts a Discord ``Member``/``User`` object (via its ``id``), a local
        ``#<id>``/``<id>`` key, or an iNat user id (via
        ``find_users_by_inat_id``). The Red importer writes user scopes keyed
        by Discord id (``("user", str(discord_id))``), so a bare int that
        matches an existing scope is preferred over treating it as an iNat id.
        """
        raw = getattr(user_ref, "id", user_ref)
        stripped = str(raw).lstrip("#")
        if str(raw).startswith("#"):
            return ("user", stripped) if stripped else None
        profile = await self._controller.get_user_profile(("user", stripped))
        if profile is not None:
            return ("user", stripped)
        try:
            inat_id = int(stripped)
        except (TypeError, ValueError):
            inat_id = None
        if inat_id is not None:
            matches = await self._controller.find_users_by_inat_id(inat_id)
            if matches:
                first = matches[0]
                if first.user_scope_key is not None:
                    return first.user_scope_key
        return ("user", stripped) if stripped else None

    async def user(self, name_or_id: Union[str, int]) -> Optional[dict]:
        """Return the user record for `name_or_id` from the DB, if configured."""
        scope_key = await self.resolve_local_user(name_or_id)
        if scope_key is None:
            return None
        profile = await self._controller.get_user_profile(scope_key)
        if profile is None:
            raw = getattr(name_or_id, "id", name_or_id)
            try:
                matches = await self._controller.find_users_by_inat_id(int(str(raw)))
            except (TypeError, ValueError):
                matches = []
            if matches:
                profile = matches[0]
            else:
                return None
        record: dict[str, Any] = {}
        if profile.inat_user_id is not None:
            record["inat_user_id"] = profile.inat_user_id
        if profile.inat_place_id is not None:
            record["inat_place_id"] = profile.inat_place_id
        if profile.lang is not None:
            record["lang"] = profile.lang
        record["known_all"] = bool(profile.known_all)
        return record

    async def inat_user_id(
        self, name_or_id: Union[str, int]
    ) -> Optional[Union[int, str]]:
        record = await self.user(name_or_id)
        return record.get("inat_user_id") if record else None

    async def _hub_workspace_key(self, scope_key: ScopeKey) -> Optional[ScopeKey]:
        """Return the hub workspace scope key for `scope_key`, if any."""
        found, value = await self._controller.get_setting(scope_key, "server")
        if not found or not isinstance(value, (list, tuple)) or len(value) != 2:
            return None
        namespace, key = value
        if namespace != "workspace":
            return None
        return ("workspace", str(key))

    async def _resolve_alias_target(
        self, kind: str, abbrev: Union[str, int], scope_key: ScopeKey
    ) -> Optional[int]:
        """Resolve `abbrev` to a target id on `scope_key`, then on its hub."""
        key = str(abbrev).lower()
        found = await self.resolve_alias(kind, key, [scope_key])
        if found is not None:
            record, _source, _scope = found
            if record.target_id is not None:
                return record.target_id
        hub = await self._hub_workspace_key(scope_key)
        if hub is not None and hub != scope_key:
            found = await self.resolve_alias(kind, key, [hub])
            if found is not None:
                record, _source, _scope = found
                if record.target_id is not None:
                    return record.target_id
        return None

    async def inat_place_id(
        self,
        abbrev: Union[str, int],
        user: Optional[Union[str, int]] = None,
        *,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> Optional[int]:
        """Return the iNat place id for `abbrev`, including "home" resolution.

        Order: numeric id -> user profile home -> workspace `home` setting ->
        `inat_place_id` setting -> `kind="place"` alias (workspace then hub)
        -> global `inat_place_id`.
        """
        if isinstance(abbrev, int) or (isinstance(abbrev, str) and abbrev.isnumeric()):
            return int(abbrev)
        key = str(abbrev).lower()
        if key == "home":
            if user is not None:
                record = await self.user(user)
                if record and record.get("inat_place_id"):
                    return record["inat_place_id"]
            resolved = await self.resolve_setting("home", [scope_key])
            if resolved.value is not None:
                try:
                    return int(resolved.value)
                except (TypeError, ValueError):
                    pass
            resolved = await self.resolve_setting("inat_place_id", [scope_key])
            if resolved.value is not None:
                try:
                    return int(resolved.value)
                except (TypeError, ValueError):
                    pass
            resolved = await self.resolve_setting(
                "inat_place_id", [("workspace", "global")]
            )
            if resolved.value is not None:
                try:
                    return int(resolved.value)
                except (TypeError, ValueError):
                    return None
            return None
        return await self._resolve_alias_target("place", key, scope_key)

    async def inat_project_id(
        self,
        abbrev: Union[str, int],
        *,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> Optional[int]:
        """Return the iNat project id for `abbrev` (workspace then hub)."""
        if isinstance(abbrev, int) or (isinstance(abbrev, str) and abbrev.isnumeric()):
            return int(abbrev)
        key = str(abbrev).lower()
        return await self._resolve_alias_target("project", key, scope_key)

    async def place_id(
        self,
        abbrev: Union[str, int],
        discord_user=None,
        *,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> Optional[int]:
        """Discord-facing alias for `inat_place_id`."""
        user = (
            getattr(discord_user, "id", discord_user)
            if discord_user is not None
            else None
        )
        return await self.inat_place_id(abbrev, user, scope_key=scope_key)

    async def project_id(
        self,
        abbrev: Union[str, int],
        discord_user=None,
        *,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> Optional[int]:
        """Discord-facing alias for `inat_project_id`."""
        return await self.inat_project_id(abbrev, scope_key=scope_key)

    async def user_id(
        self, user_ref: Union[str, int], anywhere: bool = True
    ) -> Optional[Union[int, str]]:
        """Discord-facing alias for `inat_user_id`."""
        return await self.inat_user_id(getattr(user_ref, "id", user_ref))

    async def get_event_projects(
        self,
        *,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> dict[str, dict]:
        """Project schema v5 event scopes into the legacy event dict shape.

        Core cannot import ``dronefly.discord``; this mirrors
        ``event_projects_from_workspace_bundle`` inline so the bot and any
        other frontend share one implementation.
        """
        event_keys: list[ScopeKey] = []
        for link in await self._controller.list_links(scope_key):
            if link.relation != "owns_event" or not link.target_scope_key:
                continue
            if link.target_scope_key not in event_keys:
                event_keys.append(link.target_scope_key)
        result: dict[str, dict] = {}
        for event_key in event_keys:
            settings = {
                record.name: record.value
                for record in await self._controller.list_settings(event_key)
            }
            project_id = settings.get("inat_project_id")
            aliases = await self._controller.list_aliases(event_key, kind="event")
            if project_id is None and aliases and aliases[0].target_id is not None:
                project_id = aliases[0].target_id
            teams = settings.get("teams")
            if isinstance(teams, (list, tuple)):
                teams_str = ",".join(str(t) for t in teams)
            elif teams is None:
                teams_str = ""
            else:
                teams_str = str(teams)
            cfg: dict[str, Any] = {
                "project_id": int(project_id) if project_id is not None else 0,
                "main": bool(settings.get("main", False)),
                "teams": teams_str,
                "role": settings.get("role"),
                "emoji": settings.get("emoji"),
                "message": settings.get("message"),
            }
            for alias in aliases:
                result.setdefault(alias.alias, cfg)
        return result

    async def apply_bundle(self, bundle: Any) -> None:
        """Persist a WorkspaceBundle into SQLite."""
        await self._controller.apply_bundle(bundle)

    async def list_memberships_for_member(
        self, member_scope_key: ScopeKey, *, scope_namespace: Optional[str] = None
    ) -> list[ScopeMembershipRecord]:
        return await self._controller.list_memberships_for_member(
            member_scope_key, scope_namespace=scope_namespace
        )

    # --- Member Event (schema v5) ---

    async def member_event(
        self,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> Optional[ScopeKey]:
        """Return the workspace's configured member_event scope key.

        This is the `member_event` setting on the workspace scope (a
        `["<namespace>", "<key>"]` JSON list in the DB, e.g.
        `["event", "1:1"]`). It replaces the hardwired "ever" event that
        used to drive the member badge in `UserFormatter`. Only the
        relationship to the iNat project is stored; membership itself is
        computed from Discord and iNat at call time (see `is_member`).
        """
        resolved = await self.resolve_setting("member_event", [scope_key])
        value = resolved.value
        if not isinstance(value, (list, tuple)) or len(value) != 2:
            return None
        namespace, key = value
        if not isinstance(namespace, str):
            return None
        return (namespace, str(key))

    async def member_event_abbrev(
        self,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> Optional[str]:
        """Return the alias (e.g. "ever") of the workspace's member_event."""
        member_key = await self.member_event(scope_key)
        if member_key is None:
            return None
        if member_key[0] == "event":
            records = await self._controller.list_aliases(member_key, kind="event")
            if records:
                return records[0].alias
        return None

    async def member_event_settings(
        self,
        scope_key: ScopeKey = ("workspace", "global"),
    ) -> dict[str, Any]:
        """Return the member_event scope's settings (project id, emoji, ...)."""
        member_key = await self.member_event(scope_key)
        if member_key is None:
            return {}
        records = await self._controller.list_settings(member_key)
        return {record.name: record.value for record in records}

    async def is_member(
        self,
        user_ref: Union[str, int],
        *,
        scope_key: ScopeKey = ("workspace", "global"),
        resolve_local_user=None,
        discord_guild_member: Optional[DiscordGuildMember] = None,
        project_observed_by_ids: Optional[ProjectObservedByIds] = None,
    ) -> bool:
        """Return True if ``user_ref`` is a full workspace member.

        Membership is computed from the scope relationships and the two
        authorities, never stored:

        1. Discord resolves the user as a guild member.
        2. The workspace scope holds a ``known_in`` membership for the
           user's profile. ``known_all`` alone never confers this badge or
           permission.
        3. The workspace's ``member_event`` links to the iNat project whose
           observed-by set contains the user's iNat id.

        Callers inject the Discord and iNat callbacks so core remains
        transport-independent.
        """
        user_scope_key = await self.resolve_local_user(user_ref)
        if user_scope_key is None:
            return False
        # 1. Discord (authority for guild membership).
        discord_id = getattr(user_ref, "id", user_ref)
        if discord_guild_member is not None:
            member = discord_guild_member(int(discord_id))
            if member is None:
                return False
        else:
            discord_objects = (
                discord_id
                if hasattr(discord_id, "id") or isinstance(user_ref, (list, tuple))
                else None
            )
            if discord_objects is None:
                # Without a Discord callback we cannot assert guild
                # membership, so the computed criterion fails closed.
                return False

        # 2. known_in: active membership in this workspace scope.
        profile = await self._controller.get_user_profile(user_scope_key)
        if profile is None or profile.inat_user_id is None:
            return False
        memberships = await self._controller.list_memberships_for_member(
            user_scope_key, scope_namespace="workspace"
        )
        known_here = any(m.active and m.scope_key == scope_key for m in memberships)
        if not known_here:
            return False

        # 3. iNat project membership (authority: iNat).
        member_key = await self.member_event(scope_key)
        if member_key is None:
            return False
        settings = await self.member_event_settings(scope_key)
        project_id = settings.get("inat_project_id")
        if project_id is None and member_key[0] == "event":
            aliases = await self._controller.list_aliases(member_key, kind="event")
            if aliases and aliases[0].target_id is not None:
                project_id = aliases[0].target_id
        if project_id is None:
            return False
        try:
            project_id = int(project_id)
        except (TypeError, ValueError):
            return False
        if project_id <= 0:
            return False
        if project_observed_by_ids is None:
            return False
        observed = project_observed_by_ids(project_id)
        if inspect.isawaitable(observed):
            observed = await observed
        try:
            observed_ids = {int(value) for value in observed}
        except (TypeError, ValueError):
            observed_ids = set()
        return int(profile.inat_user_id) in observed_ids
