@echo off
rem Run the newest build from dist\ without installing it (Windows).
cd /d "%~dp0.."
if not exist "dist\TV Cast\TV Cast.exe" (
    echo No app yet. Build one with: py packaging\build_windows.py 1>&2
    exit /b 1
)
start "" /wait "dist\TV Cast\TV Cast.exe" %*
