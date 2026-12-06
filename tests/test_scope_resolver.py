from __future__ import annotations

from pathlib import Path
import pytest

from dronefly.core.controllers.scope_resolver import ReadOnlyTomlOverlay, ScopeResolver
from dronefly.core.controllers.workspace_controller import WorkspaceController
from dronefly.core.models.workspace_db import connect_sqlite, initialize_schema


@pytest.mark.asyncio
async def test_expand_scopes_handles_cycles_and_priority(
    tmp_path: Path,
) -> None:
    conn = connect_sqlite(":memory:")
    initialize_schema(conn)
    ctrl = WorkspaceController(conn)

    try:
        a = ("discord.channel", "1")
        b = ("discord.guild", "2")
        c = ("global", "root")

        await ctrl.link_scopes(a, b, priority=20)
        await ctrl.link_scopes(a, c, priority=10)
        await ctrl.link_scopes(b, a, priority=1)  # cycle back to a

        resolver = ScopeResolver(
            link_provider=ctrl.get_linked_scope_keys,
            toml_overlay=ReadOnlyTomlOverlay.from_file(tmp_path / "missing.toml"),
        )
        expanded = await resolver.expand_scopes([a])
        assert expanded == [a, c, b]
    finally:
        ctrl.close()


@pytest.mark.asyncio
async def test_sqlite_overrides_read_only_toml_and_falls_back_to_default(
    tmp_path: Path,
) -> None:
    toml_path = tmp_path / "config.toml"
    toml_path.write_text(
        """
[scopes."discord.guild"."10"]
lang = "fr"
per_page = 20

[aliases.place."discord.guild"."10".blufftrail]
target_id = 888
""",
        encoding="utf-8",
    )

    conn = connect_sqlite(":memory:")
    initialize_schema(conn)
    ctrl = WorkspaceController(conn)

    try:
        guild = ("discord.guild", "10")
        await ctrl.set_setting(guild, "lang", "en")

        resolver = ScopeResolver(
            link_provider=ctrl.get_linked_scope_keys,
            toml_overlay=ReadOnlyTomlOverlay.from_file(toml_path),
        )

        lang_res = await resolver.resolve_setting("lang", [guild], ctrl.get_setting)
        assert lang_res.value == "en"
        assert lang_res.source == "sqlite"

        page_res = await resolver.resolve_setting("per_page", [guild], ctrl.get_setting)
        assert page_res.value == 20
        assert page_res.source == "toml"

        default_res = await resolver.resolve_setting(
            "missing_key",
            [guild],
            ctrl.get_setting,
            default="fallback",
        )
        assert default_res.value == "fallback"
        assert default_res.source == "default"

        alias_res = await resolver.resolve_alias(
            "place", "blufftrail", [guild], ctrl.get_alias
        )
        assert alias_res is not None
        rec, src, _ = alias_res
        assert rec.target_id == 888
        assert src == "toml"
    finally:
        ctrl.close()
