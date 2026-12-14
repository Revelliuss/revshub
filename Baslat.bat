@echo off
title Revs Hub v1.0
cd /d "%~dp0"

set PY_CMD=
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set PY_CMD=py -3
    goto RUN_HUB
)

python -c "import sys" >nul 2>&1
if not errorlevel 1 (
    set PY_CMD=python
    goto RUN_HUB
)

echo [HATA] Python 3 bulunamadi!
pause
exit /b 1

:RUN_HUB
%PY_CMD% main.py %*
