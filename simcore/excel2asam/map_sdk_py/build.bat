@echo off
setlocal

pushd "%~dp0"
uv run --group build python "..\tools\build_map_sdk_py.py"
set "RESULT=%ERRORLEVEL%"
popd

exit /b %RESULT%
