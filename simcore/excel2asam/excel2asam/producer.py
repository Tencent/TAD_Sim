#!/usr/bin/env python3
# /*============================================================================
# * \file producer.py
# * \brief Define scene by Excel to generate scene file in OpenSCENARIO (.xosc)
# * and OpenDRIVE (.xodr) format.
# *
# * \author xingboliu <xingboliu@tencent.com>
# * \date 2024-04-10
# * \version 1.0.0
# * \Copyright 2024 Tencent Inc. All rights reserved.
# /*============================================================================
from __future__ import annotations

import argparse
import sys
import traceback
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime
from multiprocessing.dummy import Pool as ThreadPool
from pathlib import Path
from time import sleep
from typing import Any, List, Set, Tuple

import pandas as pd
from loguru import logger

import excel2asam.exceptions as exp
from excel2asam.apis.desktop_api import DesktopApi
from excel2asam.config import settings, use_settings
from excel2asam.formater import Formater
from excel2asam.generalize.generalizer import GeneralizeAll, ModelFilter, RuleFilter
from excel2asam.map.map_manager import MapManager
from excel2asam.map.mapper import RealMapper, VirtualMapper
from excel2asam.openx.wrapper_xodr import GenXodr
from excel2asam.openx.wrapper_xosc import GenXosc
from excel2asam.parser import Parser
from excel2asam.utils import SceneFilter, deep_update_settings


