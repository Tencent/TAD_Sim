from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

import excel2asam.exceptions as exp
from excel2asam.config import settings
from excel2asam.formater import Formater, _Define, _LogicFormater
from excel2asam.parser import Parser
from excel2asam.utils import SceneFilter

TESTDATA = Path(__file__).resolve().parent / "testdata"


def _new_formater() -> Formater:
    formater = Formater.__new__(Formater)
    formater.scene_filter = SceneFilter()
    return formater


def test_translate_character_normalizes_chinese_punctuation() -> None:
    source = pd.Series([" a，b：c；【d】 "])

    result = source.replace(to_replace=_Define.translate_character(), regex=True).iloc[0]

    assert result == "a,b:c;[d]"


def test_format_param_builds_lane_routes_for_each_map() -> None:
    formater = _new_formater()
    segments = [list(translate.values())[0] for translate in _Define.translate_hadmapid()]
    param_name = settings.sys.link_symbol.join(segments)
    frame = pd.DataFrame(
        {
            settings.sys.map.real.param.name: [param_name],
            settings.sys.map.real.param.routes: ["1,2,0,3;1,2,0,4"],
            settings.sys.map.real.param.mapfile: ["demo.xodr"],
        }
    )

    result = formater._format_param(frame)

    routes = result["demo.xodr"]
    route = next(iter(routes.values()))
    assert len(route) == 2
    assert [(position.lane.road_id, position.lane.lane_id, position.lane.s) for position in route] == [
        (1, 2, 3.0),
        (1, 2, 4.0),
    ]


def test_format_settings_user_builds_nested_overrides() -> None:
    formater = _new_formater()
    col1 = settings.sys.l0.settings_user.col1
    col2 = settings.sys.l0.settings_user.col2
    value = settings.sys.l0.settings_user.value
    frame = pd.DataFrame(
        {
            col1: ["sys.naming", "sys.map.virtual"],
            col2: ["", "start_road_id"],
            value: ["numerical", "7"],
        }
    )

    result = formater._format_settings_user(frame)

    assert result == {"sys": {"naming": "numerical", "map": {"virtual": {"start_road_id": 7}}}}


def test_format_define_rejects_missing_required_columns() -> None:
    formater = _new_formater()
    frame = pd.DataFrame({settings.sys.testcase.cols.name: ["task"]})

    with pytest.raises(exp.ColumnsDefineNotFoundError):
        formater._format_define(frame)


def test_format_define_filters_duplicate_task_names_and_records_reason() -> None:
    formater = _new_formater()
    task_col = settings.sys.testcase.cols.name
    frame = pd.DataFrame(
        {
            settings.sys.generalized.cols.funcid: ["Func1", "Func1"],
            settings.sys.generalized.cols.logicid: ["Logic1", "Logic2"],
            settings.sys.l0.cols.concreteid: ["Concrete1", "Concrete2"],
            task_col: ["task", "task"],
        }
    )

    result = formater._format_define(frame)

    assert result[settings.sys.l0.cols.concreteid].tolist() == ["Concrete1"]
    assert formater.scene_filter.invalids[settings.sys.l0.cols.concreteid].tolist() == ["Concrete2"]
    assert "duplicated" in formater.scene_filter.invalids[settings.sys.l0.cols.reason].iloc[0]


def test_logic_formater_splits_parameters_triggers_and_actions() -> None:
    pathfile = next(TESTDATA.glob("*有标签*.xlsx"))
    parser = Parser("excel", str(pathfile), True)
    formater = Formater(parser.define, parser.param, parser.settings_user, parser.classify_user, SceneFilter())

    logic = formater.logic(formater.filter_task_generalized())

    assert not logic.empty
    assert {
        "Ego.Ini.Speed",
        "Ego.Ini.Speed.Unit",
        "Ego.Ini.Speed.One2one",
        "Ego.Ini.Latoffset",
        "Npc1.Dyn1.Action1.Type",
        "Npc1.Dyn1.Trigger.Value",
    }.issubset(logic.columns)
    assert isinstance(logic["Ego.Ini.Speed"].iloc[0], list)
    assert logic[settings.sys.l0.cols.concreteid].is_unique


def test_translate_does_not_rewrite_canonical_values() -> None:
    formater = _LogicFormater.__new__(_LogicFormater)
    formater.scenes = pd.DataFrame(
        {
            "Road.Direction": ["opposite"],
            "Ego.Ini.Speed.Unit": ["Kmphps"],
        }
    )

    formater.handle_translate()

    assert formater.scenes["Road.Direction"].tolist() == ["opposite"]
    assert formater.scenes["Ego.Ini.Speed.Unit"].tolist() == ["Kmphps"]
