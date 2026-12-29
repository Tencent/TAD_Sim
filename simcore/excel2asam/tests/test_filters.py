from __future__ import annotations

import pandas as pd

from excel2asam.config import settings
from excel2asam.generalize.generalizer import ModelFilter, RuleFilter
from excel2asam.utils import SceneFilter


def _base_row(concrete_id: str) -> dict[str, object]:
    return {
        settings.sys.generalized.cols.funcid: "Func1",
        settings.sys.generalized.cols.logicid: "Logic1",
        settings.sys.l0.cols.concreteid: concrete_id,
    }


def test_rule_physical_filters_speed_and_lane_consistency() -> None:
    frame = pd.DataFrame(
        [
            {
                **_base_row("slow"),
                "Ego.Ini.Speed": settings.sys.rule.speed.min / 3.6 - 1.0,
                "Lane.Num": 2,
                "Ego.Rel.Side": 0,
                "Npc1.Rel.Side": 0,
            },
            {
                **_base_row("valid"),
                "Ego.Ini.Speed": 10.0,
                "Lane.Num": 1,
                "Ego.Rel.Side": 0,
                "Npc1.Rel.Side": 0,
            },
            {
                **_base_row("invalid-sides"),
                "Ego.Ini.Speed": 10.0,
                "Lane.Num": 2,
                "Ego.Rel.Side": -1,
                "Npc1.Rel.Side": 1,
            },
        ]
    )
    scene_filter = SceneFilter()

    result = RuleFilter(frame, scene_filter).process()

    assert result[settings.sys.l0.cols.concreteid].tolist() == ["valid"]
    reasons = dict(
        zip(
            scene_filter.invalids[settings.sys.l0.cols.concreteid],
            scene_filter.invalids[settings.sys.l0.cols.reason],
        )
    )
    assert set(reasons) == {"slow", "invalid-sides"}
    assert "速度" in reasons["slow"]
    assert "车道" in reasons["invalid-sides"]


def test_model_filter_keeps_deterministic_cluster_samples() -> None:
    rows = []
    for index in range(10):
        rows.append(
            {
                **_base_row(f"Concrete{index}"),
                "AllnumNpc": 0,
                "Ego.AllnumDyn": 0,
                "Ego.Phy.Model": "suv",
                "Ego.Ini.Speed": 10,
                "Ego.Dyn1.Action1.Type": "none",
                "Ego.Dyn1.Trigger.Type": "none",
                "Ego.Dyn1.Trigger.Value": 0,
                "Road.Type": "motorway",
                "Road.Curve": 0,
                "Road.Direction": "same",
                "Road.Speedlimit": 80,
                "Junction.Num": 0,
                "Junction.Type": "none",
                "Lane.Edge": 0,
                "Lane.Num": 2,
                "Lane.Type": "driving",
                "Lane.Width": 3.5,
                "Trafficlight.Cycle": 30,
                "Env.Time": "12",
                "Env.Weather": "sunny",
            }
        )
    frame = pd.DataFrame(rows)

    result = ModelFilter(frame, SceneFilter()).process()
    repeated = ModelFilter(frame.copy(), SceneFilter()).process()

    assert result[settings.sys.l0.cols.concreteid].tolist() == ["Concrete0", "Concrete9"]
    assert repeated[settings.sys.l0.cols.concreteid].tolist() == result[settings.sys.l0.cols.concreteid].tolist()


def test_model_filter_accepts_empty_input() -> None:
    assert ModelFilter(pd.DataFrame(), SceneFilter()).process().empty


def test_scene_filter_can_count_invalids_without_storing_rows() -> None:
    scene_filter = SceneFilter(store_invalids=False)
    frame = pd.DataFrame(
        [
            _base_row("keep"),
            _base_row("drop"),
        ]
    )

    result = scene_filter.process(
        df=frame,
        keep_cond=pd.Series([True, False]),
        reason="not allowed",
        assessment="test",
    )

    assert result[settings.sys.l0.cols.concreteid].tolist() == ["keep"]
    assert scene_filter.invalids.empty
    assert scene_filter.invalid_count == 1


def test_rule_physical_handles_missing_side_values() -> None:
    frame = pd.DataFrame(
        [
            {
                **_base_row("Concrete1"),
                "Ego.Ini.Speed": 10.0,
                "Lane.Num": 2,
                "Ego.Rel.Side": None,
                "Npc1.Rel.Side": 0,
            }
        ]
    )

    result = RuleFilter(frame, SceneFilter()).process()

    assert result[settings.sys.l0.cols.concreteid].tolist() == ["Concrete1"]
