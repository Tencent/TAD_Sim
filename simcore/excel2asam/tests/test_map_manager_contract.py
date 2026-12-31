from __future__ import annotations

from pathlib import Path

import pytest

import excel2asam.exceptions as exp
from excel2asam.map.map_manager import MapManager


def test_missing_map_file_fails_when_map_manager_is_created(tmp_path: Path) -> None:
    with pytest.raises(exp.MapConfigError, match="missing.xodr"):
        MapManager(tmp_path / "missing.xodr")


def test_relative_waypoint_error_is_recorded_and_not_silent() -> None:
    manager = object.__new__(MapManager)
    manager.hadmap = None
    manager.errors = []

    class BrokenWaypoint:
        position = "broken"

        def next(self, *args, **kwargs):
            raise RuntimeError("no route")

    result = manager.cal_rel_wpt(BrokenWaypoint(), 0, 10.0, 0.0, 0.0)

    assert result == []
    assert manager.errors
    assert "no route" in str(manager.errors[0])
