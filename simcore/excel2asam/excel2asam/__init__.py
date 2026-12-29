#!/usr/bin/env python3
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    CURRENT_PATH_PY = Path(getattr(sys, "_MEIPASS", "."))
    PATHDIR_BINARY = CURRENT_PATH_PY
else:
    CURRENT_PATH_PY = Path(__file__).resolve().parent
    PATHDIR_BINARY = CURRENT_PATH_PY / "map" / "lib"
_RUNTIME_READY = False
_DLL_DIRECTORY_HANDLES = []


def _preload_windows_vc_runtime() -> None:
    if sys.platform != "win32":
        return
    system_root = os.environ.get("SYSTEMROOT")
    if not system_root:
        return
    system32 = Path(system_root) / "System32"
    for filename in ("MSVCP140.dll", "VCRUNTIME140.dll", "VCRUNTIME140_1.dll"):
        path = system32 / filename
        if path.is_file():
            ctypes.CDLL(str(path))


def _native_library_paths() -> list[Path]:
    if sys.platform == "win32":
        paths = PATHDIR_BINARY.glob("*.dll")
        excluded_prefixes = ("python", "hadmap_py", "_hadmap_native")
    elif sys.platform.startswith("linux"):
        paths = PATHDIR_BINARY.glob("*.so*")
        excluded_prefixes = ("libpython", "hadmap_py", "_hadmap_native")
    else:
        return []
    return sorted(
        path
        for path in paths
        if not path.is_symlink() and not path.name.lower().startswith(excluded_prefixes)
    )


def ensure_runtime_ready() -> None:
    global _RUNTIME_READY
    if _RUNTIME_READY:
        return

    _preload_windows_vc_runtime()
    if sys.platform == "win32" and PATHDIR_BINARY.is_dir():
        _DLL_DIRECTORY_HANDLES.append(os.add_dll_directory(str(PATHDIR_BINARY)))

    pending = set(_native_library_paths())
    errors = {}
    while pending:
        loaded_any = False
        for path in sorted(pending):
            try:
                ctypes.CDLL(str(path))
            except OSError as error:
                errors[path] = error
                continue
            pending.remove(path)
            errors.pop(path, None)
            loaded_any = True
        if not loaded_any:
            break

    if pending:
        details = "; ".join(f"{path.name}: {errors[path]}" for path in sorted(pending))
        raise RuntimeError(f"Failed to preload native libraries from {PATHDIR_BINARY}: {details}")
    _RUNTIME_READY = True


ensure_runtime_ready()
