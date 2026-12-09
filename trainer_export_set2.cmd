@echo off
rem Form Quest - export trainer study SET 2 (reads trainer_study_2, writes the zip there)
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: %PY% not found. Create the virtual environment first.
  pause
  exit /b 1
)
"%PY%" trainer_session.py export --study-dir trainer_study_2 %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Export failed ^(code %RC%^). Read the message above.
)
pause
exit /b %RC%
