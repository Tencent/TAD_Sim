#!/usr/bin/env bash
set -euo pipefail

command -v uv >/dev/null || {
  echo "Error: uv is required. See https://docs.astral.sh/uv/"
  exit 1
}

EXCEL2ASAM_ROOT="$(cd "$(dirname "$0")" && pwd)"
EXCEL2ASAM_PROJECT="$EXCEL2ASAM_ROOT/excel2asam"
EXCEL2ASAM_BUILD="$EXCEL2ASAM_ROOT/build"
EXCEL2ASAM_BUILD_DIST="$EXCEL2ASAM_BUILD/bin"

rm -rf "$EXCEL2ASAM_BUILD"
mkdir -p "$EXCEL2ASAM_BUILD"
cd "$EXCEL2ASAM_ROOT"

UV_PROJECT_ENVIRONMENT="$EXCEL2ASAM_ROOT/.venv-abi3" \
  uv sync --frozen --python 3.9 --group build
UV_PROJECT_ENVIRONMENT="$EXCEL2ASAM_ROOT/.venv-abi3" \
  uv run --no-sync python excel2asam/apis/generate_python_by_grpcio.py
UV_PROJECT_ENVIRONMENT="$EXCEL2ASAM_ROOT/.venv-abi3" \
  uv run --no-sync python tools/build_map_sdk_py.py

PYTHON_ARGS=()
if [[ -n "${UV_PYTHON:-}" ]]; then
  PYTHON_ARGS=(--python "$UV_PYTHON")
fi
uv sync --frozen --group build "${PYTHON_ARGS[@]}"

PYINSTALLER_EXCLUDES=(
  --exclude-module pytest
  --exclude-module _pytest
  --exclude-module pyarrow.tests
  --exclude-module pyarrow.conftest
)

uv run --no-sync pyinstaller --onefile \
  --nowindow \
  --distpath="$EXCEL2ASAM_BUILD_DIST" \
  --specpath="$EXCEL2ASAM_BUILD" \
  --additional-hooks-dir="$EXCEL2ASAM_ROOT/hooks" \
  --add-data="$EXCEL2ASAM_PROJECT/settings.toml:." \
  "${PYINSTALLER_EXCLUDES[@]}" \
  -p "$EXCEL2ASAM_PROJECT" \
  -F "$EXCEL2ASAM_PROJECT/producer.py" \
  -n "excel2asam"
