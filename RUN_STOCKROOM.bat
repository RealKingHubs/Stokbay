@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
  py app.py
  goto :finished
)

where python >nul 2>nul
if %errorlevel%==0 (
  python app.py
  goto :finished
)

echo Python was not found.
echo Install Python 3.9 or newer from https://www.python.org/downloads/windows/
echo During setup, enable "Add python.exe to PATH", then run this file again.
pause
exit /b 1

:finished
if not %errorlevel%==0 echo Stockroom stopped with an error. Read the message above.
pause
