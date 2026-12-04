# pylint: disable=missing-class-docstring disable=no-self-use disable=missing-function-docstring
import pytest

from dronefly.core.models import Workspace, load_workspace


@pytest.fixture
def test_places():
    return {"ns": 6853}


@pytest.fixture
def test_projects():
    return {"ever": 48611}


@pytest.fixture
def test_event_projects():
    return {
        "ever": {"main": True, "project_id": 48611},
        "2026": {"main": True, "project_id": 226845},
        "2025": {"project_id": 226845},
    }


@pytest.fixture
def test_users(test_places):
    return {
        "1": {
            "inat_user_id": 545640,
            "inat_place_id": test_places["ns"],
            "is_member": True,
        },
        "2": {"inat_user_id": 555472, "inat_place_id": 6712},
    }


@pytest.fixture
def test_config():
    return """[places]
ns = 6853

[projects]
ever = 48611

[event_projects.ever]
main = true
project_id = 48611

[event_projects.2026]
main = true
project_id = 226845

[event_projects.2025]
project_id = 226845

[users.1]
inat_user_id = 545640
inat_place_id = 6853
is_member = true

[users.2]
inat_user_id = 555472
inat_place_id = 6712
"""


class TestModels:
    def test_empty_config(self):
        workspace = Workspace()
        assert workspace.places == {}
        assert workspace.projects == {}
        assert workspace.event_projects == {}
        assert workspace.users == {}

    @pytest.mark.asyncio(loop_scope="session")
    async def test_config(
        self, test_projects, test_places, test_event_projects, test_users
    ):
        workspace = Workspace(
            projects=test_projects,
            places=test_places,
            event_projects=test_event_projects,
            users=test_users,
        )
        assert await workspace.inat_place_id("ns") == test_places["ns"]
        assert await workspace.inat_place_id("xyz") is None
        assert await workspace.inat_project_id("ever") == test_projects["ever"]
        assert await workspace.inat_project_id("xyz") is None
        assert await workspace.get_event_projects() == test_event_projects
        assert await workspace.user(1) == test_users["1"]
        assert await workspace.user("#1") == test_users["1"]
        assert await workspace.inat_user_id(1) == test_users["1"]["inat_user_id"]
        assert await workspace.inat_user_id("#1") == test_users["1"]["inat_user_id"]
        assert await workspace.is_member(1) is True
        assert await workspace.is_member("#2") is False
        assert await workspace.is_member(999) is False

    @pytest.mark.asyncio(loop_scope="session")
    async def test_load_config(
        self, test_projects, test_places, test_event_projects, test_users, test_config
    ):
        workspace = load_workspace(test_config)
        assert await workspace.inat_place_id("ns") == test_places["ns"]
        assert await workspace.inat_place_id("xyz") is None
        assert await workspace.inat_project_id("ever") == test_projects["ever"]
        assert await workspace.inat_project_id("xyz") is None
        assert await workspace.get_event_projects() == test_event_projects
        assert await workspace.user(1) == test_users["1"]
        assert await workspace.inat_user_id(1) == test_users["1"]["inat_user_id"]
        assert await workspace.is_member("1") is True
        assert await workspace.is_member("2") is False

    @pytest.mark.asyncio(loop_scope="session")
    async def test_discord_aliases(self, test_places, test_users):
        class FakeDiscordUser:
            def __init__(self, id):  # pylint: disable=redefined-builtin
                self.id = id

        workspace = Workspace(places=test_places, users=test_users)
        expected_user_id = test_users["1"]["inat_user_id"]
        assert await workspace.user_id(1) == expected_user_id
        assert await workspace.user_id("#1") == expected_user_id
        assert await workspace.user_id(FakeDiscordUser(1)) == expected_user_id
        assert await workspace.user_id(999) is None
        assert await workspace.place_id("home", FakeDiscordUser(1)) == test_places["ns"]
        assert await workspace.place_id("home") is None
        assert await workspace.place_id("ns") == test_places["ns"]

    @pytest.mark.asyncio(loop_scope="session")
    async def test_parent_fallback(self, test_event_projects, test_users):
        parent = Workspace(
            event_projects=test_event_projects,
            users=test_users,
        )
        child = Workspace(parent=parent)
        assert await child.get_event_projects() == test_event_projects
        assert await child.user("#1") == test_users["1"]
        assert await child.is_member("#1") is True
        assert await child.is_member("#2") is False
