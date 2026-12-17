@echo off
rem Personal Tools OS launcher (Windows). Requires Python 3.11+.
setlocal
title Personal Tools OS
cd /d "%~dp0"
echo Starting Personal Tools OS...
echo The browser will open at http://127.0.0.1:8765 in a few seconds.
echo Keep this window open while you use the app. Press Ctrl+C to stop.
echo.
where py >nul 2>nul
if %errorlevel%==0 (
  start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8765"
  py -3 -m ptos serve
) else (
  where python >nul 2>nul
  if %errorlevel%==0 (
    start "" /min cmd /c "timeout /t 3 /nobreak >nul & start http://127.0.0.1:8765"
    python -m ptos serve
  ) else (
    echo Python 3.11 or newer was not found.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
    echo then run this file again.
  )
)
echo.
echo Personal Tools OS stopped. If an error is shown above, screenshot it.
pause
endlocal
