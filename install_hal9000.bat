@echo off
title HAL 9000 ASIMOV - Redirection
color 0A

echo.
echo   ============================================================
echo      ANCIEN INSTALLATEUR (HAL 9000 V2) - OBSOLETE
echo.
echo      Le projet vit maintenant dans ASIMOV.
echo      Je telecharge le vrai installateur pour toi...
echo   ============================================================
echo.

set "DEST=install_asimov.bat"
set "URL=https://raw.githubusercontent.com/LaurentVoanhcool/wip-hal9000/main/ASIMOV/install_asimov.bat"

where curl >nul 2>&1
if not errorlevel 1 (
    curl -L --max-time 60 -o "%DEST%" "%URL%" 2>nul
) else (
    powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%URL%' -OutFile '%DEST%' -UseBasicParsing" >nul 2>&1
)

if not exist "%DEST%" (
    echo   [ERREUR] Telechargement impossible.
    echo.
    echo   Telecharge-le manuellement dans ce dossier :
    echo   https://github.com/LaurentVoanhcool/wip-hal9000/raw/main/ASIMOV/install_asimov.bat
    echo   puis double-clique sur install_asimov.bat
    echo.
    pause
    exit /b 1
)

echo   Installateur ASIMOV recu. Je le lance...
echo.
call "%DEST%"
