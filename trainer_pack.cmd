@echo off
rem Form Quest - build the blind-review pack for the trainer from all REAL sessions in trainer_study\
rem (practice sessions recorded from video clips are NOT included)
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: %PY% not found. Create the virtual environment first.
  pause
  exit /b 1
)
"%PY%" trainer_session.py pack --all %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Pack failed ^(code %RC%^). Read the message above.
)
pause
exit /b %RC%