@dataclass(order=True)
class _BaseProducer:
    input_mode: str
    input_data: str
    pathdir_catalogs: Path
    pathdir_hadmap: Path
    pathdir_output: Path
    task_generalized_id: int

    def __post_init__(self) -> None:
        # for get total number info
        self._total_funcs = 0
        self._total_logics = 0
        self._total_concretes = 0
        self._total_concretes_original = 0
        self._total_virtual_map = 0
        self._total_invalid = 0
        self._stream_func_ids: Set[str] = set()
        self._stream_logic_ids: Set[str] = set()
        self._stream_mapfiles: Set[str] = set()
        self._stream_generated_mapfiles: Set[str] = set()
        self._stream_xosc_count = 0

        #
        self._ini = 0
        # self._interval_logic = 100
        # self._interval_concrete = 1000

        # 设置输出文件夹并创建 log 文件
        self.pathdir_output_xosc, self.pathdir_output_xodr = self._set_output_folder_structure()

        #
        logger.opt(lazy=True).info(f"{' Input Parameter: ':=^55}")
        logger.opt(lazy=True).info(f"{self.pathdir_catalogs = }")
        logger.opt(lazy=True).info(f"{self.pathdir_hadmap = }")
        logger.opt(lazy=True).info(f"{self.pathdir_output = }")
        logger.opt(lazy=True).info(f"{self.task_generalized_id = }")

        # 实例化 SceneFilter, 用于过滤场景并存储其信息
        self.scene_filter = SceneFilter()

        # user choose map mode
        self.virtual_real_is_virtual, self.mapfiles = self._user_choose_virtual_map()

    def _multi_threaded_generation(self, arg0: Any, arg1: List[dict]) -> None:
        pool = ThreadPool(settings.sys.thread_num)
        pool.map(arg0.generate, arg1)
        pool.close()
        pool.join()

    def _user_choose_virtual_map(self) -> Tuple[bool, Set[str]]:
        logger.opt(lazy=True).info(f"{' Check user choose map: ':=^55}")

        # 初始化 mapfiles 为空集合, 并添加类型注解
        mapfiles: Set[str] = set()

        # 检查 hadmap (如使用)路径的合法性
        logger.opt(lazy=True).info(f"Input map pathdir: {self.pathdir_hadmap}")

        if not self.pathdir_hadmap.exists():
            logger.opt(lazy=True).warning("Input map pathdir: is illegal")
            return True, mapfiles

        # 查找支持格式的地图文件的名称
        mapfiles = {
            pathfile.name for ext in settings.sys.map.support for pathfile in self.pathdir_hadmap.glob(f"*.{ext}")
        }

        if not mapfiles:
            logger.opt(lazy=True).warning("Input map fullpath: is illegal, Used 语义生成地图, 非地图库地图")
            return True, mapfiles

        return False, mapfiles

    def _check_map_config(self, mapfiles_define: Set, mapfiles_param: Set, mapfiles: Set) -> bool:
        logger.opt(lazy=True).info("Check map config")

        # 去除空字符串
        mapfiles_define.discard("")
        mapfiles_param.discard("")
        mapfiles.discard("")

        logger.opt(lazy=True).debug(f"mapfiles_define: {mapfiles_define}")
        logger.opt(lazy=True).debug(f"mapfiles_param: {mapfiles_param}")
        logger.opt(lazy=True).debug(f"mapfiles: {mapfiles}")

        if not mapfiles_define:
            raise exp.MapConfigError("mapfiles_define is empty.")
        if not mapfiles_param:
            raise exp.MapConfigError("mapfiles_param is empty.")
        if not mapfiles:
            raise exp.MapConfigError("mapfiles is empty.")

        # 计算交集
        intersection = mapfiles_define.intersection(mapfiles_param).intersection(mapfiles)

        # 检查交集结果是否包含 mapfiles_define 的所有内容
        if not mapfiles_define.issubset(intersection):
            raise exp.MapConfigError("The intersection does not contain all elements of mapfiles_define.")
        return True

    def _cal_num_relationships(self, concrete: pd.DataFrame) -> pd.DataFrame:
        # 获得每一个功能场景下的逻辑场景数量
        concrete[settings.sys.l0.cols.allnum_logic] = (
            concrete.groupby(settings.sys.generalized.cols.funcid, observed=True)[settings.sys.generalized.cols.logicid]
            .transform("nunique")
            .astype("uint32[pyarrow]")
        )

        # 获得每一个功能场景下的具体场景总数量
        concrete[settings.sys.l0.cols.allnum_concrete4func] = (
            concrete.groupby(settings.sys.generalized.cols.funcid, observed=True)[settings.sys.l0.cols.concreteid]
            .transform("nunique")
            .astype("uint32[pyarrow]")
        )

        # 获得每一个逻辑场景下的具体场景总数量
        concrete[settings.sys.l0.cols.allnum_concrete4logic] = (
            concrete.groupby(settings.sys.generalized.cols.logicid, observed=True)[settings.sys.l0.cols.concreteid]
            .transform("nunique")
            .astype("uint32[pyarrow]")
        )

        return concrete

    def _set_output_folder_structure(self) -> Tuple:
        """
        > Create output folders

        Returns:
          The path to the xosc and xodr directories.
        """
        # 创建 xosc xodr 子文件夹
        try:
            # 设置 xodr 文件夹
            pathdir_output_xodr = self.pathdir_output / f"{settings.sys.output_xodr}"
            pathdir_output_xodr.mkdir(parents=True, exist_ok=True, mode=0o755)

            # 设置 xosc 文件夹, 同 xosc 文件夹下
            pathdir_output_xosc = self.pathdir_output / f"{settings.sys.output_xosc}/{self.task_generalized_id}"
            pathdir_output_xosc.mkdir(parents=True, exist_ok=True, mode=0o755)

            # 创建 log 文件, 同 xosc 文件在一起
            logger.opt(lazy=True).add(
                pathdir_output_xosc / f"{settings.sys.filename_log}.log", rotation="100 MB", encoding="utf-8"
            )

            return pathdir_output_xosc, pathdir_output_xodr

        except OSError as e:
            logger.error(f"Error creating output directories: {e}")
            raise

    def _find_pathfile_catalogs(self, suffix: str = "xosc") -> List:
        pathfile_catalogs = [
            pathfile.resolve() for pathdir in self.pathdir_catalogs for pathfile in pathdir.glob(f"**/*.{suffix}")
        ]

        logger.opt(lazy=True).debug(f"{pathfile_catalogs = }")

        return pathfile_catalogs

    def hook_send_maps_insert(self, scene: dict):
        pass

    def hook_send_scenarios_insert(self, scene: dict, count: int):
        pass

    def hook_send_status_monitor_cancle_to_exit(self, count: int) -> None:
        pass

    def hook_send_status_fail(self):
        pass

    def send_except_infos(self, *args):
        e = args[0]

        # 获取异常的 traceback 对象
        tbs = traceback.extract_tb(e.__traceback__)

        # 按行格式化 traceback 信息并存储到列表中
        formatted_tb_list = []
        for tb in tbs:
            formatted_tb = f"文件: {tb.filename}\n行号: {tb.lineno}\n函数: {tb.name}\n代码: {tb.line}\n"
            formatted_tb_list.append(formatted_tb)

        out = "\n".join(formatted_tb_list)

        # 打印异常信息
        logger.opt(lazy=True).error(f"Caught {e.__class__.__name__} exception: {e}, \n" f"{out}")

        #
        self.hook_send_status_fail()

    def send_finally(self, *args):
        logger.opt(lazy=True).info("Finished")

    def step1_get_logic_param(self) -> Set[pd.DataFrame, dict]:
        # 检查数据源路径合法性, 并解析
        parser = Parser(self.input_mode, self.input_data, self.virtual_real_is_virtual)

        # 实例化 Formater, 并格式化 scenes 场景描述 和 param 地图参数 和 用户设置
        formater = Formater(parser.define, parser.param, parser.settings_user, parser.classify_user, self.scene_filter)

        # update global settings
        if formater.settings_user_dict:
            logger.opt(lazy=True).info("基于用户设置更新全局配置 settings")
            settings.sys = deep_update_settings(settings.sys, formater.settings_user_dict)

        # 格式化地图库 param 参数
        param = formater.param_dict

        # 格式化 scenes 场景描述, 筛选出所有逻辑场景
        scenes = formater.filter_task_generalized()
        logic = formater.logic(scenes)

        # 总数量增加上逻辑场景中无效的场景数量
        self._total_concretes_original += len(self.scene_filter.invalids)

        return logic, param

    def step2_get_mapfiles_define(self, logic: pd.DataFrame, param: dict) -> Set:
        # deal virtual map
        if self.virtual_real_is_virtual:
            mapfiles_define = {""}
            logger.opt(lazy=True).info("Base on Virtual map creat scene")
        # deal real map
        else:
            mapfiles_define = set(logic[settings.sys.generalized.cols.mapfile].unique())
            mapfiles_param = set(param.keys())
            if self._check_map_config(mapfiles_define, mapfiles_param, self.mapfiles):
                logger.opt(lazy=True).info("Base on Real map creat scene")

        return mapfiles_define

    def _deal_virtual_map(self, concrete: pd.DataFrame) -> pd.DataFrame:
        # 生成虚拟地图
        concrete = VirtualMapper(concrete).process()
        self._total_virtual_map += len(concrete.drop_duplicates([settings.sys.l0.cols.mapfile]))
        return concrete

    def _deal_real_map(self, concrete: pd.DataFrame, param: dict, mapfiles_define: Set) -> pd.DataFrame:
        concrete_map_list = []
        for mapfile in mapfiles_define:
            logger.opt(lazy=True).info(f"{f' mapfile: {mapfile} ':-^55}")
            concrete_map = concrete[concrete[settings.sys.generalized.cols.mapfile] == mapfile]
            param_map = param[mapfile]

            # 通过 Map 处理相对应的内容列
            with MapManager(self.pathdir_hadmap / mapfile) as map_manager:
                concrete_map_list.append(RealMapper(concrete_map, map_manager, param_map, self.scene_filter).process())
        # 拼接所有 concrete
        concrete = pd.concat(concrete_map_list, ignore_index=True)
        return concrete

    def _needs_streaming_precount(self) -> bool:
        return False

    def _should_use_streaming(self, logic: pd.DataFrame) -> bool:
        if settings.sys.model.enable == 1:
            logger.opt(lazy=True).warning("Model filter is enabled, streaming generation is disabled")
            return False
        threshold = int(settings.get("sys.generalized.stream_threshold", 100000))
        return GeneralizeAll(logic).estimate_row_count() > threshold

    def _stream_batch_size(self) -> int:
        return max(int(settings.get("sys.generalized.stream_batch_size", 10000)), 1)

    def _create_xodr_generator(self) -> GenXodr:
        return GenXodr(
            gen_folder=self.pathdir_output_xodr,
            odrmajor=settings.get("sys.version.odrmajor", 1),
            odrminor=settings.get("sys.version.odrminor", 5),
        )

    def _create_xosc_generator(self) -> GenXosc:
        return GenXosc(
            gen_folder=self.pathdir_output_xosc,
            oscminor=settings.get("sys.version.oscminor", 0),
            pathfile_catalogs=self._find_pathfile_catalogs(suffix="xosc"),
        )

    def _map_scenes_from_batch(self, concrete: pd.DataFrame) -> List[dict]:
        return (
            concrete.drop_duplicates([settings.sys.l0.cols.mapfile])
            .apply(lambda x: x.dropna().to_dict(), axis=1)
            .tolist()
        )

    def _update_stream_totals(self, concrete: pd.DataFrame, scene_filter: SceneFilter) -> None:
        self._total_concretes += len(concrete)
        self._stream_func_ids.update(concrete[settings.sys.generalized.cols.funcid].dropna().astype(str))
        self._stream_logic_ids.update(concrete[settings.sys.generalized.cols.logicid].dropna().astype(str))
        self._total_funcs = len(self._stream_func_ids)
        self._total_logics = len(self._stream_logic_ids)
        self._total_invalid = scene_filter.invalid_count

        if self.virtual_real_is_virtual:
            self._stream_mapfiles.update(
                concrete[settings.sys.l0.cols.mapfile].dropna().astype(str)
            )
            self._total_virtual_map = len(self._stream_mapfiles)

    def _iter_concrete_batches(
        self,
        logic: pd.DataFrame,
        param: dict,
        mapfiles_define: Set,
        scene_filter: SceneFilter,
        update_totals: bool,
    ) -> Iterator[pd.DataFrame]:
        generalized_batches = GeneralizeAll(logic).iter_batches(self._stream_batch_size())

        def filtered_batches() -> Iterator[pd.DataFrame]:
            for batch in generalized_batches:
                if update_totals:
                    self._total_concretes_original += len(batch)
                filtered = RuleFilter(batch, scene_filter).process()
                if not filtered.empty:
                    yield filtered

        if self.virtual_real_is_virtual:
            for concrete in filtered_batches():
                mapped = VirtualMapper(concrete).process()
                if update_totals:
                    self._update_stream_totals(mapped, scene_filter)
                yield mapped
            return

        with ExitStack() as stack:
            managers = {
                mapfile: stack.enter_context(MapManager(self.pathdir_hadmap / mapfile))
                for mapfile in mapfiles_define
            }
            for concrete in filtered_batches():
                mapped_parts = []
                for mapfile, group in concrete.groupby(settings.sys.generalized.cols.mapfile, sort=False):
                    mapped = RealMapper(group, managers[mapfile], param[mapfile], scene_filter).process()
                    if not mapped.empty:
                        mapped_parts.append(mapped)
                if mapped_parts:
                    mapped_batch = pd.concat(mapped_parts, ignore_index=True)
                    if update_totals:
                        self._update_stream_totals(mapped_batch, scene_filter)
                    yield mapped_batch

    def _generate_xosc_batch(self, gxosc: GenXosc, concrete: pd.DataFrame) -> None:
        concrete_xosc = concrete.apply(lambda x: x.dropna().to_dict(), axis=1).tolist()
        for scene in concrete_xosc:
            self._stream_xosc_count += 1
            gxosc.generate(scene)
            self.hook_send_scenarios_insert(scene, self._stream_xosc_count)
            self.hook_send_status_monitor_cancle_to_exit(self._stream_xosc_count)

    def _generate_streaming(self, logic: pd.DataFrame, param: dict, mapfiles_define: Set) -> None:
        logger.opt(lazy=True).info("Use streaming generation")
        self.scene_filter.store_invalids = False
        self._stream_func_ids.clear()
        self._stream_logic_ids.clear()
        self._stream_mapfiles.clear()
        self._stream_generated_mapfiles.clear()
        self._stream_xosc_count = 0

        if self._needs_streaming_precount():
            map_scenes: dict[str, dict] = {}
            has_valid_scene = False
            for concrete in self._iter_concrete_batches(logic, param, mapfiles_define, self.scene_filter, True):
                has_valid_scene = True
                if self.virtual_real_is_virtual:
                    for scene in self._map_scenes_from_batch(concrete):
                        map_scenes.setdefault(scene[settings.sys.l0.cols.mapfile], scene)

            if not has_valid_scene:
                raise exp.AfterFilterEmptyError("After process logic scenarios, there is no valid data")

            self.step4_ready_and_waiting(wait_time_sec=0.5)

            if self.virtual_real_is_virtual:
                gxodr = self._create_xodr_generator()
                for scene in map_scenes.values():
                    gxodr.generate(scene)
                    self.hook_send_maps_insert(scene)

            gxosc = self._create_xosc_generator()
            mapping_filter = SceneFilter(store_invalids=False)
            for concrete in self._iter_concrete_batches(logic, param, mapfiles_define, mapping_filter, False):
                self._generate_xosc_batch(gxosc, concrete)
            return

        gxodr = self._create_xodr_generator() if self.virtual_real_is_virtual else None
        gxosc = self._create_xosc_generator()
        has_valid_scene = False

        for concrete in self._iter_concrete_batches(logic, param, mapfiles_define, self.scene_filter, True):
            has_valid_scene = True
            if gxodr is not None:
                for scene in self._map_scenes_from_batch(concrete):
                    mapfile = scene[settings.sys.l0.cols.mapfile]
                    if mapfile not in self._stream_generated_mapfiles:
                        gxodr.generate(scene)
                        self.hook_send_maps_insert(scene)
                        self._stream_generated_mapfiles.add(mapfile)
            self._generate_xosc_batch(gxosc, concrete)

        if not has_valid_scene:
            raise exp.AfterFilterEmptyError("After process logic scenarios, there is no valid data")

    def step3_get_concrete(self, logic: pd.DataFrame, param: dict, mapfiles_define: Set) -> pd.DataFrame:
        logger.opt(lazy=True).info("Process logic")

        # 逻辑场景泛化为原始的具体场景 (大量的)
        concrete = GeneralizeAll(logic).process()
        self._total_concretes_original += len(concrete)

        # 通过规则剔除掉不满足条件的具体场景
        concrete = RuleFilter(concrete, self.scene_filter).process()

        # 是否开启 Model 方式过滤具体场景场景
        if settings.sys.model.enable == 1:
            concrete = ModelFilter(concrete, self.scene_filter).process()

        # 基于地图虚拟/真实情况处理具体场景
        concrete = (
            self._deal_virtual_map(concrete)
            if self.virtual_real_is_virtual
            else self._deal_real_map(concrete, param, mapfiles_define)
        )

        # 处理过滤后场景为空, 返回状态, 便于后续判断
        if concrete.empty:
            raise exp.AfterFilterEmptyError("After process logic scenarios, there is no valid data")

        # 增加功能场景 - 逻辑场景 - 具体场景之间的数量关系
        concrete = self._cal_num_relationships(concrete)

        # 计算数量
        self._total_funcs += len(concrete.drop_duplicates([settings.sys.generalized.cols.funcid]))
        self._total_logics += len(concrete.drop_duplicates([settings.sys.generalized.cols.logicid]))
        self._total_concretes += len(concrete)
        self._total_invalid = len(self.scene_filter.invalids)

        return concrete

    def step4_ready_and_waiting(self, wait_time_sec: int) -> None:
        #
        logger.opt(lazy=True).info(f"预计生成场景总数: {self._total_concretes_original}")
        logger.opt(lazy=True).info(f"预计场景留存总数: {self._total_concretes}")
        logger.opt(lazy=True).info(f"预计生成剔除总数: {self._total_invalid}")

    def step5_generate_file_xodr(self, concrete: pd.DataFrame, enable: bool) -> bool:
        if not enable:
            return False

        # 生成 xodr 文件, 通过迭代器进行循环, 进而生成 xodr
        gxodr = self._create_xodr_generator()
        concrete_map = self._map_scenes_from_batch(concrete)

        for scene in concrete_map:
            gxodr.generate(scene)
            self.hook_send_maps_insert(scene)

        logger.opt(lazy=True).info(f"Finished xodr file {len(concrete_map)}")

        return True

    def step6_generate_file_xosc(self, concrete: pd.DataFrame) -> None:
        # 生成 xosc 文件, 通过范围进行循环, 进而生成 xosc (用于控制外调接口性能)
        gxosc = self._create_xosc_generator()
        concrete_xosc = concrete.apply(lambda x: x.dropna().to_dict(), axis=1).tolist()
        for count, scene in enumerate(concrete_xosc, start=1):
            gxosc.generate(scene)
            self.hook_send_scenarios_insert(scene, count)
            self.hook_send_status_monitor_cancle_to_exit(count)

        logger.opt(lazy=True).info(f"Finished xosc file {len(concrete_xosc)}")

    def generate_with_step(self) -> None:
        # 用户设置仅在本次生成期间生效, 避免污染后续运行
        with use_settings({}):
            # 读取并格式化所有 logic 场景 & 地图描述参数
            logic, param = self.step1_get_logic_param()
            # 获取 mapfiles_define
            mapfiles_define = self.step2_get_mapfiles_define(logic, param)
            if self._should_use_streaming(logic):
                self._generate_streaming(logic, param, mapfiles_define)
                return
            # 获取全部 concrete 场景
            concrete = self.step3_get_concrete(logic, param, mapfiles_define)
            # 等待确认
            self.step4_ready_and_waiting(wait_time_sec=0.5)
            # 生成虚拟地图, 如果需要
            self.step5_generate_file_xodr(concrete, self.virtual_real_is_virtual)
            # 生成场景文件
            self.step6_generate_file_xosc(concrete)

    def process(self) -> None:
        try:
            self.generate_with_step()

        # 处理
        except exp.PermissionError:
            logger.opt(lazy=True).warning("PermissionError found")
            self.hook_send_status_fail()

        # 处理
        except exp.RequestError:
            logger.opt(lazy=True).warning("RequestError found")
            self.hook_send_status_fail()

        # 处理
        except exp.PathfileIllegalError:
            logger.opt(lazy=True).warning("PathfileIllegalError found")
            self.hook_send_status_fail()

        # 处理
        except exp.SheetDefineNotFoundError:
            logger.opt(lazy=True).warning("SheetDefineNotFoundError found")
            self.hook_send_status_fail()

        # 处理
        except exp.ColumnsDefineNotFoundError:
            logger.opt(lazy=True).warning("ColumnsDefineNotFoundError found")
            self.hook_send_status_fail()

        # 处理
        except exp.AfterFilterEmptyError:
            logger.opt(lazy=True).warning("AfterFilterEmptyError found")
            self.hook_send_status_fail()

        # 处理未定义测试用例为空的情况
        except exp.TestcaseEmptyError:
            logger.opt(lazy=True).warning("TestcaseEmptyError found")
            self.hook_send_status_fail()

        # 处理未定义语义生成
        except exp.GeneralizedEmptyError:
            logger.opt(lazy=True).warning("GeneralizedEmptyError found")
            self.hook_send_status_fail()

        # 处理选择场景库地图 & 地图参数定义错误的情况
        except exp.MapConfigError:
            logger.opt(lazy=True).warning("MapConfigError found")
            self.hook_send_status_fail()

        # 处理其余异常情况
        except Exception as e:
            self.send_except_infos(e)

        finally:
            self.send_finally()
            # sys.exit(0)  # 退出整个程序


