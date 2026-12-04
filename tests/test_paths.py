from __future__ import annotations

import json

from app import paths


def test_portable_dir_requires_marker_and_watchlist(tmp_path, monkeypatch):
    monkeypatch.delenv("FINPULSE_DATA_DIR", raising=False)
    monkeypatch.delenv("TBOARD_DATA_DIR", raising=False)
    monkeypatch.setenv("FINPULSE_PORTABLE_DIR", str(tmp_path))
    assert paths.portable_root() is None
    (tmp_path / "portable.json").write_text("{}", encoding="utf-8")
    assert paths.portable_root() is None
    (tmp_path / "watchlist.json").write_text(json.dumps({"order": []}), encoding="utf-8")
    assert paths.portable_root() == tmp_path
    assert paths.data_dir() == tmp_path


def test_portable_dir_missing_falls_back_local(tmp_path, monkeypatch):
    monkeypatch.delenv("FINPULSE_DATA_DIR", raising=False)
    monkeypatch.delenv("TBOARD_DATA_DIR", raising=False)
    monkeypatch.setenv("FINPULSE_PORTABLE_DIR", str(tmp_path / "missing"))
    assert paths.data_dir() != tmp_path / "missing"
