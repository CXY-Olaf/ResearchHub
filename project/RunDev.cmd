@echo off
setlocal
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
pushd "%~dp0.."
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0scripts\run.py"
) else (
    python "%~dp0scripts\run.py"
)
popd
