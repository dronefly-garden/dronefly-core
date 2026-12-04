# pylint: disable=missing-function-docstring
"""Tests for shared user-reference parsing."""

import pytest

from dronefly.core.query.user import (
    normalize_user_ref,
    parse_user_reference,
    UserReference,
)


@pytest.mark.parametrize(
    "raw_ref,expected",
    [
        (None, None),
        ("", None),
        ("   ", None),
        (1, "#1"),
        ("1", "#1"),
        ("#1", "#1"),
        (" #2 ", "#2"),
    ],
)
def test_normalize_user_ref(raw_ref, expected):
    assert normalize_user_ref(raw_ref) == expected


@pytest.mark.parametrize("value", [None, "", "   ", "me", "ME", " Me "])
def test_parse_me_aliases(value):
    reference = parse_user_reference(value)
    assert reference.is_me is True
    assert reference.local_ref is None
    assert reference.match_value == "me"
    assert reference.resolver_value is None


@pytest.mark.parametrize(
    "default_user_ref,expected",
    [(None, None), (1, "#1"), ("#2", "#2"), (" 3 ", "#3")],
)
def test_parse_me_uses_default_user_ref(default_user_ref, expected):
    reference = parse_user_reference("me", default_user_ref=default_user_ref)
    assert reference.is_me is True
    assert reference.local_ref == expected


def test_parse_empty_input_uses_default_user_ref():
    reference = parse_user_reference("", default_user_ref=1)
    assert reference.is_me is True
    assert reference.local_ref == "#1"
    assert reference.match_value == "me"
    assert reference.resolver_value is None


def test_parse_local_user_ref():
    reference = parse_user_reference("#3")
    assert reference.is_me is False
    assert reference.local_ref == "#3"
    assert reference.match_value == "#3"
    assert reference.resolver_value == "#3"


@pytest.mark.parametrize("value,raw", [("ben", "ben"), ("123", "123"), (42, "42")])
def test_parse_inat_login_or_id(value, raw):
    reference = parse_user_reference(value, default_user_ref=1)
    assert reference.is_me is False
    assert reference.local_ref is None
    assert reference.raw == raw
    assert reference.match_value == raw
    assert reference.resolver_value == raw


def test_parse_strips_surrounding_whitespace():
    reference = parse_user_reference("  ben  ")
    assert reference.raw == "ben"
    assert reference.match_value == "ben"


def test_default_reference_is_empty():
    reference = UserReference()
    assert reference.raw == ""
    assert reference.is_me is False
    assert reference.local_ref is None
    assert reference.match_value == ""
    assert reference.resolver_value == ""
