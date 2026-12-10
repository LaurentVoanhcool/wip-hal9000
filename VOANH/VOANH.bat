@echo off
REM ============================================================
REM   V O A N H  -  noyau modulaire + plugins
REM   Chat texte + audio, memoire, agent maitre, avatars,
REM   et un dossier plugins/ que tu actives un par un.
REM   Ce fichier installe tout, tout seul. Rien d'autre a faire.
REM ============================================================
setlocal EnableExtensions
if "%VOANH_WRAPPED%"=="" (
    set "VOANH_WRAPPED=1"
    cmd /k "%~f0"
    exit /b 0
)
cd /d "%~dp0"
title VOANH - noyau modulaire

echo.
echo   +------------------------------------------+
echo   ^|   V O A N H   -   noyau + plugins        ^|
echo   ^|   chat, memoire, agent, avatars          ^|
echo   ^|   plugins : active, teste, cree          ^|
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
set "RAW=https://raw.githubusercontent.com/LaurentVoanhcool/wip-hal9000/main/VOANH"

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
REM  ETAPE 2 - Environnement virtuel + dependances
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
echo        OK : fastapi, uvicorn, httpx, edge-tts, python-multipart.

REM ------------------------------------------------------------
REM  ETAPE 3 - Telechargement du noyau + des plugins
REM ------------------------------------------------------------
echo [3/6] Telechargement de VOANH : noyau + 12 plugins...
if not exist "voanh" mkdir "voanh"
if not exist "voanh\plugins" mkdir "voanh\plugins"
for %%D in (actualites archive charts coach codex documents forge galerie isac naissance radio sources) do (
    if not exist "voanh\plugins\%%D" mkdir "voanh\plugins\%%D"
)
setlocal EnableDelayedExpansion
set "FILES=server.py index.html"
for %%D in (actualites archive charts coach codex documents forge galerie isac naissance radio sources) do (
    set "FILES=!FILES! plugins/%%D/manifest.json plugins/%%D/plugin.py"
)
set /a N=0
for %%F in (!FILES!) do (
    set "DEST=voanh\%%F"
    set "DEST=!DEST:/=\!"
    call :DL "%RAW%/%%F" "!DEST!"
    if errorlevel 1 (
        echo        [ERREUR] %%F non telecharge. Verifie internet.
        endlocal
        goto :END_FAIL
    )
    set /a N+=1
)
endlocal & echo        OK : 26 fichiers telecharges - noyau + 12 plugins.

REM ------------------------------------------------------------
REM  ETAPE 4 - Cles API Agnes
REM ------------------------------------------------------------
echo [4/6] Cles API Agnes AI...
setlocal EnableDelayedExpansion
if exist "voanh\api_keys.txt" (
    for /f %%A in ('find /c /v "" ^< "voanh\api_keys.txt"') do set "KEYCOUNT=%%A"
    echo        Cles detectees : !KEYCOUNT! dans voanh\api_keys.txt
) else if exist "ASIMOV\api_keys.txt" (
    copy /Y "ASIMOV\api_keys.txt" "voanh\api_keys.txt" >nul
    echo        Cles recuperees de ton installation ASIMOV.
) else if exist "jarvix\api_keys.txt" (
    copy /Y "jarvix\api_keys.txt" "voanh\api_keys.txt" >nul
    echo        Cles recuperees de ton installation JARVIX.
) else (
    type nul > "voanh\api_keys.txt"
    echo        Aucune cle trouvee : tu pourras les coller dans la page web,
    echo        bouton engrenage en haut a droite.
)
endlocal

REM ------------------------------------------------------------
REM  ETAPE 5 - Lancement
REM ------------------------------------------------------------
echo [5/6] Demarrage de VOANH...
echo.
echo   +------------------------------------------+
echo   ^|  VOANH tourne sur http://localhost:8000  ^|
echo   ^|  Laisse cette fenetre ouverte.           ^|
echo   ^|  Pour eteindre : ferme cette fenetre.    ^|
echo   +------------------------------------------+
echo.
echo   Onglets : Chat, Memoire, Agent, Plugins, Avatars, Admin.
echo   Commence par l'onglet Plugins : active CE QUE TU VEUX, un par un.
echo.
start "" http://localhost:8000
cd voanh
"..\venv\Scripts\python.exe" server.py
echo.
echo  VOANH s'est arrete. Lis les derniers messages ci-dessus.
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
