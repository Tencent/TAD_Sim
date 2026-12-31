from __future__ import annotations

import pandas as pd

from excel2asam.config import settings, use_settings
from excel2asam.generalize.generalizer import GeneralizeAll


def _make_logic_frame(
    *,
    naming: str = "",
    latoffset: list[float] | None = None,
    speed: list[float] | None = None,
    speed_one2one: bool = False,
    speed_unit: float = 1.0,
    rel_long: list[float] | None = None,
    rel_long_one2one: bool = False,
) -> pd.DataFrame:
    hadmap_ids = settings.sys.generalized.colset.hadmapids
    data: dict[str, object] = {
        settings.sys.l0.cols.concreteid: ["base"],
        settings.sys.l0.cols.classify: ["root"],
        settings.sys.generalized.cols.funcid: ["Func1"],
        settings.sys.generalized.cols.logicid: ["Logic1"],
        settings.sys.generalized.cols.label: ["label"],
        settings.sys.generalized.cols.description: ["description"],
        settings.sys.generalized.cols.mask: ["finished"],
        settings.sys.generalized.cols.naming: [naming],
        settings.sys.generalized.cols.mapfile: [""],
        settings.sys.l0.cols.allnum_npc: [1],
        "Env.Time": [int(next(iter(settings.sys.l5.Time.transfer.values())))],
        "Env.Weather": [next(iter(settings.sys.l5.Wether.transfer.values()))],
        "Ego.Ini.Latoffset": [latoffset or [0.0]],
        "Ego.Ini.Speed": [[speed or [10.0]]] if speed_one2one else [speed or [10.0]],
        "Ego.Ini.Speed.Unit": [speed_unit],
        "Npc1.Rel.Long": [[rel_long or [100.0]]] if rel_long_one2one else [rel_long or [100.0]],
    }
    if speed_one2one:
        data["Ego.Ini.Speed.One2one"] = ["&"]
    if rel_long_one2one:
        data["Npc1.Rel.Long.One2one"] = ["&"]
    for column in hadmap_ids:
        data[column] = [1 if column.endswith("Num") else "x"]
    return pd.DataFrame(data)


def test_generalize_expands_cartesian_and_one2one_deterministically() -> None:
    source = _make_logic_frame(
        latoffset=[0.5, -0.5],
        speed=[10.0, 20.0],
        speed_one2one=True,
        speed_unit=2.0,
        rel_long=[100.0, 200.0],
        rel_long_one2one=True,
    )

    with use_settings({"sys": {"naming": "numerical"}}):
        first = GeneralizeAll(source.copy()).process()
        second = GeneralizeAll(source.copy()).process()

    assert [
        (
            row[settings.sys.l0.cols.concreteid],
            row["Ego.Ini.Latoffset"],
            row["Ego.Ini.Speed"],
            row["Npc1.Rel.Long"],
        )
        for _, row in first.iterrows()
    ] == [
        ("base_1", 0.5, 20.0, 100.0),
        ("base_2", 0.5, 40.0, 200.0),
        ("base_3", -0.5, 20.0, 100.0),
        ("base_4", -0.5, 40.0, 200.0),
    ]
    assert "Naming" not in first.columns
    assert "Ego.Ini.Speed.Unit" not in first.columns
    assert "Ego.Ini.Speed.One2one" not in first.columns
    pd.testing.assert_frame_equal(first, second)


def test_generalize_parameter_naming_uses_template_values() -> None:
    source = _make_logic_frame(naming="speed_${EgoIniSpeed}", speed=[30.0])

    with use_settings({"sys": {"naming": "parameter"}}):
        result = GeneralizeAll(source).process()

    assert result[settings.sys.l0.cols.concreteid].tolist() == ["base_speed_30"]


def test_generalize_empty_input_returns_empty_dataframe() -> None:
    result = GeneralizeAll(pd.DataFrame()).process()

    assert result.empty


def _make_multi_row_logic_frame() -> pd.DataFrame:
    rows = []
    for index in range(3):
        frame = _make_logic_frame(
            latoffset=[0.5, -0.5],
            speed=[10.0 + index, 20.0 + index],
            speed_one2one=True,
            rel_long=[100.0 + index, 200.0 + index],
            rel_long_one2one=True,
        )
        row = frame.iloc[0].to_dict()
        row[settings.sys.l0.cols.concreteid] = f"base{index}"
        row[settings.sys.generalized.cols.logicid] = f"Logic{index}"
        rows.append(row)
    return pd.DataFrame(rows)


def test_iter_batches_matches_full_process_with_small_batches() -> None:
    source = _make_multi_row_logic_frame()

    with use_settings({"sys": {"naming": "numerical"}}):
        full = GeneralizeAll(source.copy()).process()
        batches = list(GeneralizeAll(source.copy()).iter_batches(batch_size=3))
        streamed = pd.concat(batches, ignore_index=True)

    assert batches
    assert all(0 < len(batch) <= 3 for batch in batches)
    pd.testing.assert_frame_equal(
        streamed[full.columns].astype(object),
        full.astype(object),
        check_dtype=False,
    )


def test_estimate_row_count_matches_full_generalization_size() -> None:
    source = _make_multi_row_logic_frame()

    with use_settings({"sys": {"naming": "numerical"}}):
        estimate = GeneralizeAll(source.copy()).estimate_row_count()
        full = GeneralizeAll(source.copy()).process()

    assert estimate == len(full) == 12


def test_iter_batches_empty_input_yields_no_batches() -> None:
    assert list(GeneralizeAll(pd.DataFrame()).iter_batches(batch_size=10)) == []


def test_iter_batches_parameter_naming_matches_full_across_batches() -> None:
    source = _make_multi_row_logic_frame()
    source[settings.sys.generalized.cols.naming] = "speed_${EgoIniSpeed}"

    with use_settings({"sys": {"naming": "parameter"}}):
        full = GeneralizeAll(source.copy()).process()
        streamed = pd.concat(
            GeneralizeAll(source.copy()).iter_batches(batch_size=3),
            ignore_index=True,
        )

    pd.testing.assert_frame_equal(
        streamed[full.columns].astype(object),
        full.astype(object),
        check_dtype=False,
    )
