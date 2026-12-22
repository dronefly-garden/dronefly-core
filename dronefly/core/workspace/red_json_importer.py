from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dronefly.core.workspace.toml_builder import (
    ScopeKey,
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
    WorkspaceBundle,
)


def _to_int_or_none(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


def resolve_red_inat_settings_path(
    instance_name: str,
    *,
    red_config_path: Path | None = None,
) -> Path:
    """Resolve INatCog settings.json from Red-DiscordBot's config.json without importing Red."""
    cfg_file = (
        red_config_path
        if red_config_path is not None
        else Path.home() / ".config" / "Red-DiscordBot" / "config.json"
    )
    if not cfg_file.is_file():
        raise FileNotFoundError(f"Red config not found: {cfg_file}")

    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or instance_name not in data:
        raise KeyError(f"Red instance {instance_name!r} not found in {cfg_file}")

    inst = data[instance_name]
    if not isinstance(inst, dict) or "DATA_PATH" not in inst:
        raise ValueError(
            f"Missing DATA_PATH for Red instance {instance_name!r} in {cfg_file}"
        )

    storage_type = inst.get("STORAGE_TYPE", "JSON")
    if storage_type != "JSON":
        raise ValueError(
            f"Red instance {instance_name!r} uses STORAGE_TYPE={storage_type!r}; "
            "only 'JSON' is supported."
        )

    data_path = Path(inst["DATA_PATH"])
    cogs_append = str(inst.get("COG_PATH_APPEND", "cogs"))
    return data_path / cogs_append / "INatCog" / "settings.json"


def _extract_cog_root(raw: dict[str, Any]) -> dict[str, Any]:
    """Return the cog config root (e.g. '1607') from INatCog settings.json."""
    if "GUILD" in raw or "USER" in raw:
        return raw
    for value in raw.values():
        if isinstance(value, dict) and ("GUILD" in value or "USER" in value):
            return value
    raise ValueError("Could not locate GUILD/USER section in INatCog settings.json.")


def build_from_red_settings_json(settings_path: Path) -> WorkspaceBundle:
    """Parse GUILD and USER entries from Red INatCog settings.json into a WorkspaceBundle."""
    if not settings_path.is_file():
        raise FileNotFoundError(f"INatCog settings.json not found: {settings_path}")

    raw = json.loads(settings_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(
            "Invalid INatCog settings.json: expected top-level JSON object."
        )

    root = _extract_cog_root(raw)
    guilds = root.get("GUILD") or {}
    users = root.get("USER") or {}

    if not isinstance(guilds, dict) or not isinstance(users, dict):
        raise ValueError("Invalid GUILD or USER section in INatCog settings.json.")

    source_file = str(settings_path)
    seen_scopes: set[ScopeKey] = set()
    scopes: list[ScopeRecord] = []
    links: list[ScopeLinkRecord] = []
    settings: list[ScopedSettingRecord] = []
    aliases: list[ScopedAliasRecord] = []
    profiles: list[UserProfileRecord] = []
    memberships: list[ScopeMembershipRecord] = []

    def ensure_scope(scope: ScopeKey) -> None:
        if scope not in seen_scopes:
            seen_scopes.add(scope)
            scopes.append(ScopeRecord(namespace=scope[0], key=scope[1]))

    for guild_id, guild_cfg in guilds.items():
        if not isinstance(guild_cfg, dict):
            continue
        ws_scope: ScopeKey = ("workspace", str(guild_id))
        ensure_scope(ws_scope)

        home_place_id = _to_int_or_none(guild_cfg.get("home"))
        if home_place_id is not None:
            settings.append(
                ScopedSettingRecord(
                    name="inat_place_id",
                    value=home_place_id,
                    scope_key=ws_scope,
                )
            )

        places = guild_cfg.get("places")
        if isinstance(places, dict):
            for alias_name, place_id in places.items():
                aliases.append(
                    ScopedAliasRecord(
                        kind="place",
                        alias=str(alias_name),
                        scope_key=ws_scope,
                        target_id=_to_int_or_none(place_id),
                        metadata={"source_file": source_file},
                    )
                )

        projects = guild_cfg.get("projects")
        if isinstance(projects, dict):
            for alias_name, project_id in projects.items():
                aliases.append(
                    ScopedAliasRecord(
                        kind="project",
                        alias=str(alias_name),
                        scope_key=ws_scope,
                        target_id=_to_int_or_none(project_id),
                        metadata={"source_file": source_file},
                    )
                )

        raw_events = guild_cfg.get("event_projects")
        if isinstance(raw_events, dict):
            event_index = 0
            for event_key, event_cfg in raw_events.items():
                if not isinstance(event_cfg, dict):
                    continue
                event_index += 1
                proj_id = _to_int_or_none(event_cfg.get("project_id"))
                ev_scope: ScopeKey = ("event", f"{guild_id}:{event_index}")
                ensure_scope(ev_scope)
                links.append(
                    ScopeLinkRecord(
                        source_scope_key=ws_scope,
                        target_scope_key=ev_scope,
                        relation="owns_event",
                    )
                )
                if proj_id is not None:
                    settings.append(
                        ScopedSettingRecord(
                            name="inat_project_id",
                            value=proj_id,
                            scope_key=ev_scope,
                        )
                    )
                settings.append(
                    ScopedSettingRecord(
                        name="main",
                        value=bool(event_cfg.get("main", False)),
                        scope_key=ev_scope,
                    )
                )
                for portable_key in ("emoji", "role", "teams"):
                    if (
                        portable_key in event_cfg
                        and event_cfg[portable_key] is not None
                    ):
                        settings.append(
                            ScopedSettingRecord(
                                name=portable_key,
                                value=event_cfg[portable_key],
                                scope_key=ev_scope,
                            )
                        )
                aliases.append(
                    ScopedAliasRecord(
                        kind="event",
                        alias=str(event_key),
                        scope_key=ev_scope,
                        target_id=proj_id,
                        metadata={"source_file": source_file},
                    )
                )
                # Schema 5: the workspace's member_event setting replaces the
                # hardwired "ever" event. The main "ever" event becomes the
                # workspace's member_event.
                if str(event_key) == "ever" and bool(event_cfg.get("main", False)):
                    settings.append(
                        ScopedSettingRecord(
                            name="member_event",
                            value=["event", ev_scope[1]],
                            scope_key=ws_scope,
                        )
                    )

    for discord_user_id, user_cfg in users.items():
        if not isinstance(user_cfg, dict) or not user_cfg:
            continue

        uid_str = str(discord_user_id)
        user_scope: ScopeKey = ("user", uid_str)

        inat_place_id = _to_int_or_none(user_cfg.get("home"))
        inat_user_id = _to_int_or_none(user_cfg.get("inat_user_id"))
        known_all = bool(user_cfg.get("known_all", False))

        raw_known_in = user_cfg.get("known_in")
        known_guild_scopes: list[ScopeKey] = []
        if isinstance(raw_known_in, list):
            for gid in raw_known_in:
                if gid is not None and str(gid) != "0":
                    ws_scope = ("workspace", str(gid))
                    ensure_scope(ws_scope)
                    if ws_scope not in known_guild_scopes:
                        known_guild_scopes.append(ws_scope)

        if inat_user_id is not None or inat_place_id is not None or known_all:
            ensure_scope(user_scope)
            # 'server' and 'banned' have no user_profiles column in schema v5,
            # so they are stored as settings on the user scope
            if "server" in user_cfg and user_cfg["server"] is not None:
                settings.append(
                    ScopedSettingRecord(
                        name="server",
                        value=["workspace", str(user_cfg["server"])],
                        scope_key=user_scope,
                    )
                )
            if user_cfg.get("banned"):
                settings.append(
                    ScopedSettingRecord(
                        name="banned",
                        value=True,
                        scope_key=user_scope,
                    )
                )

            profiles.append(
                UserProfileRecord(
                    user_key=uid_str,
                    user_scope_key=user_scope,
                    inat_user_id=inat_user_id,
                    inat_place_id=inat_place_id,
                    known_all=known_all,
                )
            )
            if inat_place_id is not None:
                settings.append(
                    ScopedSettingRecord(
                        name="inat_place_id",
                        value=inat_place_id,
                        scope_key=user_scope,
                    )
                )

        for ws_scope in known_guild_scopes:
            ensure_scope(user_scope)
            memberships.append(
                ScopeMembershipRecord(
                    scope_key=ws_scope,
                    member_scope_key=user_scope,
                )
            )

    return WorkspaceBundle(
        scopes=scopes,
        links=links,
        settings=settings,
        aliases=aliases,
        profiles=profiles,
        memberships=memberships,
    )
