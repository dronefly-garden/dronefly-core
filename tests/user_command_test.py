"""Tests for the user command using an offline fake iNat client."""

# pylint: disable=missing-function-docstring,redefined-outer-name
import asyncio

import pytest
import pytest_asyncio
from pyinaturalist.models import User

from dronefly.core.commands.cli import CLICommands
from dronefly.core.commands.constants import Format
from dronefly.core.formatters.generic import DEFAULT_MASTER_PROJECT_EMOJI
from dronefly.core.models import Context, Workspace
from dronefly.core.models.user import User as DroneflyUser

from tests.conftest import FakeClient, FakeINatClient


@pytest.fixture
def inat_user():
    return User(id=545640, login="tester", name="Test User")


@pytest.fixture
def workspace():
    return Workspace(
        event_projects={"ever": {"project_id": 0, "main": True}},
        users={"1": {"inat_user_id": 545640, "is_member": True}},
        default_user=1,
    )


@pytest.fixture
def ctx(workspace):
    return Context(author=DroneflyUser(id=1, inat_user_id=545640), workspace=workspace)


@pytest_asyncio.fixture(loop_scope="session")
async def cmd(workspace, inat_user):
    loop = asyncio.get_running_loop()
    commands = CLICommands(loop=loop, format=Format.markdown, workspace=workspace)
    commands.inat_client = FakeINatClient(
        FakeClient(inat_user, search_count=12, species_count=7)
    )
    return commands


@pytest.mark.asyncio(loop_scope="session")
async def test_user_me_includes_member_badge(cmd, ctx):
    response = await cmd.user(ctx, "me")
    assert response.splitlines()[0].endswith(DEFAULT_MASTER_PROJECT_EMOJI)
    assert "tester" in response


@pytest.mark.asyncio(loop_scope="session")
async def test_user_empty_input_behaves_like_me(cmd, ctx):
    response = await cmd.user(ctx, "")
    assert response.splitlines()[0].endswith(DEFAULT_MASTER_PROJECT_EMOJI)


@pytest.mark.asyncio(loop_scope="session")
async def test_user_local_ref_includes_member_badge(cmd, ctx):
    response = await cmd.user(ctx, "#1")
    assert response.splitlines()[0].endswith(DEFAULT_MASTER_PROJECT_EMOJI)


@pytest.mark.asyncio(loop_scope="session")
async def test_user_inat_login_has_no_member_badge(cmd, ctx):
    response = await cmd.user(ctx, "tester")
    assert DEFAULT_MASTER_PROJECT_EMOJI not in response
    assert "tester" in response
