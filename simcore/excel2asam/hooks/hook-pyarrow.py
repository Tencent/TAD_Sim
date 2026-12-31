from __future__ import annotations

from pathlib import Path

from PyInstaller import compat
from PyInstaller.utils.hooks import collect_delvewheel_libs_directory, collect_dynamic_libs

# pandas only uses pyarrow for its Arrow-backed dtypes in excel2asam.
# Keep the core modules and avoid collecting unrelated parquet/flight/data-source APIs.
hiddenimports = [
    "pyarrow._compute",
    "pyarrow._compute_docstrings",
    "pyarrow._generated_version",
    "pyarrow.compute",
    "pyarrow.ipc",
    "pyarrow.lib",
    "pyarrow.pandas_compat",
    "pyarrow.types",
    "pyarrow.util",
    "pyarrow.vendored",
    "pyarrow.vendored.docscrape",
    "pyarrow.vendored.version",
]

binaries = []
for source, destination in collect_dynamic_libs("pyarrow"):
    name = Path(source).name.lower()
    if compat.is_win:
        keep = name in {"arrow.dll", "arrow_compute.dll", "arrow_python.dll"}
    elif compat.is_linux:
        keep = name.startswith(
            (
                "libarrow.so",
                "libarrow_compute.so",
                "libarrow_python.so",
                "libarrow_dataset.so",
                "libarrow_acero.so",
                "libarrow_substrait.so",
                "libparquet.so",
            )
        )
    elif compat.is_darwin:
        keep = name.startswith(
            (
                "libarrow.",
                "libarrow_compute.",
                "libarrow_python.",
                "libarrow_dataset.",
                "libarrow_acero.",
                "libarrow_substrait.",
                "libparquet.",
            )
        )
    else:
        keep = False
    if keep:
        binaries.append((source, destination))

datas = []
if compat.is_win:
    datas, binaries = collect_delvewheel_libs_directory("pyarrow", datas=datas, binaries=binaries)
