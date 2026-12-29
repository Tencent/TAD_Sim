#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
uv run --group build python ../tools/build_map_sdk_py.py
