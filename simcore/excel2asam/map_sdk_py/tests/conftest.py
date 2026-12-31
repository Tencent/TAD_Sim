from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PROJECT_ROOT))

vcpkg_root = os.environ.get("VCPKG_ROOT")
if vcpkg_root and not os.environ.get("PROJ_DATA"):
    candidate = Path(vcpkg_root) / "installed" / "x64-windows" / "share" / "proj"
    if candidate.is_dir():
        os.environ["PROJ_DATA"] = str(candidate)
        os.environ["PROJ_LIB"] = str(candidate)

from excel2asam.map.lib import hadmap_py  # noqa: E402

sys.modules.setdefault("hadmap_py", hadmap_py)
