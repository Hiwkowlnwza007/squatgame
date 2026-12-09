@echo off
rem Form Quest - record one player for trainer study SET 2 (saved in trainer_study_2, separate from trainer_study)
rem Double-click (asks the player name), or: trainer_record_set2.cmd PlayerName [--source 1]
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: %PY% not found. Create the virtual environment first.
  pause
  exit /b 1
)
if "%~1"=="" (
  "%PY%" trainer_session.py record --reps 10 --out-dir trainer_study_2
) else (
  "%PY%" trainer_session.py record --name "%~1" --reps 10 --out-dir trainer_study_2 %2 %3 %4 %5 %6 %7 %8 %9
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
