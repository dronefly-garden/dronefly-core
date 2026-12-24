"""Red INatCog settings.json parsing: unconfigured vs. malformed files."""

import json

import pytest

from dronefly.core.workspace.red_json_importer import build_from_red_settings_json


def _write(tmp_path, content: str):
    path = tmp_path / "settings.json"
    path.write_text(content, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    "raw",
    [
        {},  # what Red writes for a cog that has never stored anything
        {"1607": {}},  # identifier key present, nothing under it
    ],
)
def test_unconfigured_settings_json_yields_empty_bundle(tmp_path, raw):
    bundle = build_from_red_settings_json(_write(tmp_path, json.dumps(raw)))

    assert bundle.scopes == []
    assert bundle.links == []
    assert bundle.settings == []
    assert bundle.aliases == []
    assert bundle.profiles == []
    assert bundle.memberships == []


def test_unrecognized_content_still_raises(tmp_path):
    path = _write(tmp_path, json.dumps({"foo": 1}))

    with pytest.raises(ValueError, match="sections"):
        build_from_red_settings_json(path)


def test_unrecognized_nested_content_still_raises(tmp_path):
    path = _write(tmp_path, json.dumps({"1607": {"NOPE": {"1": {"a": 1}}}}))

    with pytest.raises(ValueError, match="sections"):
        build_from_red_settings_json(path)


def test_malformed_json_still_raises(tmp_path):
    path = _write(tmp_path, "{not json")

    with pytest.raises(json.JSONDecodeError):
        build_from_red_settings_json(path)


def test_non_object_top_level_still_raises(tmp_path):
    path = _write(tmp_path, "[]")

    with pytest.raises(ValueError, match="top-level JSON object"):
        build_from_red_settings_json(path)
