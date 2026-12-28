@echo off
setlocal
cd /d "%~dp0"
if not exist ".packages\tkinterdnd2\__init__.py" (
    call Setup.cmd
    if errorlevel 1 goto failed
)
if not exist ".ready" (
    call Setup.cmd
    if errorlevel 1 goto failed
)
py -3.14 -I scan.py
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo Photo Scanner could not start.
pause
exit /b 1
