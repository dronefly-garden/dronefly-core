from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib
from typing import Any

import attrs

from dronefly.core.models.workspace import (
    ScopeKey,
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopePath,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
    scope_key_to_path,
    scope_path_to_key,
)
from dronefly.core.workspace.db import server_event_scope_key

NODE_META_KEYS = {"_created_at", "_updated_at", "_label"}
PROFILE_KEYS = {"inat_user_id", "inat_place_id", "lang", "known_all"}
RESERVED_SECTIONS = {
    "aliases",
    "user",
    "workspace",
    "channel",
    "member",
    "defaults",
    "cli",
    "link",
    "membership",
}

# Setting names whose values are Dronefly scope references rather than plain
# data. These expand to a JSON-safe ``["<namespace>", "<key>"]`` list in the
# database so that import/export is symmetric (see
# docs/tasks/workspace-toml-schema.md in the monorepo). The single element
# form is accepted when the name already implies the namespace, e.g.
# ``default_user = 1`` and ``member_event = 1``.
SCOPE_REF_BY_CHILD_NAMESPACE: dict[str, str] = {
    "default_user": "user",
    "member_event": "event",
}
SCOPE_REF_NAMESPACELESS = {"scope", "member", "source", "target"}
SCOPE_REF_ANY = set(SCOPE_REF_BY_CHILD_NAMESPACE) | set(SCOPE_REF_NAMESPACELESS)


@dataclass
class WorkspaceBundle:
    scopes: list[ScopeRecord] = field(default_factory=list)
    links: list[ScopeLinkRecord] = field(default_factory=list)
    settings: list[ScopedSettingRecord] = field(default_factory=list)
    aliases: list[ScopedAliasRecord] = field(default_factory=list)
    profiles: list[UserProfileRecord] = field(default_factory=list)
    memberships: list[ScopeMembershipRecord] = field(default_factory=list)

    def extend(self, other: WorkspaceBundle) -> None:
        self.scopes.extend(other.scopes)
        self.links.extend(other.links)
        self.settings.extend(other.settings)
        self.aliases.extend(other.aliases)
        self.profiles.extend(other.profiles)
        self.memberships.extend(other.memberships)


def event_scope_key(server_id: str | int, event_id: str | int) -> ScopeKey:
    """Alias of ``server_event_scope_key`` kept for backwards compatibility."""
    return server_event_scope_key(server_id, event_id)


def _is_int_like(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _relativize_scope_ref(
    scope_key: ScopeKey,
    *,
    owner_path: ScopePath,
) -> Any:
    """Render a DB scope key in TOML form relative to ``owner_path``.

    This is the inverse of :func:`_expand_scope_ref`: a scope nested under
    ``owner_path`` renders as ``["<child namespace>", <child id>]``, and any
    other nested scope renders as its dotted ``ScopePath``.
    """
    namespace, key = scope_key
    try:
        path = scope_key_to_path(scope_key)
    except ValueError:
        return [namespace, str(key)]
    if len(path) > len(owner_path) and path[: len(owner_path)] == tuple(owner_path):
        child_namespace, child_key = path[len(owner_path)], path[len(owner_path) + 1]
        if child_namespace == "event":
            scoped = server_event_scope_key(str(owner_path[1]), str(child_key))
            if scoped == scope_key:
                return [
                    child_namespace,
                    int(child_key) if str(child_key).isdigit() else str(child_key),
                ]
            return [namespace, str(key)]
        if (
            scope_key_to_path((child_namespace, str(child_key)))
            == path[: len(owner_path) + 2]
        ):
            return [
                child_namespace,
                int(child_key) if str(child_key).isdigit() else str(child_key),
            ]
    return ".".join(path)


def is_scope_ref_setting(name: str, value: Any) -> bool:
    """Return True for settings stored as a ``["<namespace>", "<key>"]`` list."""
    return (
        name in SCOPE_REF_ANY
        and isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[0], str)
    )


def _scope_ref_value(scope_key: ScopeKey, *, owner_path: ScopePath) -> Any:
    """Convert a DB scope key into a scope reference value relative to owner_path."""
    return _relativize_scope_ref(scope_key, owner_path=owner_path)


