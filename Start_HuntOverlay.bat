@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem Install the runtime dependency if it is missing, then launch without a console.
set "PYTHON="
where python >nul 2>nul
if not errorlevel 1 set "PYTHON=python"
if not defined PYTHON (
    where py >nul 2>nul
    if not errorlevel 1 set "PYTHON=py -3"
)
if not defined PYTHON (
    echo Python 3 was not found. Install Python 3.11 or newer and enable Add Python to PATH.
    pause
    exit /b 1
)

%PYTHON% -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo Installing PySide6...
    %PYTHON% -m pip install --user PySide6
    if errorlevel 1 (
        pause
        exit /b 1
    )
)

where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw HuntOverlay.py
    exit /b 0
)
rem Direct .py launch detaches its console at startup as a fallback.
%PYTHON% HuntOverlay.py
endlocal
