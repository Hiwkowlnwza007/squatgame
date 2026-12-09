@echo off
rem Form Quest - record one player session for the trainer study (see TRAINER_STUDY.md)
rem Usage: double-click (the program asks for the player name), or  trainer_record.cmd PlayerName [extra options]
rem Stops by itself after 10 counted reps (--reps 10). When every player is done, double-click trainer_export.cmd
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: %PY% not found. Create the virtual environment first ^(see README / CLAUDE.md^).
  pause
  exit /b 1
)
if "%~1"=="" (
  "%PY%" trainer_session.py record --reps 10
) else (
  "%PY%" trainer_session.py record --name "%~1" --reps 10 %2 %3 %4 %5 %6 %7 %8 %9
)
set "RC=%ERRORLEVEL%"
echo.
if not "%RC%"=="0" (
  echo === Recording is NOT complete ^(code %RC%^). Read the message above, then run this file again. ===
) else (
  echo === Done. Read the summary above. ===
)
pause
exit /b %RC%
