# pylint: disable=missing-function-docstring
"""Tests for UserFormatter master badge rendering."""

from types import SimpleNamespace

import pytest

from pyinaturalist.models import User

from dronefly.core.formatters.generic import (
    DEFAULT_MASTER_PROJECT_EMOJI,
    UserFormatter,
    format_user_link,
    format_user_name,
)
from dronefly.core.models.stats import ProjectUserStats, StatCount, UserProfile


@pytest.fixture
def user():
    return User(id=123, login="tester", name="Test User")


@pytest.fixture
def ever_stats():
    return ProjectUserStats(
        project_id=0,
        project=None,
        main=True,
        abbrev="ever",
        emoji=None,
        obs=StatCount(count=5),
        spp=StatCount(count=3),
        taxa=StatCount(count=3),
    )


def test_format_user_name_escapes_markdown_by_default():
    user = User(id=123, login="john_doe", name="John_Doe")
    assert format_user_name(user) == "John\\_Doe (john\\_doe)"


def test_format_user_name_without_escapes_is_plain_text():
    user = User(id=123, login="john_doe", name="John_Doe")
    assert format_user_name(user, with_escapes=False) == "John_Doe (john_doe)"


def test_format_user_name_plain_login_only_without_escapes():
    user = User(id=123, login="john_doe")
    assert format_user_name(user, with_escapes=False) == "john_doe"


def test_format_user_link_uses_plain_link_text():
    user = User(id=123, login="john_doe", name="John Doe")
    assert (
        format_user_link(user)
        == "[John Doe (john_doe)](https://www.inaturalist.org/people/john_doe)"
    )


def project_stats(project):
    return ProjectUserStats(
        project_id=5,
        project=project,
        main=True,
        abbrev=None,
        emoji=None,
        obs=StatCount(count=5),
        spp=StatCount(count=3),
        taxa=StatCount(count=3),
    )


def test_project_stats_line_links_plain_project_title(user):
    project = SimpleNamespace(
        title="BCN_Herps", url="https://www.inaturalist.org/projects/5"
    )
    profile = make_profile(user, [project_stats(project)], is_member=False)
    description = UserFormatter(profile).format_description()
    assert "[BCN_Herps](https://www.inaturalist.org/projects/5)" in description
    assert "\\" not in description


def test_project_stats_line_escapes_unlinked_project_title(user):
    project = SimpleNamespace(title="BCN_Herps", url=None)
    profile = make_profile(user, [project_stats(project)], is_member=False)
    description = UserFormatter(profile).format_description()
    assert "BCN\\_Herps" in description


def make_profile(user, project_stats, is_member, **badge_kwargs):
    return UserProfile(
        user=user,
        identifications_count=10,
        annotations_count=2,
        project_stats=project_stats,
        is_member=is_member,
        **badge_kwargs,
    )


def test_title_badge_for_member_with_ever_project(user, ever_stats):
    profile = make_profile(user, [ever_stats], is_member=True)
    formatter = UserFormatter(profile)
    assert (
        formatter.format_title()
        == f"{format_user_name(user)} {DEFAULT_MASTER_PROJECT_EMOJI}"
    )


def test_title_badge_uses_configured_ever_emoji(user, ever_stats):
    ever_stats.emoji = ":star:"
    profile = make_profile(user, [ever_stats], is_member=True)
    formatter = UserFormatter(profile)
    title = formatter.format_title()
    assert title == f"{format_user_name(user)} :star:"
    assert DEFAULT_MASTER_PROJECT_EMOJI not in title


def test_title_badge_defaults_without_ever_project(user):
    profile = make_profile(user, [], is_member=True)
    formatter = UserFormatter(profile)
    assert (
        formatter.format_title()
        == f"{format_user_name(user)} {DEFAULT_MASTER_PROJECT_EMOJI}"
    )


def test_title_has_no_badge_for_non_member(user, ever_stats):
    profile = make_profile(user, [ever_stats], is_member=False)
    formatter = UserFormatter(profile)
    assert formatter.format_title() == format_user_name(user)


def test_badge_uses_member_event_abbrev(user, ever_stats) -> None:
    """The badge emoji comes from the configured member_event, not 'ever'."""
    blitz_stats = ProjectUserStats(
        project_id=29487,
        project=None,
        main=True,
        abbrev="blitz",
        emoji=":butterfly:",
        obs=StatCount(count=5),
        spp=StatCount(count=3),
        taxa=StatCount(count=3),
    )
    profile = make_profile(
        user,
        [blitz_stats],
        is_member=True,
        member_event_abbrev="blitz",
        member_event_emoji=":butterfly:",
    )
    formatter = UserFormatter(profile)
    assert formatter.format_title() == f"{format_user_name(user)} :butterfly:"


def test_embed_dict_title_and_description_carry_badge(user, ever_stats) -> None:
    profile = make_profile(user, [ever_stats], is_member=True)
    formatter = UserFormatter(profile, with_link=False)
    embed_dict = formatter.format_embed_dict(description_prefix="<@999> is ")
    assert embed_dict["title"].endswith(DEFAULT_MASTER_PROJECT_EMOJI)
    assert embed_dict["description"].startswith("<@999> is ")
    assert embed_dict["description"].endswith(DEFAULT_MASTER_PROJECT_EMOJI)
    assert embed_dict["description"].count(DEFAULT_MASTER_PROJECT_EMOJI) == 1


def test_embed_dict_without_badge_for_non_member(user, ever_stats):
    profile = make_profile(user, [ever_stats], is_member=False)
    formatter = UserFormatter(profile)
    embed_dict = formatter.format_embed_dict(description_prefix="<@999> is ")
    assert DEFAULT_MASTER_PROJECT_EMOJI not in embed_dict["title"]
    assert DEFAULT_MASTER_PROJECT_EMOJI not in embed_dict["description"]