def _expand_scope_ref(
    name: str,
    value: Any,
    *,
    owner_path: ScopePath,
) -> Any:
    """Expand a scope reference in TOML value form to a DB-ready value.

    Plain values (``inat_user_id``, numbers, ...) pass through unchanged.
    Accepted scope reference forms:

    - ``["<namespace>", <id>]``: a child scope of ``owner_path``.
    - ``["<namespace>", "<raw db key>"]``: also accepted for losslessness.
    - ``"<workspace>.<id>.event.<local id>"``: any other nested scope, i.e.
      ``".".join(ScopePath)``.
    - a bare id or ``[<id>]`` when ``name`` implies the namespace
      (``default_user``, ``member_event``).

    Everything else is returned as-is so bare integers and non-reference
    strings such as ``"activity:5m"`` are preserved.
    """
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and isinstance(value[0], str):
            namespace, raw_key = value[0], value[1]
            if (
                namespace == "event"
                and owner_path[:1] == ("workspace",)
                and len(owner_path) == 2
                and ":" not in str(raw_key)
            ):
                return [
                    "event",
                    f"{owner_path[1]}:{str(raw_key)}",
                ]
            return [namespace, str(raw_key)]
        # [id] form with an implied namespace
        if name in SCOPE_REF_BY_CHILD_NAMESPACE:
            implied = SCOPE_REF_BY_CHILD_NAMESPACE[name]
            return _expand_scope_ref(
                name,
                [implied, value[0]],
                owner_path=owner_path,
            )
        return list(value)

    if isinstance(value, str) and value and "." in value:
        parts = tuple(value.split("."))
        try:
            return list(scope_path_to_key(parts))
        except (ValueError, IndexError):
            return value

    if isinstance(value, int) and not isinstance(value, bool):
        if name == "default_user":
            return ["user", str(value)]
        if name == "member_event" and owner_path[:1] == ("workspace",):
            return [
                "event",
                server_event_scope_key(str(owner_path[1]), str(value))[1],
            ]

    return value


