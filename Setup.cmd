@echo off
setlocal
cd /d "%~dp0"
py -3.14 -I -c "import sys; assert sys.maxsize > 2**32" >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.14 x64 with the Python launcher and Tcl/Tk.
    exit /b 1
)
where uv >nul 2>&1
if errorlevel 1 (
    py -3.14 -I -m pip install --disable-pip-version-check --only-binary=:all: --upgrade --target .packages -r requirements.txt
) else (
    uv pip install --python 3.14 --target .packages -r requirements.txt
)
if errorlevel 1 exit /b 1
py -3.14 -I scan.py --setup
if errorlevel 1 exit /b 1
echo Setup complete. Open Start Scanner.cmd.
