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

# Red sections import verbatim into these scopes. "GLOBAL" is the cog's
# global settings; "TEXTCHANNEL" is Red's name for the channel section.
GLOBAL_SCOPE: ScopeKey = ("workspace", "global")

# Keys consumed structurally (aliases / typed conversions) rather than stored
# verbatim. Anything not listed here is stored as a scoped setting under its
# Red name, so the import stays lossless even for keys added later.
_GUILD_STRUCTURAL_KEYS = {"home", "places", "projects", "event_projects"}
_GUILD_SCOPE_REF_KEYS = {"server"}
_USER_STRUCTURAL_KEYS = {"home", "inat_user_id", "known_in", "known_all", "lang"}
_USER_SCOPE_REF_KEYS = {"server"}
# Bot-owned migration state, not workspace data. The workspace cookie is
# recorded by the caller that runs the import.
_GLOBAL_SKIP_KEYS = {"schema_version"}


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


_COG_SECTIONS = ("GUILD", "USER", "GLOBAL", "TEXTCHANNEL", "MEMBER")


def _is_unconfigured(raw: dict[str, Any]) -> bool:
    """True when Red has stored nothing for the cog yet.

    Red's JSON driver creates a new cog's settings.json as ``{}`` (or, once the
    cog's identifier key exists, ``{"1607": {}}``). That is a fresh install, not
    a malformed file, so it must not be reported as an error.
    """
    return all(isinstance(value, dict) and not value for value in raw.values())


def _extract_cog_root(raw: dict[str, Any]) -> dict[str, Any]:
    """Return the cog config root (e.g. '1607') from INatCog settings.json.

    The root is identified by any of its sections (GUILD, USER, GLOBAL,
    TEXTCHANNEL, MEMBER), not just GUILD/USER.
    """
    if any(name in raw for name in _COG_SECTIONS):
        return raw
    for value in raw.values():
        if isinstance(value, dict) and any(name in value for name in _COG_SECTIONS):
            return value
    raise ValueError(
        "Could not locate any of the "
        f"{'/'.join(_COG_SECTIONS)} sections in INatCog settings.json."
    )


