@echo off
setlocal enabledelayedexpansion

where /q uv
if errorlevel 1 (
    echo Error: uv is required. See https://docs.astral.sh/uv/
    exit /b 1
)

set "EXCEL2ASAM_ROOT=%~dp0"
set "EXCEL2ASAM_ROOT=%EXCEL2ASAM_ROOT:~0,-1%"
set "EXCEL2ASAM_PROJECT=%EXCEL2ASAM_ROOT%\excel2asam"
set "EXCEL2ASAM_BUILD=%EXCEL2ASAM_ROOT%\build"
set "EXCEL2ASAM_BUILD_DIST=%EXCEL2ASAM_BUILD%\bin\Release"

if exist "%EXCEL2ASAM_BUILD%" rmdir /s /q "%EXCEL2ASAM_BUILD%"
mkdir "%EXCEL2ASAM_BUILD%"

cd /d "%EXCEL2ASAM_ROOT%"

set "UV_PROJECT_ENVIRONMENT=%EXCEL2ASAM_ROOT%\.venv-abi3"
uv sync --frozen --python 3.9 --group build
if errorlevel 1 exit /b %errorlevel%
uv run --no-sync python excel2asam\apis\generate_python_by_grpcio.py
if errorlevel 1 exit /b %errorlevel%
uv run --no-sync python tools\build_map_sdk_py.py
if errorlevel 1 exit /b %errorlevel%
set "UV_PROJECT_ENVIRONMENT="

set "PYTHON_ARGS="
if defined UV_PYTHON set "PYTHON_ARGS=--python %UV_PYTHON%"
uv sync --frozen --group build %PYTHON_ARGS%
if errorlevel 1 exit /b %errorlevel%

set "EXCEL2ASAM_PYINSTALLER_EXCLUDES=--exclude-module pytest --exclude-module _pytest --exclude-module pyarrow.tests --exclude-module pyarrow.conftest"

uv run --no-sync pyinstaller --onefile ^
    --nowindow ^
    --distpath="%EXCEL2ASAM_BUILD_DIST%" ^
    --specpath="%EXCEL2ASAM_BUILD%" ^
    --additional-hooks-dir="%EXCEL2ASAM_ROOT%\hooks" ^
    --add-data="%EXCEL2ASAM_PROJECT%\settings.toml:." ^
    %EXCEL2ASAM_PYINSTALLER_EXCLUDES% ^
    -p "%EXCEL2ASAM_PROJECT%" ^
    -F "%EXCEL2ASAM_PROJECT%\producer.py" ^
    -n "excel2asam"
if errorlevel 1 exit /b %errorlevel%

cd /d "%EXCEL2ASAM_ROOT%"
endlocal
