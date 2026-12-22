from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any, Optional

import attrs

from dronefly.core.models.workspace import ScopeKey, ScopedAliasRecord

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
    """Read-only configuration seed/override layer loaded from TOML.

    Built on :func:`dronefly.core.workspace.toml_builder.build_from_toml`
    so the overlay reads exactly the same layout the exporter writes (see
    docs/tasks/workspace-toml-schema.md in the monorepo).
    """

    def __init__(self, bundle: Optional[Any] = None) -> None:
        from dronefly.core.workspace.toml_builder import WorkspaceBundle

        self._bundle: WorkspaceBundle = bundle or WorkspaceBundle()
        self._settings: dict[tuple[ScopeKey, str], Any] = {}
        for st in self._bundle.settings:
            if st.scope_key is not None:
                self._settings.setdefault((st.scope_key, st.name), st.value)
        self._aliases: dict[tuple[ScopeKey, str, str], ScopedAliasRecord] = {}
        for al in self._bundle.aliases:
            if al.scope_key is not None:
                self._aliases.setdefault((al.scope_key, al.kind, al.alias), al)

    @classmethod
    def from_file(cls, path: Path | str) -> "ReadOnlyTomlOverlay":
        file_path = Path(path)
        if not file_path.exists():
            return cls(None)
        from dronefly.core.workspace.toml_builder import build_from_toml

        return cls(build_from_toml(file_path))

    def get_setting(self, scope: ScopeKey, name: str) -> tuple[bool, Any]:
        key = (scope, name)
        if key in self._settings:
            return True, self._settings[key]
        # Fall back to the global workspace scope for workspace-scoped names
        if scope != ("workspace", "global"):
            return self.get_setting(("workspace", "global"), name)
        return False, None

    def get_alias(
        self, scope: ScopeKey, kind: str, alias: str
    ) -> Optional[ScopedAliasRecord]:
        key = (scope, kind, alias)
        if key in self._aliases:
            return self._aliases[key]
        if scope != ("workspace", "global"):
            return self.get_alias(("workspace", "global"), kind, alias)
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
