@echo off
REM Double-click to start Webex Breakout Session Manager. Close this window to quit.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 app.py & exit /b)
where python >nul 2>nul && (python app.py & exit /b)
echo.
echo Python 3 is needed but was not found. Install it from the Microsoft Store or python.org, then try again.
pause
