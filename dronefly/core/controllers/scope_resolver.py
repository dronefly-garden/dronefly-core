from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
import json
from pathlib import Path
import tomllib
from typing import Any, Optional

import attrs

from dronefly.core.models.workspace_records import ScopeKey, ScopedAliasRecord

LinkProvider = Callable[[ScopeKey], Awaitable[Iterable[tuple[ScopeKey, int]]]]
SettingLookup = Callable[[ScopeKey, str], Awaitable[tuple[bool, Any]]]
AliasLookup = Callable[[ScopeKey, str, str], Awaitable[Optional[ScopedAliasRecord]]]


@attrs.define(frozen=True)
class ResolvedValue:
    """Resolved value from SQLite, read-only TOML overlay, or default."""

    value: Any
    source: str  # "sqlite", "toml", or "default"
    scope: Optional[ScopeKey] = None


class ReadOnlyTomlOverlay:
    """Read-only configuration seed/override layer loaded from TOML."""

    def __init__(self, data: Optional[dict[str, Any]] = None) -> None:
        self._data: dict[str, Any] = data or {}

    @classmethod
    def from_file(cls, path: Path | str) -> "ReadOnlyTomlOverlay":
        file_path = Path(path)
        if not file_path.exists():
            return cls({})
        with file_path.open("rb") as handle:
            parsed = tomllib.load(handle)
        return cls(parsed if isinstance(parsed, dict) else {})

    def get_setting(self, scope: ScopeKey, name: str) -> tuple[bool, Any]:
        ns, key = scope
        scopes_section = self._data.get("scopes", {})
        ns_section = (
            scopes_section.get(ns, {}) if isinstance(scopes_section, dict) else {}
        )
        key_section = ns_section.get(key, {}) if isinstance(ns_section, dict) else {}
        if isinstance(key_section, dict) and name in key_section:
            return True, key_section[name]

        global_section = self._data.get("global", {})
        if (
            ns == "global"
            and isinstance(global_section, dict)
            and name in global_section
        ):
            return True, global_section[name]

        return False, None

    def get_alias(
        self, scope: ScopeKey, kind: str, alias: str
    ) -> Optional[ScopedAliasRecord]:
        ns, key = scope
        aliases_section = self._data.get("aliases", {})
        kind_section = (
            aliases_section.get(kind, {}) if isinstance(aliases_section, dict) else {}
        )
        ns_section = kind_section.get(ns, {}) if isinstance(kind_section, dict) else {}
        key_section = ns_section.get(key, {}) if isinstance(ns_section, dict) else {}
        if not isinstance(key_section, dict) or alias not in key_section:
            return None

        entry = key_section[alias]
        if isinstance(entry, dict):
            raw_meta = entry.get("metadata_json") if isinstance(entry, dict) else None
            if isinstance(raw_meta, str) and raw_meta:
                meta = json.loads(raw_meta)
            elif isinstance(raw_meta, dict):
                meta = dict(raw_meta)
            else:
                meta = {}
            return ScopedAliasRecord(
                id=0,
                scope_id=0,
                kind=kind,
                alias=alias,
                target_id=entry.get("target_id"),
                target_slug=entry.get("target_slug"),
                metadata=meta,
            )
        if isinstance(entry, int):
            return ScopedAliasRecord(
                id=0,
                scope_id=0,
                kind=kind,
                alias=alias,
                target_id=entry,
                target_slug=None,
                metadata=None,
            )
        if isinstance(entry, str):
            return ScopedAliasRecord(
                id=0,
                scope_id=0,
                kind=kind,
                alias=alias,
                target_id=None,
                target_slug=entry,
                metadata=None,
            )
        return None


class ScopeResolver:
    """Cycle-safe scope chain expander and SQLite-first value resolver."""

    def __init__(
        self,
        *,
        link_provider: Optional[LinkProvider] = None,
        toml_overlay: Optional[ReadOnlyTomlOverlay] = None,
    ) -> None:
        self._link_provider = link_provider
        self._toml_overlay = toml_overlay or ReadOnlyTomlOverlay()

    async def expand_scopes(
        self,
        seed_scopes: Iterable[ScopeKey],
        *,
        follow_links: bool = True,
        max_depth: Optional[int] = None,
    ) -> list[ScopeKey]:
        """Return a deterministic, cycle-free scope list from seed scopes."""
        visited: set[ScopeKey] = set()
        ordered: list[ScopeKey] = []

        async def _visit(scope: ScopeKey, depth: int) -> None:
            if scope in visited:
                return
            visited.add(scope)
            ordered.append(scope)

            if not follow_links or self._link_provider is None:
                return
            if max_depth is not None and depth >= max_depth:
                return

            linked = list(await self._link_provider(scope))
            linked.sort(key=lambda item: item[1])
            for target_scope, _priority in linked:
                await _visit(target_scope, depth + 1)

        for seed in seed_scopes:
            await _visit(seed, 0)

        return ordered

    async def resolve_setting(
        self,
        name: str,
        seed_scopes: Iterable[ScopeKey],
        sqlite_lookup: SettingLookup,
        *,
        follow_links: bool = True,
        max_depth: Optional[int] = None,
        default: Any = None,
    ) -> ResolvedValue:
        """Resolve setting across scopes: SQLite first, then TOML overlay."""
        scopes = await self.expand_scopes(
            seed_scopes,
            follow_links=follow_links,
            max_depth=max_depth,
        )

        for scope in scopes:
            found, value = await sqlite_lookup(scope, name)
            if found:
                return ResolvedValue(value=value, source="sqlite", scope=scope)

        for scope in scopes:
            found, value = self._toml_overlay.get_setting(scope, name)
            if found:
                return ResolvedValue(value=value, source="toml", scope=scope)

        return ResolvedValue(value=default, source="default", scope=None)

    async def resolve_alias(
        self,
        kind: str,
        alias: str,
        seed_scopes: Iterable[ScopeKey],
        sqlite_lookup: AliasLookup,
        *,
        follow_links: bool = True,
        max_depth: Optional[int] = None,
    ) -> Optional[tuple[ScopedAliasRecord, str, ScopeKey]]:
        """Resolve an alias across scopes: SQLite first, then TOML overlay."""
        scopes = await self.expand_scopes(
            seed_scopes,
            follow_links=follow_links,
            max_depth=max_depth,
        )

        for scope in scopes:
            record = await sqlite_lookup(scope, kind, alias)
            if record is not None:
                return record, "sqlite", scope

        for scope in scopes:
            record = self._toml_overlay.get_alias(scope, kind, alias)
            if record is not None:
                return record, "toml", scope

        return None
