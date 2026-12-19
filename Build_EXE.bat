@echo off
setlocal EnableExtensions
 title HuntOverlay - Build EXE

rem Work from the script's directory. Quoted PUSHd handles spaces and parentheses
rem in paths such as "Neuer Ordner (14)". PyInstaller receives relative paths.
pushd "%~dp0"
if errorlevel 1 (
    echo ERROR: Could not open the project folder.
    goto :failed_no_pop
)
set "ROOT=%CD%"
set "DIST=%ROOT%\dist"
set "BUILD=%ROOT%\build"
set "EXE=%DIST%\HuntOverlay.exe"
set "PYTHON="

 echo ========================================
 echo          HuntOverlay EXE Builder
 echo ========================================
 echo.
echo Project folder: "%ROOT%"
echo Output folder:  "%DIST%"
echo.

rem Prefer Python Launcher, then python on PATH.
where py >nul 2>nul
if not errorlevel 1 set "PYTHON=py -3"
if not defined PYTHON (
    where python >nul 2>nul
    if not errorlevel 1 set "PYTHON=python"
)
if not defined PYTHON (
    echo ERROR: Python was not found. Install Python 3.11 or newer.
    goto :failed
)

for /f "tokens=2" %%V in ('%PYTHON% --version 2^>^&1') do set "PYVER=%%V"
echo Using %PYTHON% ^(%PYVER%^) 
%PYTHON% -c "import sys; print('Python executable:', sys.executable); raise SystemExit(0 if sys.version_info >= (3,11) else 1)"
if errorlevel 1 (
    echo ERROR: Python 3.11 or newer is required.
    goto :failed
)

if not exist "HuntOverlay.py" (
    echo ERROR: HuntOverlay.py was not found. Extract the complete ZIP first.
    goto :failed
)
if not exist "data.json" (
    echo ERROR: data.json was not found.
    goto :failed
)
if not exist "poiData.json" (
    echo ERROR: poiData.json was not found.
    goto :failed
)

 echo.
echo Installing build dependencies...
%PYTHON% -m pip install --upgrade pip
if errorlevel 1 goto :failed
%PYTHON% -m pip install --upgrade PySide6 PyInstaller
if errorlevel 1 goto :failed

 echo.
echo Removing old build output...
if exist "%BUILD%" rmdir /s /q "%BUILD%"
if exist "%DIST%" rmdir /s /q "%DIST%"
if exist "HuntOverlay.spec" del /q "HuntOverlay.spec"
mkdir "%DIST%"
if errorlevel 1 goto :failed

 echo.
echo Building executable. This can take several minutes...
rem All input paths are relative to the project folder to avoid CMD/PyInstaller
rem splitting paths containing spaces or parentheses.
%PYTHON% -m PyInstaller --noconfirm --clean --onefile --windowed --name HuntOverlay --icon "myicon.ico" --distpath "dist" --workpath "build" --specpath "." --add-data "data.json;." --add-data "poiData.json;." --add-data "i18n.py;." --collect-all PySide6 "HuntOverlay.py"
if errorlevel 1 goto :failed

if not exist "%EXE%" (
    echo ERROR: PyInstaller finished but the executable was not found:
    echo "%EXE%"
    goto :failed
)

 echo.
echo ========================================
echo BUILD SUCCESSFUL!
echo Executable: "%EXE%"
echo ========================================
echo.
start "" explorer.exe "%DIST%"
echo The dist folder has been opened. Press any key to close this window.
pause >nul
popd
endlocal
exit /b 0

:failed
echo.
echo ========================================
echo BUILD FAILED
echo ========================================
echo The executable was not confirmed.
echo Project folder: "%ROOT%"
echo Expected output: "%EXE%"
echo.
pause
popd
endlocal
exit /b 1

:failed_no_pop
echo Build failed before entering the project folder.
pause
endlocal
exit /b 1
