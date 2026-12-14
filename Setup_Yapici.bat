@echo off
title Revs Hub v1.0 - Kurulum Paketi Derleyici
setlocal EnableDelayedExpansion

echo ======================================================================
echo   REVS HUB v1.0 - ONEDIR + INNO SETUP 6 KURULUM DERLEYICI
echo ======================================================================
echo.

cd /d "%~dp0"

echo [1/4] Python kontrol ediliyor...
set PY_CMD=

py -3 -c "import sys; print(sys.version)" >nul 2>&1
if not errorlevel 1 (
    set PY_CMD=py -3
    goto PY_FOUND
)

python -c "import sys; print(sys.version)" >nul 2>&1
if not errorlevel 1 (
    set PY_CMD=python
    goto PY_FOUND
)

echo [HATA] Python 3 bulunamadi!
exit /b 1

:PY_FOUND
echo [OK] Python: %PY_CMD%

echo.
echo [2/4] PyInstaller (--onedir) ile Revs_Hub.exe derleniyor...
if exist "build" rmdir /s /q "build" >nul 2>&1
if exist "dist\Revs_Hub" rmdir /s /q "dist\Revs_Hub" >nul 2>&1
if not exist "release" mkdir "release"

%PY_CMD% -W ignore -m PyInstaller --noconfirm --clean "Revs_Hub.spec"
if errorlevel 1 (
    echo [HATA] PyInstaller derlemesi basarisiz oldu!
    exit /b 1
)

if not exist "dist\Revs_Hub\Revs_Hub.exe" (
    echo [HATA] dist\Revs_Hub\Revs_Hub.exe olusturulamadi!
    exit /b 1
)
echo [OK] dist\Revs_Hub\Revs_Hub.exe hazir.

echo.
echo [3/4] Inno Setup 6 (ISCC.exe) kontrol ediliyor...
set ISCC_EXE=
for %%P in (
    "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
    "%ProgramFiles%\Inno Setup 6\ISCC.exe"
    "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
) do (
    if exist %%P (
        set ISCC_EXE=%%~P
        goto ISCC_FOUND
    )
)

where iscc >nul 2>&1
if not errorlevel 1 (
    for /f "delims=" %%I in ('where iscc') do (
        set ISCC_EXE=%%I
        goto ISCC_FOUND
    )
)

echo [HATA] Inno Setup 6 (ISCC.exe) bulunamadi!
exit /b 1

:ISCC_FOUND
echo [OK] Inno Setup 6: "%ISCC_EXE%"

echo.
echo [4/4] Revs_Hub_Setup.exe gecici dizinde derleniyor...
set "ISCC_OUT=%TEMP%\revs_iscc_out_revshub"
set "SETUP_NAME=Revs_Hub_Setup.exe"
if exist "%ISCC_OUT%" rmdir /s /q "%ISCC_OUT%" >nul 2>&1
mkdir "%ISCC_OUT%"

"%ISCC_EXE%" /O"%ISCC_OUT%" "installer\Revs_Hub.iss"
if errorlevel 1 (
    echo [HATA] Inno Setup derlemesi basarisiz oldu!
    rmdir /s /q "%ISCC_OUT%" >nul 2>&1
    exit /b 1
)

if not exist "%ISCC_OUT%\%SETUP_NAME%" (
    echo [HATA] Gecici kurulum paketi olusturulamadi: "%ISCC_OUT%\%SETUP_NAME%"
    rmdir /s /q "%ISCC_OUT%" >nul 2>&1
    exit /b 1
)

echo [BILGI] %SETUP_NAME% release\ klasorune guvenle tasiniyor...
set MOVE_OK=0
for /L %%A in (1,1,10) do (
    if !MOVE_OK! EQU 0 (
        move /Y "%ISCC_OUT%\%SETUP_NAME%" "release\%SETUP_NAME%" >nul 2>&1
        if not errorlevel 1 (
            set MOVE_OK=1
        ) else (
            copy /Y "%ISCC_OUT%\%SETUP_NAME%" "release\%SETUP_NAME%" >nul 2>&1
            if not errorlevel 1 (
                del /F /Q "%ISCC_OUT%\%SETUP_NAME%" >nul 2>&1
                set MOVE_OK=1
            ) else (
                echo [BEKLE] release\%SETUP_NAME% kilitli ^(Drive/Defender^), tekrar deneniyor ^(%%A/10^)...
                ping -n 2 127.0.0.1 >nul
            )
        )
    )
)

rmdir /s /q "%ISCC_OUT%" >nul 2>&1

if !MOVE_OK! EQU 1 if exist "release\%SETUP_NAME%" (
    for %%F in ("release\%SETUP_NAME%") do set SETUP_SIZE=%%~zF
    echo.
    echo ======================================================================
    echo   BASARILI: release\%SETUP_NAME% ^(!SETUP_SIZE! bayt^)
    echo ======================================================================
    exit /b 0
) else (
    echo [HATA] release\%SETUP_NAME% tasinamadi ^(10 deneme sonrasi dosya kilitli^)!
    exit /b 1
)
