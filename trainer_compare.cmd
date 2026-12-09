@echo off
rem Form Quest - compare the trainer's answers with the program's results
rem Usage: trainer_compare.cmd path\to\trainer_answers.json   (or drag the file onto this icon)
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo ERROR: %PY% not found. Create the virtual environment first.
  pause
  exit /b 1
)
set "ANS=%~1"
if "%ANS%"=="" set /p ANS=Path of trainer_answers.json (drag the file here, then press Enter): 
if "%ANS%"=="" (
  echo ERROR: answers file is required.
  pause
  exit /b 1
)
set "ANS=%ANS:"=%"
"%PY%" trainer_session.py compare --answers "%ANS%"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" echo Compare failed ^(code %RC%^). Read the message above.
pause
exit /b %RC%
