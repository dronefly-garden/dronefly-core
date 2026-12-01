import pytest

MINIMAL_WORKSPACE_TOML = """
[places]
ns = 6853

[projects]
ever = 48611

[users.1]
inat_user_id = 585640
inat_place_id = 6853
"""


@pytest.fixture
def minimal_workspace_toml() -> str:
    """Minimal workspace TOML free of dev-only keys like event_projects."""
    return MINIMAL_WORKSPACE_TOML
