from __future__ import annotations

import json

import pytest

from app import user_settings


def _sample():
    return {
        "groups": [{"id": "default", "name": "收藏"}, {"id": "g-ai", "name": "AI"}],
        "assignments": {"NVDAUSDT.PERP": "g-ai"},
        "collapsed": ["all:sub:AI:芯片"],
        "pinned": ["BTCUSDT.PERP"],
        "groupView": True,
    }


def test_groups_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setattr(user_settings, "data_dir", lambda: tmp_path)
    assert user_settings.load() is None
    saved = user_settings.save(_sample())
    assert saved["groups"][1]["name"] == "AI"
    loaded = user_settings.load()
    assert loaded == saved
    assert json.loads((tmp_path / "ui-groups.json").read_text())["assignments"]["NVDAUSDT.PERP"] == "g-ai"


def test_groups_validation_rejects_bad_shapes(tmp_path, monkeypatch):
    monkeypatch.setattr(user_settings, "data_dir", lambda: tmp_path)
    with pytest.raises(ValueError):
        user_settings.save({"groups": []})
    with pytest.raises(ValueError):
        user_settings.save({"groups": [{"id": "x"}], "assignments": {}})
    with pytest.raises(ValueError):
        user_settings.save({"groups": [{"id": "default", "name": "收藏"}], "assignments": {"a": 1}})
