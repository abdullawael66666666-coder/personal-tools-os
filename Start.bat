@echo off
rem Personal Tools OS launcher (Windows). Requires Python 3.11+.
setlocal
cd /d "%~dp0"
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 -m ptos serve
) else (
  where python >nul 2>nul
  if %errorlevel%==0 (
    python -m ptos serve
  ) else (
    echo Python 3.11 or newer was not found.
    echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH",
    echo then run this file again.
    pause
  )
)
endlocal
