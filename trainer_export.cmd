@echo off
rem Form Quest - make the folder + zip to send to the trainer (video clip per rep WITH the program's explanation)
rem Uses every REAL session in trainer_study\ (practice sessions are NOT included)
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: %PY% not found. Create the virtual environment first.
  pause
  exit /b 1
)
"%PY%" trainer_session.py export --all %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Export failed ^(code %RC%^). Read the message above.
)
pause
exit /b %RC%
