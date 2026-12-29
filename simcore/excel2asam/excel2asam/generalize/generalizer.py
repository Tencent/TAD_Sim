#!/usr/bin/env python3
# /*============================================================================
# * \file generalizer.py
# *
# * \author xingboliu <xingboliu@tencent.com>
# * \date 2024-04-10
# * \version 1.0.0
# * \Copyright 2024 Tencent Inc. All rights reserved.
# /*============================================================================
from __future__ import annotations

import itertools
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import reduce
from string import Template

import numpy as np
import pandas as pd
from loguru import logger

from excel2asam.config import settings
from excel2asam.generalize.model_dbscan import ModelDbscan
from excel2asam.generalize.rule_physical import RulePhysical
from excel2asam.generalize.rule_rss import RuleRss
from excel2asam.utils import DtypeConverter, SceneFilter


@dataclass(order=True)
class GeneralizeAll:
    scenes: pd.DataFrame
    _naming_offsets: dict[str, int] = field(default_factory=dict, init=False, repr=False, compare=False)
    _seen_concrete_ids: set[str] = field(default_factory=set, init=False, repr=False, compare=False)
    _track_seen_concrete_ids: bool = field(default=False, init=False, repr=False, compare=False)

    @staticmethod
    def _is_list_like(value: object) -> bool:
        return isinstance(value, (list, tuple, set, np.ndarray, pd.Series, pd.Index))

    def _layout(self) -> tuple[list[str], list[str], list[list[str]]]:
        par_cols = [x for x in self.scenes.columns if "." in x and settings.sys.suffix.unit not in x]
        object_cols = list(self.scenes[par_cols].select_dtypes(include="object").columns)
        suffix_one2one = settings.sys.suffix.one2one
        cols_one2one = [x[: -len(suffix_one2one)] for x in par_cols if suffix_one2one in x]
        group_headers = {
            lvl: [x for x in cols_one2one if any(hd in x for hd in settings.sys[lvl].sub1.header.transfer.values())]
            for lvl in ("l1", "l2", "l4", "l5")
        }
        groups = [cols for cols in group_headers.values() if cols]
        return par_cols, object_cols, groups

    def _estimate_row_count(self, row: pd.Series, object_cols: list[str], groups: list[list[str]]) -> int:
        cartesian_factor = 1
        for column in object_cols:
            value = row[column]
            if self._is_list_like(value):
                cartesian_factor *= max(len(value), 1)

        group_factor = 1
        for columns in groups:
            factors = []
            for column in columns:
                value = row[column]
                if not self._is_list_like(value):
                    continue
                if column in object_cols:
                    if len(value) == 1 and self._is_list_like(value[0]):
                        factors.append(max(len(value[0]), 1))
                else:
                    factors.append(max(len(value), 1))
            if factors:
                group_factor *= max(factors)
        return cartesian_factor * group_factor

    def estimate_row_count(self) -> int:
        if self.scenes.empty:
            return 0
        _, object_cols, groups = self._layout()
        return sum(self._estimate_row_count(row, object_cols, groups) for _, row in self.scenes.iterrows())

    def generalization_by_cartesian_product(self, par_cols: list) -> None:
        def explode_column(df, col):
            return df.explode(col, ignore_index=True)

        logger.opt(lazy=True).info("generalization_by_cartesian_product")

        object_cols = self.scenes[par_cols].select_dtypes(include="object").columns

        # 使用 apply() 函数和 lambda 表达式替换 for 循环
        self.scenes = self.scenes.pipe(lambda df: reduce(explode_column, object_cols, df))

    def generalization_by_one_by_one(self, par_cols: list) -> None:
        logger.opt(lazy=True).info("generalization_by_one_by_one")

        suffix_one2one = settings.sys.suffix.one2one
        if cols_one2one := [x[: -len(suffix_one2one)] for x in par_cols if suffix_one2one in x]:
            headers = {
                lvl: [x for x in cols_one2one if any(hd in x for hd in settings.sys[lvl].sub1.header.transfer.values())]
                for lvl in ["l1", "l2", "l4", "l5"]
            }

            for cols in headers.values():
                if not cols:
                    continue
                logger.opt(lazy=True).debug(f"Deal cloumns: {cols}")

                # # Just for debug
                # self.scenes[cols].to_csv("check_explode.csv", encoding="utf_8_sig", index=True)
                # tmp = self.scenes[cols].map(lambda x: len(x) if isinstance(x, list) else "")
                # tmp["LengthSame"] = tmp.apply(lambda x: all(x == x[0]), axis=1)
                # tmp[["FuncId", "LogicId"]] = self.scenes[["FuncId", "LogicId"]]
                # tmp.to_csv("check_explode_len.csv", encoding="utf_8_sig", index=True)

                self.scenes = self.scenes.explode(cols, ignore_index=True)

            # 删除无用的后缀为 suffix_one2one 的列
            self.scenes.drop(columns=[x for x in self.scenes.columns if suffix_one2one in x], inplace=True)

        self.scenes = DtypeConverter(self.scenes).process().reset_index(drop=True)

    def _set_scenario_name_by_cond(self, cond: pd.Series) -> pd.Series:
        # TODO: 如果Naming列中写的是错误的变量名,则会报错,需要处理

        colset = (
            list(settings.sys.l1.sub1.header.transfer.values())
            + list(settings.sys.l2.sub1.header.transfer.values())
            + list(settings.sys.l4.sub1.header.transfer.values())
            + list(settings.sys.l5.sub1.header.transfer.values())
        )

        # Init naming_cols
        naming_cols = [s for s in self.scenes.columns if any(sub in s for sub in colset)]

        # Concatenating the values of the ConcreteId column and the calculated values of the naming column
        return pd.Series(
            np.where(
                cond,
                # 通过 Template.substitute 替换变量为值
                np.frompyfunc(lambda x, y: Template(x).substitute(y), 2, 1)(
                    self.scenes[settings.sys.generalized.cols.naming].astype(str).to_numpy(),
                    pd.DataFrame(
                        data=self.scenes[naming_cols].to_numpy(),
                        columns=[s.replace(".", "") for s in self.scenes[naming_cols].columns],
                    ).to_dict("records"),
                ),
                # 计算累加值
                self.scenes.groupby(settings.sys.l0.cols.concreteid, observed=True).cumcount().add(1).astype(str),
            )
        )

    def set_scenario_name(self) -> None:
        logger.opt(lazy=True).info("set_scenario_name")

        # 获取 naming mode, 如果配置中不存在则默认使用 parameter 模式
        naming_mode = settings.get("sys.naming", "parameter")

        # 处理 numerical 模式
        if naming_mode == "numerical":
            naming = self.scenes.groupby(settings.sys.l0.cols.concreteid, observed=True).cumcount().add(1).astype(str)
        # 处理 parameter 模式
        else:
            naming = self._set_scenario_name_by_cond(cond=self.scenes[settings.sys.generalized.cols.naming] != "")

        self.scenes[settings.sys.l0.cols.concreteid] = (
            self.scenes[settings.sys.l0.cols.concreteid]
            .str.cat(others=naming, sep=settings.sys.link_symbol)
            .str.replace(r"\+|%", "", regex=True)
        )

        # 处理重复的 ConcreteId
        if not self.scenes[settings.sys.l0.cols.concreteid].is_unique:
            self.scenes.drop_duplicates(subset=settings.sys.l0.cols.concreteid, keep="first", inplace=True)
            logger.opt(lazy=True).info("Name duplicate values, remove duplicate rows, keep only first")

        # 删除无用的后缀为 suffix_one2one 的列
        self.scenes.drop(columns=[settings.sys.generalized.cols.naming], inplace=True)

    def set_route_param(self) -> None:
        logger.opt(lazy=True).info("set_map_param_names")
        # 更改指定列的数据类型
        # self.scenes["Road.Curve"] = self.scenes["Road.Curve"].astype("int32[pyarrow]")
        # self.scenes["Junction.Num"] = self.scenes["Junction.Num"].astype("uint8[pyarrow]")
        # self.scenes["Lane.Num"] = self.scenes["Lane.Num"].astype("uint8[pyarrow]")
        # self.scenes["Lane.Num2"] = self.scenes["Lane.Num2"].astype("uint8[pyarrow]")
        # self.scenes["Lane.Num2Dist"] = self.scenes["Lane.Num2Dist"].astype("uint8[pyarrow]")

        #
        route_values = (
            self.scenes[settings.sys.generalized.colset.hadmapids]
            .astype(str)
            .fillna("None")
            .to_numpy(dtype=object)
        )
        self.scenes[settings.sys.l0.cols.route_param] = [
            settings.sys.link_symbol.join(row) for row in route_values
        ]

        # self.scenes["RouteParm"].to_csv("RouteParm.csv", encoding="utf_8_sig", index=True)

    def unified_unit(self) -> None:
        logger.opt(lazy=True).info("unified_unit")

        val_unit_cols = [
            (x[: -len(settings.sys.suffix.unit)], x) for x in self.scenes.columns if settings.sys.suffix.unit in x
        ]

        # # 存储 val_unit_cols 列数据至csv文件
        # self.scenes[[x[0] for x in val_unit_cols]].to_csv("val_unit_cols.csv", encoding="utf_8_sig", index=True)

        # 换算单位至标准单位
        for col in val_unit_cols:
            self.scenes[col[0]] = np.round(
                self.scenes[col[0]].to_numpy() * self.scenes[col[1]].to_numpy(), settings.sys.decimal_places
            )

        # 删除无用的 unit_cols 的列
        self.scenes.drop(columns=[x[1] for x in val_unit_cols], inplace=True)

    def handle_default_data(self) -> None:
        logger.opt(lazy=True).info("handle_default_data")

        self.scenes.loc[:, "Env.Time"] = self.scenes["Env.Time"].where(
            cond=self.scenes["Env.Time"].isin([int(x) for x in settings.sys.l5.Time.transfer.values()]),
            other=int(list(settings.sys.l5.Time.transfer.values())[0]),
        )

        self.scenes.loc[:, "Env.Weather"] = self.scenes["Env.Weather"].where(
            cond=self.scenes["Env.Weather"].isin(settings.sys.l5.Wether.transfer.values()),
            other=list(settings.sys.l5.Wether.transfer)[0],
        )

    def change_veh_model(self) -> None:
        max_npc = (
            int(self.scenes[settings.sys.l0.cols.allnum_npc].max())
            if settings.sys.l0.cols.allnum_npc in self.scenes.columns
            else 0
        )
        self._change_veh_model(max_npc)

    def _change_veh_model(self, max_npc: int) -> None:
        logger.opt(lazy=True).info("change_veh_model")
        # change ego
        self.scenes["Ego.Phy.Model"] = settings.sys.change.ego

        # change npc with veh
        for hname in [f"Npc{i}" for i in range(1, max_npc + 1)]:
            if f"{hname}.Phy.Model" in self.scenes.columns:
                cond1 = self.scenes[f"{hname}.Phy.Category"] == "Veh"
                cond2 = self.scenes[f"{hname}.Phy.Model"].isin(["moto_001", "bike_001", "elecBike_001"])
                self.scenes.loc[cond1 & ~cond2, f"{hname}.Phy.Model"] = settings.sys.change.veh

    def _global_naming_counts(self) -> pd.Series:
        concrete_id = settings.sys.l0.cols.concreteid
        concrete = self.scenes[concrete_id].astype(str)
        local = concrete.groupby(concrete, sort=False).cumcount().to_numpy()
        offsets = concrete.map(lambda value: self._naming_offsets.get(value, 0)).to_numpy(dtype=int)
        counts = pd.Series(local + offsets + 1, index=self.scenes.index)

        for value, count in concrete.groupby(concrete, sort=False).size().items():
            self._naming_offsets[value] = self._naming_offsets.get(value, 0) + int(count)
        return counts

    def _set_scenario_name_for_batch(self) -> None:
        logger.opt(lazy=True).info("set_scenario_name")
        concrete_id = settings.sys.l0.cols.concreteid
        naming_col = settings.sys.generalized.cols.naming
        naming_mode = settings.get("sys.naming", "parameter")
        global_counts = self._global_naming_counts()

        if naming_mode == "numerical":
            naming = global_counts.astype(str)
        else:
            cond = self.scenes[naming_col] != ""
            naming = self._set_scenario_name_by_cond(cond=cond)
            naming = naming.where(cond, global_counts.astype(str))

        self.scenes[concrete_id] = (
            self.scenes[concrete_id]
            .astype(str)
            .str.cat(others=naming, sep=settings.sys.link_symbol)
            .str.replace(r"\+|%", "", regex=True)
        )

        current_ids = self.scenes[concrete_id].astype(str).tolist()
        seen_ids = self._seen_concrete_ids if self._track_seen_concrete_ids else set()
        keep: list[bool] = []
        kept_ids: list[str] = []
        local_seen: set[str] = set()
        for concrete_value in current_ids:
            should_keep = concrete_value not in seen_ids and concrete_value not in local_seen
            keep.append(should_keep)
            local_seen.add(concrete_value)
            if should_keep:
                kept_ids.append(concrete_value)
        if not all(keep):
            self.scenes = self.scenes.loc[keep].reset_index(drop=True)
            logger.opt(lazy=True).info("Name duplicate values, remove duplicate rows, keep only first")

        if self._track_seen_concrete_ids:
            self._seen_concrete_ids.update(kept_ids)
        self.scenes.drop(columns=[naming_col], inplace=True)

    def _finalize_batch(self, batch: pd.DataFrame, convert_dtypes_before_naming: bool = False) -> pd.DataFrame:
        self.scenes = batch.reset_index(drop=True)
        suffix_one2one = settings.sys.suffix.one2one
        if cols_one2one := [column for column in self.scenes.columns if suffix_one2one in column]:
            self.scenes.drop(columns=cols_one2one, inplace=True)
        if convert_dtypes_before_naming:
            self.scenes = DtypeConverter(self.scenes).process().reset_index(drop=True)

        self._set_scenario_name_for_batch()
        if self.scenes.empty:
            return self.scenes

        self.set_route_param()
        self.unified_unit()
        self.handle_default_data()
        if settings.sys.change.enable == 1:
            self._change_veh_model(self._allnum_npc_max)
        return DtypeConverter(self.scenes).process().reset_index(drop=True)

    @staticmethod
    def _explode_values(value: object) -> list:
        if GeneralizeAll._is_list_like(value):
            values = list(value)
            return values if values else [np.nan]
        return [value]

    def _one2one_group_options(self, values: dict, columns: list[str]) -> list[tuple]:
        group_values = [values[column] for column in columns]
        list_like = [self._is_list_like(value) for value in group_values]
        if not any(list_like):
            return [tuple(group_values)]
        if not all(list_like):
            raise ValueError("columns must have matching element counts")

        lengths = {len(value) for value in group_values}
        if len(lengths) != 1:
            raise ValueError("columns must have matching element counts")
        length = lengths.pop()
        if length == 0:
            return [tuple(np.nan for _ in group_values)]
        return list(zip(*(list(value) for value in group_values)))

    def _iter_one2one_values(
        self, values: dict, groups: list[list[str]], group_index: int = 0
    ) -> Iterator[dict]:
        if group_index == len(groups):
            yield values
            return

        columns = groups[group_index]
        for option in self._one2one_group_options(values, columns):
            expanded = values.copy()
            for column, value in zip(columns, option):
                expanded[column] = value
            yield from self._iter_one2one_values(expanded, groups, group_index + 1)

    def _iter_expanded_row_values(
        self, row: pd.Series, object_cols: list[str], groups: list[list[str]]
    ) -> Iterator[dict]:
        option_lists = [self._explode_values(row[column]) for column in object_cols]
        combinations = itertools.product(*option_lists) if option_lists else [()]

        for combination in combinations:
            values = row.to_dict()
            for column, value in zip(object_cols, combination):
                values[column] = value
            yield from self._iter_one2one_values(values, groups)

    def _expand_logic_rows(self, logic: pd.DataFrame, positions: list[int], par_cols: list[str]) -> pd.DataFrame:
        worker = GeneralizeAll(logic.iloc[positions])
        worker.generalization_by_cartesian_product(par_cols)
        worker.generalization_by_one_by_one(par_cols)
        return worker.scenes

    def iter_batches(self, batch_size: int) -> Iterator[pd.DataFrame]:
        if batch_size <= 0:
            raise ValueError("batch_size must be a positive integer")
        if self.scenes.empty:
            return

        logic = self.scenes.reset_index(drop=True)
        par_cols, object_cols, groups = self._layout()
        self._naming_offsets.clear()
        self._seen_concrete_ids.clear()
        naming_mode = settings.get("sys.naming", "parameter")
        naming_col = settings.sys.generalized.cols.naming
        has_naming_templates = (
            naming_mode != "numerical"
            and naming_col in logic.columns
            and logic[naming_col].astype(str).ne("").any()
        )
        self._track_seen_concrete_ids = bool(has_naming_templates)
        self._allnum_npc_max = (
            int(logic[settings.sys.l0.cols.allnum_npc].max())
            if settings.sys.l0.cols.allnum_npc in logic.columns
            else 0
        )

        pending_positions: list[int] = []
        pending_rows = 0

        for position, (_, row) in enumerate(logic.iterrows()):
            estimated = self._estimate_row_count(row, object_cols, groups)
            if estimated > batch_size:
                if pending_positions:
                    expanded = self._expand_logic_rows(logic, pending_positions, par_cols)
                    for start in range(0, len(expanded), batch_size):
                        batch = self._finalize_batch(expanded.iloc[start : start + batch_size])
                        if not batch.empty:
                            yield batch
                    pending_positions = []
                    pending_rows = 0

                buffer: list[dict] = []
                for values in self._iter_expanded_row_values(row, object_cols, groups):
                    buffer.append(values)
                    if len(buffer) >= batch_size:
                        batch = self._finalize_batch(
                            pd.DataFrame(buffer, columns=logic.columns),
                            convert_dtypes_before_naming=True,
                        )
                        if not batch.empty:
                            yield batch
                        buffer = []
                if buffer:
                    batch = self._finalize_batch(
                        pd.DataFrame(buffer, columns=logic.columns),
                        convert_dtypes_before_naming=True,
                    )
                    if not batch.empty:
                        yield batch
                continue

            if pending_positions and pending_rows + estimated > batch_size:
                expanded = self._expand_logic_rows(logic, pending_positions, par_cols)
                for start in range(0, len(expanded), batch_size):
                    batch = self._finalize_batch(expanded.iloc[start : start + batch_size])
                    if not batch.empty:
                        yield batch
                pending_positions = []
                pending_rows = 0

            pending_positions.append(position)
            pending_rows += estimated

        if pending_positions:
            expanded = self._expand_logic_rows(logic, pending_positions, par_cols)
            for start in range(0, len(expanded), batch_size):
                batch = self._finalize_batch(expanded.iloc[start : start + batch_size])
                if not batch.empty:
                    yield batch

    def process(self) -> pd.DataFrame:
        logger.opt(lazy=True).info(f"{' GeneralizationFormater Processing: ':-^35}")
        if self.scenes.empty:
            return self.scenes.copy()

        par_cols = [x for x in self.scenes.columns if "." in x and settings.sys.suffix.unit not in x]
        # 交叉参数组合
        self.generalization_by_cartesian_product(par_cols)

        # 合并参数组合
        self.generalization_by_one_by_one(par_cols)

        # 创建场景名称
        self.set_scenario_name()

        #
        self.set_route_param()

        # 统一物理单位
        self.unified_unit()

        # 处理数据范围
        self.handle_default_data()

        # 更改 veh_model
        if settings.sys.change.enable == 1:
            self.change_veh_model()

        return DtypeConverter(self.scenes).process().reset_index(drop=True)


@dataclass(order=True)
class RuleFilter:
    scenes: pd.DataFrame
    scene_filter: SceneFilter

    def process(self) -> pd.DataFrame:
        self.scenes = RulePhysical(self.scenes, self.scene_filter).process()

        self.scenes = RuleRss(self.scenes, self.scene_filter).process()

        return self.scenes


@dataclass(order=True)
class ModelFilter:
    scenes: pd.DataFrame
    scene_filter: SceneFilter

    def process(self) -> pd.DataFrame:
        self.scenes = ModelDbscan(self.scenes, self.scene_filter).process()

        return self.scenes