def build_from_red_settings_json(settings_path: Path) -> WorkspaceBundle:
    """Parse every section of Red INatCog settings.json into a WorkspaceBundle.

    Sections ``GLOBAL``/``GUILD``/``USER``/``TEXTCHANNEL``/``MEMBER`` are all
    imported. Keys the importer doesn't consume structurally are stored as
    scoped settings verbatim, so nothing is lost.

    A file with no configuration at all (``{}``, as Red writes for a cog that
    has never stored anything) yields an empty bundle. A non-empty file with no
    recognizable section is still an error.
    """
    if not settings_path.is_file():
        raise FileNotFoundError(f"INatCog settings.json not found: {settings_path}")

    raw = json.loads(settings_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(
            "Invalid INatCog settings.json: expected top-level JSON object."
        )

    if _is_unconfigured(raw):
        return WorkspaceBundle()

    root = _extract_cog_root(raw)
    guilds = root.get("GUILD") or {}
    users = root.get("USER") or {}
    global_cfg = root.get("GLOBAL") or {}
    channels = root.get("TEXTCHANNEL") or {}
    members = root.get("MEMBER") or {}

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

    def store_verbatim(
        scope: ScopeKey, cfg: dict[str, Any], *, structural: set, scope_ref: set
    ) -> None:
        """Store every non-structural key as a setting on ``scope``.

        Scope reference keys (``server``) are encoded as ``["workspace", id]``.
        """
        ensure_scope(scope)
        for name, value in cfg.items():
            if name in structural or name in _GLOBAL_SKIP_KEYS:
                continue
            if name in scope_ref:
                if value is not None:
                    settings.append(
                        ScopedSettingRecord(
                            name=name,
                            value=["workspace", str(value)],
                            scope_key=scope,
                        )
                    )
                continue
            settings.append(
                ScopedSettingRecord(name=name, value=value, scope_key=scope)
            )

    # GLOBAL section -> ("workspace", "global"). Red's global `home` is the
    # default iNat place, which core already names `inat_place_id`.
    if isinstance(global_cfg, dict) and global_cfg:
        store_verbatim(
            GLOBAL_SCOPE,
            global_cfg,
            structural=set(),
            scope_ref=set(),
        )
        global_home = _to_int_or_none(global_cfg.get("home"))
        if global_home is not None:
            settings.append(
                ScopedSettingRecord(
                    name="inat_place_id",
                    value=global_home,
                    scope_key=GLOBAL_SCOPE,
                )
            )

    for guild_id, guild_cfg in guilds.items():
        if not isinstance(guild_cfg, dict):
            continue
        ws_scope: ScopeKey = ("workspace", str(guild_id))
        ensure_scope(ws_scope)

        # Every guild key we don't consume structurally lands on the workspace
        # scope verbatim (roles, `listen`, `bot_prefixes`, ...).
        store_verbatim(
            ws_scope,
            guild_cfg,
            structural=_GUILD_STRUCTURAL_KEYS,
            scope_ref=_GUILD_SCOPE_REF_KEYS,
        )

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
                for portable_key, value in event_cfg.items():
                    if portable_key == "project_id" or value is None:
                        continue
                    settings.append(
                        ScopedSettingRecord(
                            name=portable_key,
                            value=value,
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

    # TEXTCHANNEL -> ("channel", <channel id>). Red is the authority for the
    # channel itself; the DB only keeps Dronefly's per-channel prefs.
    if isinstance(channels, dict):
        for channel_id, channel_cfg in channels.items():
            if not isinstance(channel_cfg, dict) or not channel_cfg:
                continue
            store_verbatim(
                ("channel", str(channel_id)),
                channel_cfg,
                structural=set(),
                scope_ref=set(),
            )

    # MEMBER -> ("member", "<guild id>:<discord user id>"). Red is the
    # authority for guild membership; this keeps only per-member prefs (e.g.
    # `auto_respond`). It is distinct from the portable ("user", uid) profile
    # and from scope_memberships (Dronefly/event membership).
    if isinstance(members, dict):
        for guild_id, guild_members in members.items():
            if not isinstance(guild_members, dict):
                continue
            for discord_user_id, member_cfg in guild_members.items():
                if not isinstance(member_cfg, dict) or not member_cfg:
                    continue
                store_verbatim(
                    ("member", f"{guild_id}:{discord_user_id}"),
                    member_cfg,
                    structural=set(),
                    scope_ref=set(),
                )

    for discord_user_id, user_cfg in users.items():
        if not isinstance(user_cfg, dict) or not user_cfg:
            continue

        uid_str = str(discord_user_id)
        user_scope: ScopeKey = ("user", uid_str)

        inat_place_id = _to_int_or_none(user_cfg.get("home"))
        inat_user_id = _to_int_or_none(user_cfg.get("inat_user_id"))
        known_all = bool(user_cfg.get("known_all", False))
        lang = user_cfg.get("lang") or None
        if lang == "None":  # literal string produced by schema <=2 clear operations
            lang = None

        raw_known_in = user_cfg.get("known_in")
        known_guild_scopes: list[ScopeKey] = []
        known_in_dm = False
        if isinstance(raw_known_in, list):
            for gid in raw_known_in:
                if gid is None:
                    continue
                if str(gid) == "0":
                    # Red's DM marker: the user added themself via DM. It is
                    # not a workspace, so it becomes a setting instead of a
                    # membership in a fake ("workspace", "0") scope.
                    known_in_dm = True
                    continue
                ws_scope = ("workspace", str(gid))
                ensure_scope(ws_scope)
                if ws_scope not in known_guild_scopes:
                    known_guild_scopes.append(ws_scope)

        # Import when the profile has content OR when the user has any other
        # setting (lang, server, banned, DM marker, ...) so a user with only
        # e.g. `lang` set is not silently dropped.
        extra_settings = [
            name
            for name in user_cfg
            if name not in _USER_STRUCTURAL_KEYS and name not in _USER_SCOPE_REF_KEYS
        ]
        has_profile = (
            inat_user_id is not None
            or inat_place_id is not None
            or known_all
            or bool(lang)
        )
        if has_profile or extra_settings:
            ensure_scope(user_scope)
            store_verbatim(
                user_scope,
                user_cfg,
                structural=_USER_STRUCTURAL_KEYS,
                scope_ref=_USER_SCOPE_REF_KEYS,
            )
            if known_in_dm:
                settings.append(
                    ScopedSettingRecord(
                        name="known_dm",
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
                    lang=lang,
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