@dataclass(order=True)
class LocalProducer(_BaseProducer):
    def __post_init__(self) -> None:
        super().__post_init__()

    def hook_send_status_fail(self):
        raise


@dataclass(order=True)
class DesktopProducer(_BaseProducer):
    def __post_init__(self):
        # 调用 Producer 类的 __post_init__ 方法
        super().__post_init__()
        self.api = DesktopApi(self.pathdir_output_xosc)

    def _needs_streaming_precount(self) -> bool:
        return True

    def hook_send_maps_insert(self, scene: dict):
        self.api.send_maps_insert(str(self.pathdir_output_xodr / scene[settings.sys.l0.cols.mapfile]))

    def hook_send_scenarios_insert(self, scene: dict, count: int):
        scene_name = scene[settings.sys.l0.cols.concreteid]

        #
        self.api.send_scenarios_insert(
            scene_id=count,
            scene_name=scene_name,
            map_name=scene[settings.sys.l0.cols.mapfile],
            scene_info=scene.get(settings.sys.generalized.cols.description, "Multi"),
        )

    def hook_send_status_monitor_cancle_to_exit(self, count: int) -> bool:
        result = self.api.send_semantic_statu(
            gen_status=0,  # 生成中
            all_count=self._total_concretes,
            non_count=self._total_invalid,
            finished_count=count,
        )

        if int(result) == 2:
            logger.opt(lazy=True).info("semantic/statu returned 2, exiting program...")
            sys.exit(0)  # 退出整个程序

    def hook_send_status_fail(self):
        self.api.send_semantic_statu(
            gen_status=2,  # 生成失败
            all_count=self._total_concretes,
            non_count=self._total_invalid,
            finished_count=self._ini,
        )

    def step4_ready_and_waiting(self, wait_time_sec: int) -> None:
        super().step4_ready_and_waiting(wait_time_sec)

        i = 0
        while True:
            result = self.api.send_semantic_statu(
                gen_status=4,  # 准备完成
                all_count=self._total_concretes,
                non_count=self._total_invalid,
                finished_count=self._ini,
            )

            if result == 2:
                logger.opt(lazy=True).info("semantic/statu returned 2, exiting program...")
                sys.exit(0)  # 退出整个程序
            elif result == 1:
                logger.opt(lazy=True).info("semantic/statu returned 1, continuing execution...")
                break  # 退出循环，继续往下执行
            else:
                message = "Waiting for semantic/statu to return 2 or 1..."
                if i == 0:
                    logger.opt(lazy=True).info(message)
                    i = 1
                else:
                    print(message)

                # 等待 wait_time_sec 秒后再次检查
                sleep(wait_time_sec)


