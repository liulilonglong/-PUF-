@echo off
cd /d "%~dp0"
rem Use the same Python version for the dependency check and the application.
py -3.13 -c "import cv2, PIL, pygrabber" >nul 2>&1
if errorlevel 1 (
    echo Installing camera dependencies for Python 3.13...
    py -3.13 -m pip install --user -r requirements-capture.txt
    if errorlevel 1 (
        echo Dependency installation failed.
        pause
        exit /b 1
    )
)
py -3.13 tc_u100_capture.py
if errorlevel 1 pause
