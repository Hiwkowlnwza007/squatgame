@echo off
setlocal
set "SQUAT_PYTHON=%USERPROFILE%\Downloads\SquatDetection_Prototype\.venv\Scripts\python.exe"
set "SQUAT_LAUNCHER=%~dp0Tools\run_live_camera.py"
if not "%~1"=="" goto run

echo Select the camera for Unity:
echo   1. Laptop camera - HP Wide Vision HD Camera
echo   2. USB webcam - Cam Mini
echo   Q. Quit
choice /c 12Q /n /m "Press 1, 2, or Q: "
if errorlevel 3 exit /b 0
if errorlevel 2 (
    set "SQUAT_CAMERA=Cam Mini"
) else if errorlevel 1 (
    set "SQUAT_CAMERA=HP Wide Vision HD Camera"
) else (
    exit /b 0
)

call :run --camera-name "%SQUAT_CAMERA%"
exit /b %errorlevel%

:run
if exist "%SQUAT_PYTHON%" (
    "%SQUAT_PYTHON%" -X utf8 -u "%SQUAT_LAUNCHER%" %*
) else (
    py -3.12 -X utf8 -u "%SQUAT_LAUNCHER%" %*
)
set "SQUAT_EXIT=%errorlevel%"
if not "%SQUAT_EXIT%"=="0" pause
exit /b %SQUAT_EXIT%
