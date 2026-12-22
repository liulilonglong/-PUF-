@echo off
cd /d "%~dp0"
py -3.13 tc_u100_browser_capture.py
if errorlevel 1 pause
