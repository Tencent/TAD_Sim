# excel2asam

Convert Excel scenario definitions into OpenSCENARIO (`.xosc`) and OpenDRIVE
(`.xodr`) files.

## Environment

The project is managed by [`uv`](https://docs.astral.sh/uv/) and supports
CPython 3.9 and newer on Windows and Linux. No fixed Python version is stored
in the repository.

```bash
uv sync --group dev --group build
```

Select a specific interpreter when needed:

```bash
uv sync --python 3.12 --group dev --group build
```

## Native map extension

`hadmap_py` is a Python 3.9 Stable ABI package. The native bridge uses
`Py_LIMITED_API=0x03090000`, so one Windows or Linux artifact supports
CPython 3.9 and later compatible CPython releases.

```bash
uv run --group build python excel2asam/apis/generate_python_by_grpcio.py
uv run --python 3.9 --group build python tools/build_map_sdk_py.py
```

## Run

```bash
uv run python excel2asam/producer.py \
  --input_mode=excel \
  --input_data=tests/testdata/场景语义-虚拟地图-预期成功.xlsm \
  --pathdir_catalogs=tests/testdata/catalogs \
  --pathdir_output=./output
```

## Tests

```bash
uv run pytest tests map_sdk_py/tests --ignore=tests/test_xsd.py
```

After generating scenarios, validate their OpenSCENARIO/OpenDRIVE schemas:

```bash
uv run pytest tests/test_xsd.py --f=./data/scenario
```

## Package

```bash
# Windows
build.bat

# Linux
bash build.sh
```
