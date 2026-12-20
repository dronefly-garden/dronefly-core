from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib
from typing import Any

import attrs

from ..models.workspace import (
    ScopeKey,
    ScopeLinkRecord,
    ScopeMembershipRecord,
    ScopePath,
    ScopeRecord,
    ScopedAliasRecord,
    ScopedSettingRecord,
    UserProfileRecord,
)

NODE_META_KEYS = {"_created_at", "_updated_at", "_label"}
RESERVED_SECTIONS = {"aliases", "user", "workspace", "defaults", "cli"}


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


def event_scope_key(server_id: str | int, inat_project_id: str | int) -> ScopeKey:
    return ("event", f"{server_id}:{inat_project_id}")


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
    return {k: v for k, v in node_meta.items() if k not in NODE_META_KEYS}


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
                value=value,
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

    top_level_table = {k: v for k, v in data.items() if not isinstance(v, dict)}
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

                # Extract nested [workspace.<id>.event.<project_id>] if present
                events_cfg = ws_settings.pop("event", None)
                ws_aliases_cfg = ws_settings.pop("aliases", None)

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

                if isinstance(events_cfg, dict):
                    for project_id, ev_cfg in events_cfg.items():
                        if not isinstance(ev_cfg, dict):
                            continue
                        ev_meta, ev_settings = _split_node_and_settings(ev_cfg)
                        ev_key = event_scope_key(ws_id, project_id)
                        ev_path: ScopePath = (
                            "workspace",
                            ws_id,
                            "event",
                            str(project_id),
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
                                            int(project_id)
                                            if str(project_id).isdigit()
                                            else None
                                        ),
                                    )
                                )

                        _emit_settings(
                            bundle,
                            ev_key,
                            ev_path,
                            ev_settings,
                            ev_meta.get("_updated_at"),
                        )

    return bundle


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
