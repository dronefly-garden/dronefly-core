from __future__ import annotations

import asyncio
from pathlib import Path

from dronefly.core.models.workspace import LayeredWorkspace, ScopeRecord
from dronefly.core.workspace.db import connect_sqlite, initialize_schema
from dronefly.core.workspace.toml_builder import build_from_toml


def test_member_event_resolution_and_membership(tmp_path: Path) -> None:
    """member_event / is_member resolve through schema v5 membership."""
    toml_path = tmp_path / "workspace.toml"
    toml_path.write_text(
        """
[workspace.1]
_label = "Halifax"
member_event = 1

[workspace.1.event.1]
alias = "ever"
inat_project_id = 29487
main = true
emoji = ["🦆"]

[[workspace.1.event.1.membership]]
member = ["user", 1]
role = "member"
active = true
""",
        encoding="utf-8",
    )
    db_path = tmp_path / "state.db"
    conn = connect_sqlite(str(db_path))
    initialize_schema(conn)
    bundle = build_from_toml(toml_path)
    from dronefly.core.workspace.db import (
        upsert_alias,
        upsert_membership,
        upsert_scope,
        upsert_setting,
    )

    for sc in bundle.scopes:
        upsert_scope(conn, sc)
    # Ensure the user scope referenced by the membership exists
    upsert_scope(conn, ScopeRecord(namespace="user", key="1"))
    for st in bundle.settings:
        if st.scope_key is not None:
            upsert_setting(conn, st)
    for al in bundle.aliases:
        if al.scope_key is not None:
            upsert_alias(conn, al)
    for mem in bundle.memberships:
        if mem.scope_key is not None and mem.member_scope_key is not None:
            upsert_membership(conn, mem)
    conn.close()

    ws = LayeredWorkspace.from_paths(db_path, config_path=toml_path)
    try:
        member_key = asyncio.run(ws.member_event(("workspace", "1")))
        assert member_key == ("event", "1:1")

        abbrev = asyncio.run(ws.member_event_abbrev(("workspace", "1")))
        assert abbrev == "ever"

        settings = asyncio.run(ws.member_event_settings(("workspace", "1")))
        assert settings["inat_project_id"] == 29487
        assert settings["main"] is True
        assert settings["emoji"] == ["🦆"]

        assert asyncio.run(ws.is_member("#1", scope_key=("workspace", "1"))) is True
        assert asyncio.run(ws.is_member("#2", scope_key=("workspace", "1"))) is False

        # Inactive memberships do not count
        asyncio.run(
            ws.upsert_membership(
                ("event", "1:1"), ("user", "1"), role="manager", active=True
            )
        )
        assert asyncio.run(ws.is_member("1", scope_key=("workspace", "1"))) is True
        asyncio.run(
            ws.upsert_membership(
                ("event", "1:1"), ("user", "2"), role="participant", active=False
            )
        )
        assert asyncio.run(ws.is_member("2", scope_key=("workspace", "1"))) is False

        # Resolve-local-user hook maps a Discord id to the local user key
        def resolve_discord(discord_id):
            return ("user", "1") if discord_id == 999 else None

        assert (
            asyncio.run(
                ws.is_member(
                    999,
                    scope_key=("workspace", "1"),
                    resolve_local_user=resolve_discord,
                )
            )
            is True
        )
    finally:
        ws.close()
