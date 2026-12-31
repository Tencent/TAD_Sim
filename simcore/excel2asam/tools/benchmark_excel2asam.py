#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ctypes
import json
import math
import sys
import time
from ctypes import wintypes

import pandas as pd
from loguru import logger

from excel2asam.config import settings, use_settings
from excel2asam.generalize.generalizer import GeneralizeAll, RuleFilter
from excel2asam.map.mapper import VirtualMapper
from excel2asam.utils import SceneFilter

ROWS_PER_LOGIC_ROW = 800


def peak_rss_mb() -> float:
    if sys.platform == "win32":
        class ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [
            wintypes.HANDLE,
            ctypes.POINTER(ProcessMemoryCounters),
            wintypes.DWORD,
        ]
        counters = ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(counters)
        psapi.GetProcessMemoryInfo(
            kernel32.GetCurrentProcess(),
            ctypes.byref(counters),
            counters.cb,
        )
        return counters.PeakWorkingSetSize / 1024 / 1024

    import resource

    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return value / 1024 if sys.platform != "darwin" else value / 1024 / 1024


def make_logic_frame(concrete_rows: int) -> pd.DataFrame:
    logic_rows = max(math.ceil(concrete_rows / ROWS_PER_LOGIC_ROW), 1)
    hadmap_ids = settings.sys.generalized.colset.hadmapids
    base_row: dict[str, object] = {
        settings.sys.l0.cols.classify: "root",
        settings.sys.generalized.cols.funcid: "Func1",
        settings.sys.generalized.cols.logicid: "Logic1",
        settings.sys.generalized.cols.label: "label",
        settings.sys.generalized.cols.description: "benchmark",
        settings.sys.generalized.cols.mask: "finished",
        settings.sys.generalized.cols.naming: "",
        settings.sys.generalized.cols.mapfile: "",
        settings.sys.l0.cols.allnum_npc: 1,
        "Env.Time": int(next(iter(settings.sys.l5.Time.transfer.values()))),
        "Env.Weather": next(iter(settings.sys.l5.Wether.transfer.values())),
        "Ego.Ini.Latoffset": [0.5, -0.5],
        "Ego.Ini.Speed": [float(value) for value in range(10, 30)],
        "Ego.Ini.Speed.Unit": 1.0,
        "Ego.Ini.Route": 0,
        "Ego.Ini.Heading": 0.0,
        "Ego.Phy.Model": "suv",
        "Npc1.Phy.Model": "suv",
        "Npc1.Ini.Route": 0,
        "Npc1.Ini.Latoffset": 0.0,
        "Npc1.Ini.Heading": 0.0,
        "Npc1.Rel.Long": [float(value) for value in range(100, 120)],
        "Npc1.Rel.Long.Unit": 1.0,
        "Ego.Rel.Side": 0,
        "Npc1.Rel.Side": 0,
        "Road.Type": list(settings.sys.l1.RoadType.enum.values())[0],
        "Road.Curve": 0.0,
        "Junction.Num": 0,
        "Lane.Num": 2,
        settings.sys.l0.cols.route_param: "base",
    }
    for column in hadmap_ids:
        base_row[column] = 1 if column.endswith("Num") else "x"

    rows = []
    for index in range(logic_rows):
        row = base_row.copy()
        row[settings.sys.l0.cols.concreteid] = f"base{index}"
        row[settings.sys.generalized.cols.logicid] = f"Logic{index}"
        rows.append(row)
    return pd.DataFrame(rows)


def run_full(logic: pd.DataFrame, with_map: bool) -> int:
    scene_filter = SceneFilter(store_invalids=False)
    concrete = GeneralizeAll(logic).process()
    concrete = RuleFilter(concrete, scene_filter).process()
    if with_map:
        concrete = VirtualMapper(concrete).process()
    return len(concrete)


def run_stream(logic: pd.DataFrame, batch_size: int, with_map: bool) -> int:
    scene_filter = SceneFilter(store_invalids=False)
    total = 0
    for batch in GeneralizeAll(logic).iter_batches(batch_size):
        batch = RuleFilter(batch, scene_filter).process()
        if batch.empty:
            continue
        if with_map:
            batch = VirtualMapper(batch).process()
        total += len(batch)
    return total


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark excel2asam generalization pipeline")
    parser.add_argument("--mode", choices=["full", "stream"], default="stream")
    parser.add_argument("--concrete-rows", type=int, default=100000)
    parser.add_argument("--batch-size", type=int, default=10000)
    parser.add_argument("--with-map", action="store_true")
    args = parser.parse_args()

    if args.concrete_rows <= 0 or args.batch_size <= 0:
        parser.error("--concrete-rows and --batch-size must be positive")

    logger.remove()
    logger.add(sys.stderr, level="ERROR")

    logic = make_logic_frame(args.concrete_rows)
    start = time.perf_counter()
    with use_settings({"sys": {"naming": "numerical"}}):
        if args.mode == "full":
            processed_rows = run_full(logic, args.with_map)
        else:
            processed_rows = run_stream(logic, args.batch_size, args.with_map)
    elapsed = time.perf_counter() - start

    print(
        json.dumps(
            {
                "mode": args.mode,
                "logic_rows": len(logic),
                "estimated_rows": GeneralizeAll(logic).estimate_row_count(),
                "processed_rows": processed_rows,
                "batch_size": args.batch_size,
                "with_map": args.with_map,
                "seconds": round(elapsed, 3),
                "rows_per_second": round(processed_rows / elapsed) if elapsed else 0,
                "peak_rss_mb": round(peak_rss_mb(), 1),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
