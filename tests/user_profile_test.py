# pylint: disable=missing-function-docstring
"""Tests for build_user_profile workspace-scoped membership & stats."""

import pytest

from pyinaturalist.models import User

from dronefly.core.models import Workspace
from dronefly.core.query.stats import build_user_profile


class FakePaginator:
    def __init__(self, count):
        self._count = count

    async def async_count(self):
        return self._count


class FakeObservations:
    def __init__(self, search_count=0, species_count=0):
        self.search_total = search_count
        self.species_total = species_count
        self.search_calls = []
        self.species_calls = []

    def search(self, **kwargs):
        self.search_calls.append(kwargs)
        return FakePaginator(self.search_total)

    async def species_count(self, **kwargs):
        self.species_calls.append(kwargs)
        return self.species_total


class FakeClient:
    def __init__(self, search_count=0, species_count=0):
        self.observations = FakeObservations(search_count, species_count)


@pytest.fixture
def user():
    return User(id=545640, login="tester", name="Test User")


@pytest.fixture
def workspace():
    return Workspace(
        event_projects={"ever": {"project_id": 0, "main": True}},
        users={
            "1": {"inat_user_id": 545640, "is_member": True},
            "2": {"inat_user_id": 555472},
        },
    )


@pytest.mark.asyncio(loop_scope="session")
async def test_is_member_uses_user_ref(user, workspace):
    profile = await build_user_profile(FakeClient(), user, workspace, user_ref="#1")
    assert profile.is_member is True
    assert [stats.abbrev for stats in profile.project_stats] == ["ever"]
    assert profile.project_stats[0].main is True


@pytest.mark.asyncio(loop_scope="session")
async def test_is_member_false_for_non_member_user_ref(user, workspace):
    profile = await build_user_profile(FakeClient(), user, workspace, user_ref="#2")
    assert profile.is_member is False


@pytest.mark.asyncio(loop_scope="session")
async def test_is_member_false_without_user_ref(user, workspace):
    profile = await build_user_profile(FakeClient(), user, workspace)
    assert profile.is_member is False
    assert [stats.abbrev for stats in profile.project_stats] == ["ever"]


@pytest.mark.asyncio(loop_scope="session")
async def test_stats_counts_populated(user, workspace):
    client = FakeClient(search_count=12, species_count=7)
    profile = await build_user_profile(client, user, workspace, user_ref="#1")
    stats = profile.project_stats[0]
    assert stats.obs.count == 12
    assert stats.spp.count == 7
    assert stats.taxa.count == 7
    assert stats.obs.rank is None
    assert stats.spp.rank is None


@pytest.mark.asyncio(loop_scope="session")
async def test_zero_counts_short_circuit(user, workspace):
    client = FakeClient(search_count=0, species_count=7)
    profile = await build_user_profile(client, user, workspace, user_ref="#1")
    stats = profile.project_stats[0]
    assert stats.obs.count == 0
    assert stats.spp.count == 0
    assert stats.taxa.count == 0
    assert client.observations.species_calls == []