def _split_node_and_settings(
    table: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    node_meta: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    for key, value in table.items():
        if key.startswith("_"):
            node_meta[key] = value
        else:
            settings[key] = value
    return node_meta, settings


def _extra_metadata(node_meta: dict[str, Any]) -> dict[str, Any]:
    # Node metadata keys in TOML carry a leading underscore; strip it so the
    # exporter can re-add it without doubling (``_env`` -> ``env``).
    return {
        (k[1:] if k.startswith("_") else k): v
        for k, v in node_meta.items()
        if k not in NODE_META_KEYS
    }


def _emit_settings(
    bundle: WorkspaceBundle,
    scope_key: ScopeKey,
    scope_path: ScopePath,
    settings: dict[str, Any],
    updated_at: str | None,
) -> None:
    for name, value in settings.items():
        bundle.settings.append(
            ScopedSettingRecord(
                scope_key=scope_key,
                scope_path=scope_path,
                name=name,
                value=_expand_scope_ref(name, value, owner_path=scope_path),
                updated_at=updated_at,
            )
        )


def _emit_alias_table(
    bundle: WorkspaceBundle,
    scope_key: ScopeKey,
    scope_path: ScopePath,
    kind: str,
    entries: dict[str, Any],
    *,
    source_file: str | None = None,
) -> None:
    base_meta: dict[str, Any] = {"source_file": source_file} if source_file else {}

    for alias_name, target in entries.items():
        if isinstance(target, dict):
            target_id = target.get("id")
            if isinstance(target_id, bool):
                target_id = None
            target_slug = target.get("slug")
            entry_meta = {k: v for k, v in target.items() if k not in {"id", "slug"}}
            meta = {**base_meta, **entry_meta}
        elif isinstance(target, int) and not isinstance(target, bool):
            target_id = target
            target_slug = None
            meta = dict(base_meta)
        else:
            target_id = None
            target_slug = str(target)
            meta = dict(base_meta)

        bundle.aliases.append(
            ScopedAliasRecord(
                scope_key=scope_key,
                scope_path=scope_path,
                kind=kind,
                alias=str(alias_name),
                target_id=target_id,
                target_slug=target_slug,
                metadata=meta,
            )
        )


def _relative_source_path(target: Path, base_dir: Path) -> str:
    """Return a POSIX-style relative path from base_dir to target using pathlib.Path."""
    target_resolved = target.resolve()
    base_resolved = base_dir.resolve()
    if target_resolved.is_relative_to(base_resolved):
        rel = target_resolved.relative_to(base_resolved)
        return rel.as_posix()

    target_parts = target_resolved.parts
    base_parts = base_resolved.parts
    common_len = 0
    for a, b in zip(base_parts, target_parts):
        if a == b:
            common_len += 1
        else:
            break

    up_steps = [".."] * (len(base_parts) - common_len)
    down_steps = list(target_parts[common_len:])
    return Path(*up_steps, *down_steps).as_posix() if (up_steps or down_steps) else "."


def build_from_toml(
    toml_path: str | Path,
    *,
    _visited: set[Path] | None = None,
    _root_dir: Path | None = None,
) -> WorkspaceBundle:
    """Parse a workspace TOML file (and relative includes) into a WorkspaceBundle."""
    resolved = Path(toml_path).resolve()
    root_dir = (_root_dir if _root_dir is not None else resolved.parent).resolve()

    visited = _visited if _visited is not None else set()
    if resolved in visited:
        raise ValueError(f"Circular TOML include detected: {resolved}")
    visited.add(resolved)

    data = tomllib.loads(resolved.read_text(encoding="utf-8"))
    bundle = WorkspaceBundle()

    # 1. Top-level / global workspace settings and sections
    global_scope: ScopeKey = ("workspace", "global")
    global_path: ScopePath = ("workspace", "global")

    top_level_table = {
        k: v
        for k, v in data.items()
        if isinstance(v, (str, int, float, bool, list)) or k.startswith("_")
    }
    if top_level_table:
        g_meta, g_settings = _split_node_and_settings(top_level_table)
        bundle.scopes.append(
            ScopeRecord(
                namespace=global_scope[0],
                key=global_scope[1],
                label=g_meta.get("_label"),
                path=global_path,
                created_at=g_meta.get("_created_at"),
                updated_at=g_meta.get("_updated_at"),
                metadata=_extra_metadata(g_meta),
            )
        )
        _emit_settings(
            bundle, global_scope, global_path, g_settings, g_meta.get("_updated_at")
        )

    is_root = len(visited) == 1
    if is_root:
        has_global_scope = any(
            s.namespace == global_scope[0] and s.key == global_scope[1]
            for s in bundle.scopes
        )
        defaults_section = data.get("defaults")
        has_defaults = isinstance(defaults_section, dict)

        if not has_global_scope and (
            has_defaults or data.get("cli") or data.get("workspace")
        ):
            d_meta, _ = (
                _split_node_and_settings(defaults_section) if has_defaults else ({}, {})
            )
            bundle.scopes.append(
                ScopeRecord(
                    namespace=global_scope[0],
                    key=global_scope[1],
                    label=d_meta.get("_label") or "global",
                    path=global_path,
                    created_at=d_meta.get("_created_at"),
                    updated_at=d_meta.get("_updated_at"),
                    metadata=_extra_metadata(d_meta),
                )
            )
            has_global_scope = True

        if has_defaults:
            d_meta, d_settings = _split_node_and_settings(defaults_section)
            _emit_settings(
                bundle,
                global_scope,
                global_path,
                d_settings,
                d_meta.get("_updated_at"),
            )

        cli_section = data.get("cli")
        if isinstance(cli_section, dict):
            s_meta, s_settings = _split_node_and_settings(cli_section)
            s_key: ScopeKey = ("cli", "default")
            s_path: ScopePath = ("cli",)
            s_aliases_cfg = s_settings.pop("aliases", None)
            bundle.scopes.append(
                ScopeRecord(
                    namespace=s_key[0],
                    key=s_key[1],
                    label=s_meta.get("_label") or "cli",
                    path=s_path,
                    parent_scope_key=global_scope,
                    created_at=s_meta.get("_created_at"),
                    updated_at=s_meta.get("_updated_at"),
                    metadata=_extra_metadata(s_meta),
                )
            )
            bundle.links.append(
                ScopeLinkRecord(
                    source_scope_key=global_scope,
                    target_scope_key=s_key,
                    source_path=global_path,
                    target_path=s_path,
                    relation="inherits",
                )
            )
            _emit_settings(bundle, s_key, s_path, s_settings, s_meta.get("_updated_at"))
            if isinstance(s_aliases_cfg, dict):
                for kind_name, entries in s_aliases_cfg.items():
                    if isinstance(entries, dict):
                        _emit_alias_table(bundle, s_key, s_path, kind_name, entries)

        # 1b. Top-level [[link]] entries (non-structural links only; the
        # structural contains/owns_event relations are derived from nesting)
        _emit_link_entries(bundle, data.get("link"), owner_path=global_path)

    # 1c. Top-level [[membership]] entries (nested memberships are handled
    # per-section in the workspace/user blocks below)
    _emit_membership_entries(bundle, data.get("membership"), owner_path=global_path)

    # 2. Top-level [aliases.<kind>] or [aliases] file includes
    aliases_section = data.get("aliases")
    if isinstance(aliases_section, dict):
        for key, val in aliases_section.items():
            if isinstance(val, dict):
                _emit_alias_table(bundle, global_scope, global_path, key, val)
            elif isinstance(val, str):
                inc_path = (resolved.parent / val).resolve()
                source_rel = _relative_source_path(inc_path, root_dir)
                bundle.aliases.extend(
                    _collect_included_aliases(
                        inc_path,
                        kind=key,
                        scope_key=global_scope,
                        scope_path=global_path,
                        source_file=source_rel,
                        visited=visited,
                        root_dir=root_dir,
                    )
                )

    # 3. [user.<id>] sections
    users_section = data.get("user")
    if isinstance(users_section, dict):
        for user_id, user_cfg in users_section.items():
            if not isinstance(user_cfg, dict):
                continue
            u_meta, u_settings = _split_node_and_settings(user_cfg)
            u_key: ScopeKey = ("user", str(user_id))
            u_path: ScopePath = ("user", str(user_id))
            bundle.scopes.append(
                ScopeRecord(
                    namespace="user",
                    key=str(user_id),
                    label=u_meta.get("_label"),
                    path=u_path,
                    parent_scope_key=global_scope,
                    created_at=u_meta.get("_created_at"),
                    updated_at=u_meta.get("_updated_at"),
                    metadata=_extra_metadata(u_meta),
                )
            )
            bundle.profiles.append(
                UserProfileRecord(
                    user_key=str(user_id),
                    user_scope_key=u_key,
                    inat_user_id=u_settings.pop("inat_user_id", None),
                    inat_place_id=u_settings.pop("inat_place_id", None),
                    lang=u_settings.pop("lang", None),
                    known_all=bool(u_settings.pop("known_all", False)),
                    created_at=u_meta.get("_created_at"),
                    updated_at=u_meta.get("_updated_at"),
                    metadata=_extra_metadata(u_meta),
                )
            )
            _emit_settings(bundle, u_key, u_path, u_settings, u_meta.get("_updated_at"))
            # [user.<id>.aliases.*] is structural, like other alias tables
            u_aliases_cfg = u_settings.pop("aliases", None)
            if isinstance(u_aliases_cfg, dict):
                for kind_name, entries in u_aliases_cfg.items():
                    if isinstance(entries, dict):
                        _emit_alias_table(bundle, u_key, u_path, kind_name, entries)
            _emit_membership_entries(
                bundle, u_settings.get("membership"), owner_path=u_path
            )

    # 3b. [channel.<id>] / [member.<guild id>.<user id>] sections
    #
    # Port-specific namespaces are opaque to core: every non-meta key in these
    # sections becomes a scoped setting verbatim. Discord (not Dronefly) is
    # the authority for whether the channel/member exists, so callers must
    # re-validate against Discord before acting on them.
    channels_section = data.get("channel")
    if isinstance(channels_section, dict):
        for channel_id, channel_cfg in channels_section.items():
            if not isinstance(channel_cfg, dict):
                continue
            c_meta, c_settings = _split_node_and_settings(channel_cfg)
            c_key: ScopeKey = ("channel", str(channel_id))
            c_path: ScopePath = ("channel", str(channel_id))
            bundle.scopes.append(
                ScopeRecord(
                    namespace="channel",
                    key=str(channel_id),
                    label=c_meta.get("_label"),
                    path=c_path,
                    parent_scope_key=global_scope,
                    created_at=c_meta.get("_created_at"),
                    updated_at=c_meta.get("_updated_at"),
                    metadata=_extra_metadata(c_meta),
                )
            )
            _emit_settings(bundle, c_key, c_path, c_settings, c_meta.get("_updated_at"))
            c_aliases_cfg = c_settings.pop("aliases", None)
            if isinstance(c_aliases_cfg, dict):
                for kind_name, entries in c_aliases_cfg.items():
                    if isinstance(entries, dict):
                        _emit_alias_table(bundle, c_key, c_path, kind_name, entries)
            _emit_membership_entries(
                bundle, c_settings.get("membership"), owner_path=c_path
            )

    members_section = data.get("member")
    if isinstance(members_section, dict):
        for guild_id, guild_members in members_section.items():
            if not isinstance(guild_members, dict):
                continue
            for discord_user_id, member_cfg in guild_members.items():
                if not isinstance(member_cfg, dict):
                    continue
                m_meta, m_settings = _split_node_and_settings(member_cfg)
                m_key: ScopeKey = ("member", f"{guild_id}:{discord_user_id}")
                m_path: ScopePath = ("member", str(guild_id), str(discord_user_id))
                bundle.scopes.append(
                    ScopeRecord(
                        namespace="member",
                        key=m_key[1],
                        label=m_meta.get("_label"),
                        path=m_path,
                        parent_scope_key=global_scope,
                        created_at=m_meta.get("_created_at"),
                        updated_at=m_meta.get("_updated_at"),
                        metadata=_extra_metadata(m_meta),
                    )
                )
                _emit_settings(
                    bundle, m_key, m_path, m_settings, m_meta.get("_updated_at")
                )
                m_aliases_cfg = m_settings.pop("aliases", None)
                if isinstance(m_aliases_cfg, dict):
                    for kind_name, entries in m_aliases_cfg.items():
                        if isinstance(entries, dict):
                            _emit_alias_table(bundle, m_key, m_path, kind_name, entries)
                _emit_membership_entries(
                    bundle, m_settings.get("membership"), owner_path=m_path
                )

    # 4. [workspace] includes and [workspace.<id>] inline sections
    workspace_section = data.get("workspace")
    if isinstance(workspace_section, dict):
        for ws_key_raw, ws_val in workspace_section.items():
            if isinstance(ws_val, str):
                inc_path = (resolved.parent / ws_val).resolve()
                source_rel = _relative_source_path(inc_path, root_dir)
                inc_bundle = build_from_toml(
                    inc_path,
                    _visited=visited,
                    _root_dir=root_dir,
                )
                ws_scope: ScopeKey = ("workspace", str(ws_key_raw))
                ws_path: ScopePath = ("workspace", str(ws_key_raw))
                rebound = _rebind_workspace_include(
                    inc_bundle,
                    ws_scope=ws_scope,
                    ws_path=ws_path,
                    source_file=source_rel,
                )
                bundle.links.append(
                    ScopeLinkRecord(
                        source_scope_key=global_scope,
                        target_scope_key=ws_scope,
                        source_path=global_path,
                        target_path=ws_path,
                        relation="includes",
                    )
                )
                bundle.extend(rebound)
            elif isinstance(ws_val, dict):
                # Inline [workspace.<id>] section
                ws_id = str(ws_key_raw)
                ws_scope = ("workspace", ws_id)
                ws_path = ("workspace", ws_id)
                ws_meta, ws_settings = _split_node_and_settings(ws_val)

                # Extract nested sections before treating the rest as settings
                defaults_cfg = (
                    ws_settings.pop("defaults", None)
                    if isinstance(ws_settings.get("defaults"), dict)
                    else None
                )
                events_cfg = ws_settings.pop("event", None)
                # Alias tables (both [workspace.<id>.aliases.*] and the
                # generic [workspace.<id>.aliases] form emitted by the
                # exporter) are structural, not settings
                ws_aliases_cfg = ws_settings.pop("aliases", None)
                ws_memberships_cfg = ws_settings.pop("membership", None)

                bundle.scopes.append(
                    ScopeRecord(
                        namespace="workspace",
                        key=ws_id,
                        label=ws_meta.get("_label"),
                        path=ws_path,
                        parent_scope_key=global_scope,
                        created_at=ws_meta.get("_created_at"),
                        updated_at=ws_meta.get("_updated_at"),
                        metadata=_extra_metadata(ws_meta),
                    )
                )
                bundle.links.append(
                    ScopeLinkRecord(
                        source_scope_key=global_scope,
                        target_scope_key=ws_scope,
                        source_path=global_path,
                        target_path=ws_path,
                        relation="contains",
                    )
                )
                _emit_settings(
                    bundle, ws_scope, ws_path, ws_settings, ws_meta.get("_updated_at")
                )

                # [workspace.<id>.defaults] holds plain settings on the
                # workspace scope, mirroring the root [defaults] section
                if isinstance(defaults_cfg, dict):
                    d_meta, d_settings = _split_node_and_settings(defaults_cfg)
                    _emit_settings(
                        bundle,
                        ws_scope,
                        ws_path,
                        d_settings,
                        d_meta.get("_updated_at") or ws_meta.get("_updated_at"),
                    )

                if isinstance(ws_aliases_cfg, dict):
                    ws_source_rel = _relative_source_path(resolved, root_dir)
                    for kind_name, entries in ws_aliases_cfg.items():
                        if isinstance(entries, dict):
                            _emit_alias_table(
                                bundle,
                                ws_scope,
                                ws_path,
                                kind_name,
                                entries,
                                source_file=ws_source_rel,
                            )

                # Nested [[workspace.<id>.membership]] entries
                _emit_membership_entries(bundle, ws_memberships_cfg, owner_path=ws_path)

                if isinstance(events_cfg, dict):
                    for event_id, ev_cfg in events_cfg.items():
                        if not isinstance(ev_cfg, dict):
                            continue
                        ev_meta, ev_settings = _split_node_and_settings(ev_cfg)
                        # The section key is the local event id; the iNat
                        # project id is an ordinary property of the event
                        ev_key = server_event_scope_key(ws_id, event_id)
                        ev_path: ScopePath = (
                            "workspace",
                            ws_id,
                            "event",
                            str(event_id),
                        )

                        bundle.scopes.append(
                            ScopeRecord(
                                namespace=ev_key[0],
                                key=ev_key[1],
                                label=ev_meta.get("_label"),
                                path=ev_path,
                                parent_scope_key=ws_scope,
                                created_at=ev_meta.get("_created_at"),
                                updated_at=ev_meta.get("_updated_at"),
                                metadata=_extra_metadata(ev_meta),
                            )
                        )
                        bundle.links.append(
                            ScopeLinkRecord(
                                source_scope_key=ws_scope,
                                target_scope_key=ev_key,
                                source_path=ws_path,
                                target_path=ev_path,
                                relation="owns_event",
                            )
                        )

                        inat_project_id = ev_settings.get("inat_project_id")
                        alias_val = ev_settings.pop("alias", None)
                        if alias_val:
                            aliases_list = (
                                alias_val
                                if isinstance(alias_val, list)
                                else [alias_val]
                            )
                            for a in aliases_list:
                                bundle.aliases.append(
                                    ScopedAliasRecord(
                                        scope_key=ev_key,
                                        scope_path=ev_path,
                                        kind="event",
                                        alias=str(a),
                                        target_id=(
                                            int(inat_project_id)
                                            if _is_int_like(inat_project_id)
                                            else None
                                        ),
                                    )
                                )

                        ev_memberships_cfg = ev_settings.pop("membership", None)
                        ev_aliases_cfg2 = ev_settings.pop("aliases", None)
                        if isinstance(ev_aliases_cfg2, dict):
                            for kind_name, entries in ev_aliases_cfg2.items():
                                if isinstance(entries, dict):
                                    _emit_alias_table(
                                        bundle,
                                        ev_key,
                                        ev_path,
                                        kind_name,
                                        entries,
                                    )
                        _emit_settings(
                            bundle,
                            ev_key,
                            ev_path,
                            ev_settings,
                            ev_meta.get("_updated_at"),
                        )
                        _emit_membership_entries(
                            bundle, ev_memberships_cfg, owner_path=ev_path
                        )

    return bundle


STRUCTURAL_RELATIONS = {"contains", "inherits", "owns_event"}


def _ref_value_to_scope_key(value: Any, *, owner_path: ScopePath) -> ScopeKey | None:
    expanded = _expand_scope_ref("", value, owner_path=owner_path)
    if (
        isinstance(expanded, list)
        and len(expanded) == 2
        and isinstance(expanded[0], str)
    ):
        return (expanded[0], expanded[1])
    return None


def _emit_link_entries(
    bundle: WorkspaceBundle,
    raw: Any,
    *,
    owner_path: ScopePath,
) -> None:
    """Emit non-structural ``[[link]]`` entries (structural ones are derived)."""
    if raw is None:
        return
    entries = raw if isinstance(raw, list) else [raw]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        source_key = _ref_value_to_scope_key(entry.get("source"), owner_path=owner_path)
        target_key = _ref_value_to_scope_key(entry.get("target"), owner_path=owner_path)
        if source_key is None or target_key is None:
            continue
        meta = {
            k: v
            for k, v in entry.items()
            if k not in {"source", "target", "relation", "priority"}
        }
        bundle.links.append(
            ScopeLinkRecord(
                source_scope_key=source_key,
                target_scope_key=target_key,
                source_path=scope_key_to_path(source_key),
                target_path=scope_key_to_path(target_key),
                relation=str(entry.get("relation") or "inherits"),
                priority=(
                    int(entry.get("priority") or 0)
                    if _is_int_like(entry.get("priority"))
                    else 0
                ),
                metadata=meta,
            )
        )


def _emit_membership_entries(
    bundle: WorkspaceBundle,
    raw: Any,
    *,
    owner_path: ScopePath,
) -> None:
    """Emit ``[[membership]]`` entries nested under their owning section."""
    if raw is None:
        return
    owner_key = scope_path_to_key(owner_path)
    entries = raw if isinstance(raw, list) else [raw]
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        member_key = _ref_value_to_scope_key(entry.get("member"), owner_path=owner_path)
        if member_key is None:
            continue
        scope_key = (
            _ref_value_to_scope_key(
                entry.get("scope", owner_path), owner_path=owner_path
            )
            or owner_key
        )
        meta = {
            k: v
            for k, v in entry.items()
            if k
            not in {
                "scope",
                "member",
                "role",
                "token",
                "active",
                "_created_at",
                "_updated_at",
            }
        }
        bundle.memberships.append(
            ScopeMembershipRecord(
                scope_key=scope_key,
                member_scope_key=member_key,
                role=str(entry.get("role") or "member"),
                token=entry.get("token"),
                active=bool(entry.get("active", True)),
                created_at=entry.get("_created_at"),
                updated_at=entry.get("_updated_at"),
                metadata=meta,
            )
        )


def _rebind_workspace_include(
    inc_bundle: WorkspaceBundle,
    *,
    ws_scope: ScopeKey,
    ws_path: ScopePath,
    source_file: str,
) -> WorkspaceBundle:
    """Rebind global-scoped items from an included workspace file onto ws_scope."""
    global_scope: ScopeKey = ("workspace", "global")
    global_path: ScopePath = ("workspace", "global")

    rebound = WorkspaceBundle()
    inc_global_meta: dict[str, Any] = {"source_file": source_file}
    inc_global_label: str | None = None
    inc_global_created: str | None = None
    inc_global_updated: str | None = None

    for sc in inc_bundle.scopes:
        if (sc.namespace, sc.key) == global_scope:
            if sc.label is not None:
                inc_global_label = sc.label
            if sc.created_at is not None:
                inc_global_created = sc.created_at
            if sc.updated_at is not None:
                inc_global_updated = sc.updated_at
            inc_global_meta.update(sc.metadata)
            continue

        parent = (
            ws_scope if sc.parent_scope_key == global_scope else sc.parent_scope_key
        )
        path = (
            ws_path + sc.path[len(global_path) :]
            if sc.path[: len(global_path)] == global_path
            else sc.path
        )
        rebound.scopes.append(attrs.evolve(sc, parent_scope_key=parent, path=path))

    rebound.scopes.append(
        ScopeRecord(
            namespace=ws_scope[0],
            key=ws_scope[1],
            label=inc_global_label,
            path=ws_path,
            parent_scope_key=("workspace", "global"),
            created_at=inc_global_created,
            updated_at=inc_global_updated,
            metadata=inc_global_meta,
        )
    )

    for link in inc_bundle.links:
        src_key = (
            ws_scope if link.source_scope_key == global_scope else link.source_scope_key
        )
        tgt_key = (
            ws_scope if link.target_scope_key == global_scope else link.target_scope_key
        )
        src_path = ws_path if link.source_path == global_path else link.source_path
        tgt_path = ws_path if link.target_path == global_path else link.target_path
        rebound.links.append(
            attrs.evolve(
                link,
                source_scope_key=src_key,
                target_scope_key=tgt_key,
                source_path=src_path,
                target_path=tgt_path,
            )
        )

    for setting in inc_bundle.settings:
        if setting.scope_key == global_scope:
            rebound.settings.append(
                attrs.evolve(setting, scope_key=ws_scope, scope_path=ws_path)
            )
        else:
            rebound.settings.append(setting)

    for alias in inc_bundle.aliases:
        meta = {"source_file": source_file, **alias.metadata}
        if alias.scope_key == global_scope:
            rebound.aliases.append(
                attrs.evolve(
                    alias,
                    scope_key=ws_scope,
                    scope_path=ws_path,
                    metadata=meta,
                )
            )
        else:
            rebound.aliases.append(attrs.evolve(alias, metadata=meta))

    rebound.profiles.extend(inc_bundle.profiles)
    rebound.memberships.extend(inc_bundle.memberships)
    return rebound


def _collect_included_aliases(
    inc_path: Path,
    *,
    kind: str,
    scope_key: ScopeKey,
    scope_path: ScopePath,
    source_file: str,
    visited: set[Path],
    root_dir: Path,
) -> list[ScopedAliasRecord]:
    inc_bundle = build_from_toml(inc_path, _visited=visited, _root_dir=root_dir)
    matching = [al for al in inc_bundle.aliases if al.kind == kind]
    if matching:
        return [
            attrs.evolve(
                al,
                scope_key=scope_key,
                scope_path=scope_path,
                kind=kind,
                metadata={"source_file": source_file, **al.metadata},
            )
            for al in matching
        ]

    inc_data = tomllib.loads(inc_path.read_text(encoding="utf-8"))
    temp = WorkspaceBundle()

    if isinstance(inc_data.get(kind), dict):
        _emit_alias_table(
            temp,
            scope_key,
            scope_path,
            kind,
            inc_data[kind],
            source_file=source_file,
        )
        return temp.aliases

    loose_entries = {
        k: v
        for k, v in inc_data.items()
        if isinstance(v, dict) and k not in RESERVED_SECTIONS
    }
    if loose_entries:
        _emit_alias_table(
            temp,
            scope_key,
            scope_path,
            kind,
            loose_entries,
            source_file=source_file,
        )

    return temp.aliases
