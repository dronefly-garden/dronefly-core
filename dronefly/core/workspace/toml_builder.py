from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import tomllib
from typing import Any

from ..models.workspace_records import (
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
) -> None:
    for alias_name, target in entries.items():
        if isinstance(target, dict):
            target_id = target.get("id")
            target_slug = target.get("slug")
            meta = {k: v for k, v in target.items() if k not in {"id", "slug"}}
        elif isinstance(target, int):
            target_id = target
            target_slug = None
            meta = {}
        else:
            target_id = None
            target_slug = str(target)
            meta = {}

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


def build_from_toml(
    toml_path: str | Path,
    *,
    _visited: set[Path] | None = None,
) -> WorkspaceBundle:
    """Parse a workspace TOML file (and relative includes) into a WorkspaceBundle."""
    resolved = Path(toml_path).resolve()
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

    for section_name in ("defaults", "cli"):
        section = data.get(section_name)
        if isinstance(section, dict):
            s_meta, s_settings = _split_node_and_settings(section)
            s_key: ScopeKey = (section_name, "default")
            s_path: ScopePath = (section_name,)
            bundle.scopes.append(
                ScopeRecord(
                    namespace=s_key[0],
                    key=s_key[1],
                    label=s_meta.get("_label") or section_name,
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
                inc_bundle = build_from_toml(inc_path, _visited=visited)
                bundle.extend(inc_bundle)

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
                # Included workspace file: "<workspace_id>" = "./path/to/file.toml"
                inc_path = (resolved.parent / ws_val).resolve()
                inc_bundle = build_from_toml(inc_path, _visited=visited)
                ws_scope: ScopeKey = ("workspace", str(ws_key_raw))
                ws_path: ScopePath = ("workspace", str(ws_key_raw))
                bundle.scopes.append(
                    ScopeRecord(
                        namespace="workspace",
                        key=str(ws_key_raw),
                        path=ws_path,
                        parent_scope_key=global_scope,
                        metadata={"source_file": str(inc_path)},
                    )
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
                bundle.extend(inc_bundle)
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
                    for kind_name, entries in ws_aliases_cfg.items():
                        if isinstance(entries, dict):
                            _emit_alias_table(
                                bundle, ws_scope, ws_path, kind_name, entries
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
