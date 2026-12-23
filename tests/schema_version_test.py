"""Schema version guard and workspace DB path resolution."""

from pathlib import Path
import sqlite3

import pytest

from dronefly.core.workspace.db import (
    SCHEMA_VERSION,
    SchemaVersionError,
    initialize_schema,
    workspace_db_path,
)


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return conn


def test_fresh_db_starts_at_current_version() -> None:
    conn = _connect()
    try:
        assert initialize_schema(conn) == SCHEMA_VERSION
    finally:
        conn.close()


def test_newer_schema_is_refused() -> None:
    """An older build must not touch a database written by a newer one."""
    conn = _connect()
    try:
        initialize_schema(conn)
        conn.execute("UPDATE schema_meta SET schema_version = ?", (SCHEMA_VERSION + 1,))
        conn.commit()
        with pytest.raises(SchemaVersionError, match="upgrade dronefly-core"):
            initialize_schema(conn)
    finally:
        conn.close()


def test_workspace_db_path_is_per_data_dir(tmp_path: Path) -> None:
    """Each bot instance gets its own DB file inside its own data dir."""
    first = workspace_db_path(tmp_path / "Dronefly")
    second = workspace_db_path(tmp_path / "Dumbo")
    assert first == tmp_path / "Dronefly" / "workspace.db"
    assert first != second
