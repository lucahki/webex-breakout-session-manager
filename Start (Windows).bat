@echo off
REM Double-click to start Webex Breakout Session Manager. Close this window to quit.
setlocal
cd /d "%~dp0"
if not exist "app.py" goto :nozip

REM Use the first Python 3.8+ that really runs. (The "python" that Windows ships when Python
REM isn't installed only opens the Microsoft Store, so finding it with "where" isn't enough.)
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=python"
if not defined PY python3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul && set "PY=python3"
if not defined PY goto :nopython

REM Everything from here to "exit" is read in one go, so the app can update this file while it runs.
(
  %PY% app.py
  if errorlevel 1 (
    echo.
    echo The app stopped because of an error. The messages above say why.
    pause
  )
  exit /b
)

:nopython
echo.
echo Python 3.8 or newer is needed but was not found.
echo Install it from python.org or the Microsoft Store, then double-click this file again.
echo.
pause
exit /b 1

:nozip
echo.
echo app.py was not found next to this file.
echo If you opened the .zip file directly: right-click the .zip, choose "Extract All...",
echo then double-click "Start (Windows).bat" in the extracted folder.
echo.
pause
exit /b 1
