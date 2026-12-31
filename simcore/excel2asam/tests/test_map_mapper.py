from __future__ import annotations

from pathlib import Path

import pandas as pd

from excel2asam.config import settings
from excel2asam.formater import Formater
from excel2asam.generalize.generalizer import GeneralizeAll
from excel2asam.map.map_manager import MapManager
from excel2asam.map.mapper import RealMapper, VirtualMapper
from excel2asam.parser import Parser
from excel2asam.utils import SceneFilter

TESTDATA = Path(__file__).resolve().parent / "testdata"


def _virtual_scene_frame() -> pd.DataFrame:
    road_type = list(settings.sys.l1.RoadType.enum.values())[0]
    return pd.DataFrame(
        {
            settings.sys.generalized.cols.funcid: ["Func1", "Func1"],
            settings.sys.generalized.cols.logicid: ["Logic1", "Logic2"],
            settings.sys.l0.cols.concreteid: ["Concrete1", "Concrete2"],
            settings.sys.l0.cols.allnum_npc: [0, 0],
            "Ego.Phy.Model": ["suv", "suv"],
            "Ego.Ini.Route": [0, 0],
            "Ego.Ini.Latoffset": [0.0, 0.0],
            "Ego.Ini.Heading": [0.0, 0.0],
            "Road.Type": [road_type, road_type],
            "Road.Curve": [0.0, 0.0],
            "Junction.Num": [0, 0],
            "Lane.Num": [2, 2],
            settings.sys.l0.cols.route_param: ["base", "other"],
        },
        index=[10, 20],
    )


def test_virtual_mapper_accepts_nonzero_index_and_matches_single_row_batches() -> None:
    frame = _virtual_scene_frame()

    whole = VirtualMapper(frame.copy()).process()
    per_row = pd.concat(
        [VirtualMapper(frame.iloc[[index]].reset_index(drop=True)).process() for index in range(len(frame))],
        ignore_index=True,
    )

    for column in (
        settings.sys.l0.cols.concreteid,
        settings.sys.l0.cols.mapfile,
        settings.sys.l0.cols.total_length,
    ):
        assert whole[column].tolist() == per_row[column].tolist()
    assert [
        [waypoint.position for waypoint in row] for row in whole["Ego.Ini.Wpts"].tolist()
    ] == [
        [waypoint.position for waypoint in row] for row in per_row["Ego.Ini.Wpts"].tolist()
    ]
    assert whole[settings.sys.l0.cols.mapfile].tolist() == ["base.xodr", "other.xodr"]
    assert settings.sys.l0.cols.route_param not in whole.columns


def test_real_mapper_uses_map_manager_and_returns_end_to_end_waypoints() -> None:
    pathfile = next(TESTDATA.glob("*真实地图*.xlsm"))
    parser = Parser("excel", str(pathfile), False)
    formater = Formater(parser.define, parser.param, parser.settings_user, parser.classify_user, SceneFilter())
    concrete = GeneralizeAll(formater.logic(formater.filter_task_generalized())).process()
    mapfile, param = next(iter(formater.param_dict.items()))

    with MapManager(TESTDATA / "maps" / mapfile) as manager:
        result = RealMapper(concrete.copy(), manager, param, SceneFilter()).process()

        assert not result.empty
        assert [len(row) for row in result["Ego.Ini.Wpts"]] == [2] * len(result)
        assert [len(row) for row in result["Npc1.Ini.Wpts"]] == [1] * len(result)
        assert manager.errors == []


def test_real_mapper_rebinds_waypoints_to_a_new_map_manager() -> None:
    pathfile = next(TESTDATA.glob("*真实地图*.xlsm"))
    parser = Parser("excel", str(pathfile), False)
    formater = Formater(parser.define, parser.param, parser.settings_user, parser.classify_user, SceneFilter())
    concrete = GeneralizeAll(formater.logic(formater.filter_task_generalized())).process()
    mapfile, param = next(iter(formater.param_dict.items()))

    # Run twice against separate map handles; the second pass must not reuse
    # Waypoint capsules bound to the released first MapManager.
    with MapManager(TESTDATA / "maps" / mapfile) as first_manager:
        first = RealMapper(concrete.copy(), first_manager, param, SceneFilter()).process()
    with MapManager(TESTDATA / "maps" / mapfile) as second_manager:
        second = RealMapper(concrete.copy(), second_manager, param, SceneFilter()).process()

    assert not first.empty
    assert not second.empty
    assert [len(row) for row in second["Ego.Ini.Wpts"]] == [2] * len(second)
