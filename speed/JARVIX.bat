@echo off
REM ============================================================
REM   J A R V I X  -  IA locale ultra-minimaliste
REM   Un chat texte + audio, 10 avatars, reflexion en 2 temps.
REM   Pas de naissance, pas d'options : juste la base, rapide.
REM   Tout s'installe depuis ce fichier. Rien d'autre a faire.
REM ============================================================
setlocal EnableExtensions
if "%JARVIX_WRAPPED%"=="" (
    set "JARVIX_WRAPPED=1"
    cmd /k "%~f0"
    exit /b 0
)
cd /d "%~dp0"
title JARVIX - IA locale minimaliste

echo.
echo   +------------------------------------------+
echo   ^|   J A R V I X   -   edition vitesse      ^|
echo   ^|   chat texte + audio, 10 avatars         ^|
echo   ^|   reflexion : brouillon, controle, final ^|
echo   +------------------------------------------+
echo.
echo   Dossier : %CD%
echo.

REM ------------------------------------------------------------
REM  Detection telechargement : curl sinon PowerShell
REM ------------------------------------------------------------
set "PS_DL=0"
curl --version >nul 2>&1
if errorlevel 1 set "PS_DL=1"
set "RAW=https://raw.githubusercontent.com/LaurentVoanhcool/wip-hal9000/main/speed/jarvix"

REM ------------------------------------------------------------
REM  ETAPE 1 - Python
REM ------------------------------------------------------------
echo [1/6] Verification de Python...
set "PY_EXE="
py -3 --version >nul 2>&1
if not errorlevel 1 set "PY_EXE=py -3"
if "%PY_EXE%"=="" (
    python --version >nul 2>&1
    if not errorlevel 1 set "PY_EXE=python"
)
if "%PY_EXE%"=="" (
    echo        [ERREUR] Python introuvable. Installe Python 3.10+ depuis python.org
    echo        puis relance ce fichier. Coche Add to PATH pendant l'installation.
    goto :END_FAIL
)
%PY_EXE% --version
echo        OK.

REM ------------------------------------------------------------
REM  ETAPE 2 - Environnement virtuel + 5 paquets, c'est tout
REM ------------------------------------------------------------
echo [2/6] Environnement virtuel et dependances...
if not exist "venv\Scripts\python.exe" (
    %PY_EXE% -m venv venv
    if errorlevel 1 (
        echo        [ERREUR] Creation du venv impossible.
        goto :END_FAIL
    )
)
call "venv\Scripts\activate.bat"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet fastapi uvicorn httpx edge-tts python-multipart
if errorlevel 1 (
    echo        [ERREUR] Installation des paquets impossible. Verifie internet.
    goto :END_FAIL
)
echo        OK : fastapi, uvicorn, httpx, edge-tts.

REM ------------------------------------------------------------
REM  ETAPE 3 - Telechargement du programme, 2 fichiers
REM ------------------------------------------------------------
echo [3/6] Telechargement de JARVIX...
if not exist "jarvix" mkdir "jarvix"
call :DL "%RAW%/server.py" "jarvix\server.py"
if errorlevel 1 (
    echo        [ERREUR] server.py non telecharge. Verifie internet.
    goto :END_FAIL
)
call :DL "%RAW%/index.html" "jarvix\index.html"
if errorlevel 1 (
    echo        [ERREUR] index.html non telecharge. Verifie internet.
    goto :END_FAIL
)
echo        OK : server.py + index.html.

REM ------------------------------------------------------------
REM  ETAPE 4 - Cles API Agnes
REM ------------------------------------------------------------
echo [4/6] Cles API Agnes AI...
setlocal EnableDelayedExpansion
if exist "jarvix\api_keys.txt" (
    for /f %%A in ('find /c /v "" ^< "jarvix\api_keys.txt"') do set "KEYCOUNT=%%A"
    echo        Cles detectees : !KEYCOUNT! dans jarvix\api_keys.txt
) else (
    if exist "..\ASIMOV\api_keys.txt" (
        copy /Y "..\ASIMOV\api_keys.txt" "jarvix\api_keys.txt" >nul
        echo        Cles recuperees de ton installation ASIMOV.
    ) else (
        type nul > "jarvix\api_keys.txt"
        echo        Aucune cle trouvee : tu pourras les coller dans la page web.
    )
)
endlocal

REM ------------------------------------------------------------
REM  ETAPE 5 - Lancement
REM ------------------------------------------------------------
echo [5/6] Demarrage de JARVIX...
echo.
echo   +------------------------------------------+
echo   ^|  JARVIX tourne sur http://localhost:8000 ^|
echo   ^|  Laisse cette fenetre ouverte.           ^|
echo   ^|  Pour eteindre : ferme cette fenetre.    ^|
echo   +------------------------------------------+
echo.
start "" http://localhost:8000
cd jarvix
"..\venv\Scripts\python.exe" server.py
echo.
echo  JARVIX s'est arrete. Lis les derniers messages ci-dessus.
echo  Si tu vois une erreur, copie-la et colle-la dans le chat de HAL.
goto :END_FAIL

REM ------------------------------------------------------------
REM  SOUS-ROUTINE : telechargement curl ou PowerShell
REM ------------------------------------------------------------
:DL
if "%PS_DL%"=="1" (
    powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%~1' -OutFile '%~2' -UseBasicParsing" >nul 2>&1
) else (
    curl -L --max-time 120 -o "%~2" "%~1" 2>nul
)
if exist "%~2" (exit /b 0) else (exit /b 1)

:END_FAIL
echo.
pause