def parse_arguments() -> argparse.Namespace:
    """设置命令行参数."""

    #
    parser = argparse.ArgumentParser()
    #
    parser.add_argument(
        "--input_mode",
        type=str,
        required=False,
        choices=["excel", "feishu_bitable", "feishu_spreadsheet"],
        default="excel",
        help="Mode parameter, (default=excel) (optional)",
    )
    parser.add_argument(
        "--input_data",
        type=str,
        required=True,
        help="Input data (required)",
    )
    parser.add_argument(
        "--pathdir_catalogs",
        type=str,
        required=False,
        default=["./catalogs"],
        nargs="+",
        help="Directory of the catalogs files (default='[./catalogs]') (optional)",
    )
    parser.add_argument(
        "--pathdir_hadmap",
        type=str,
        required=False,
        default="./not_choose_pathdir_hadmap",
        help="Directory of the map files (default='./not_choose_pathdir_hadmap') (optional)",
    )
    parser.add_argument(
        "--pathdir_output",
        type=str,
        required=False,
        default="",
        help="Directory of the output (default='') (optional)",
    )
    parser.add_argument(
        "--producer_mode",
        type=str,
        required=False,
        choices=["local", "desktop"],
        default="local",
        help="Mode parameter, (default=local) (optional)",
    )

    return parser.parse_args()


def main():
    # 获取命令行参数
    args = parse_arguments()
    # 获取配置文件
    input_mode = args.input_mode
    input_data = args.input_data
    pathdir_catalogs = [Path(x) for x in args.pathdir_catalogs]
    pathdir_hadmap = Path(args.pathdir_hadmap)
    pathdir_output = Path(args.pathdir_output) if args.pathdir_output else Path.cwd()
    producer_mode = args.producer_mode
    task_generalized_id = int(datetime.now().strftime("%Y%m%d%H%M%S"))

    # 根据模式获得 producer
    params = input_mode, input_data, pathdir_catalogs, pathdir_hadmap, pathdir_output, task_generalized_id
    if producer_mode == "local":
        producer = LocalProducer(*params)
    elif producer_mode == "desktop":
        producer = DesktopProducer(*params)
    else:
        raise ValueError(f"Invalid producer_mode: {producer_mode}")

    # 执行生成动作
    producer.process()


if __name__ == "__main__":
    main()
