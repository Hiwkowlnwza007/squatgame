@echo off
rem Form Quest - record one player session for the trainer study (see TRAINER_STUDY.md)
rem Usage: double-click, or  trainer_record.cmd PlayerName [extra options]
rem Stops by itself after 10 detected reps (--reps 10); then double-click trainer_export.cmd when all players are done
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: %PY% not found. Create the virtual environment first ^(see README / CLAUDE.md^).
  pause
  exit /b 1
)
set "PNAME=%~1"
if "%PNAME%"=="" set /p PNAME=Player name (letters/numbers, e.g. Somchai): 
if "%PNAME%"=="" (
  echo ERROR: a player name is required.
  pause
  exit /b 1
)
shift
"%PY%" trainer_session.py record --name "%PNAME%" --reps 10 %1 %2 %3 %4 %5 %6 %7 %8 %9
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Recording ended with an error ^(code %RC%^). Read the message above.
  pause
)
exit /b %RC%
