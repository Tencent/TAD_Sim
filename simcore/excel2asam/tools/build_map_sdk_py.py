#!/usr/bin/env python3
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = PROJECT_ROOT / "map_sdk_py"
BUILD_DIR = SOURCE_DIR / "build" / "abi3"
DESTINATION_DIR = PROJECT_ROOT / "excel2asam" / "map" / "lib"


def run(command: list[str]) -> None:
    print("+", " ".join(command), flush=True)
    env = os.environ.copy()
    if sys.platform != "win32":
        env["PROJ_NEW_API"] = "TRUE"
    subprocess.run(command, check=True, env=env)


def configure() -> None:
    command = [
        "cmake",
        "-S",
        str(SOURCE_DIR),
        "-B",
        str(BUILD_DIR),
        f"-DPython3_EXECUTABLE={sys.executable}",
    ]
    if sys.platform == "win32":
        command.extend(["-G", "Visual Studio 17 2022", "-A", "x64"])
        vcpkg_root = os.environ.get("VCPKG_ROOT")
        if vcpkg_root:
            toolchain = Path(vcpkg_root) / "scripts" / "buildsystems" / "vcpkg.cmake"
            if toolchain.is_file():
                command.append(f"-DCMAKE_TOOLCHAIN_FILE={toolchain}")
    else:
        command.extend(["-G", "Ninja", "-DCMAKE_BUILD_TYPE=Release"])
    run(command)


def build() -> None:
    command = ["cmake", "--build", str(BUILD_DIR), "--parallel"]
    if sys.platform == "win32":
        command.extend(["--config", "Release"])
    run(command)


def deploy() -> None:
    DESTINATION_DIR.mkdir(parents=True, exist_ok=True)
    for stale_pattern in ("*.pyd", "*.dll", "*.so*", "*.lib", "*.exp"):
        for stale in DESTINATION_DIR.glob(stale_pattern):
            stale.unlink()

    if sys.platform == "win32":
        library_dir = BUILD_DIR / "lib" / "Release"
        runtime_dir = BUILD_DIR / "bin" / "Release"
        source_dirs = (library_dir, runtime_dir)
        patterns = ("*.pyd", "*.dll")
    else:
        source_dirs = (BUILD_DIR / "lib",)
        patterns = ("*.so", "*.so.*")

    copied = set()
    for source_dir in source_dirs:
        for pattern in patterns:
            for source in source_dir.glob(pattern):
                if source.name.lower().startswith("python"):
                    continue
                destination = DESTINATION_DIR / source.name
                shutil.copy2(source, destination)
                copied.add(destination)
                print(f"deployed {source} -> {destination}")
    if not copied:
        raise RuntimeError(f"no native artifacts found under {BUILD_DIR}")


def main() -> None:
    configure()
    build()
    deploy()


if __name__ == "__main__":
    main()
