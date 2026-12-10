@echo off
setlocal enabledelayedexpansion
title HAL 9000 ASIMOV - Installation
color 0A

REM =====================================================================
REM  HAL 9000 ASIMOV - Bootstrap idempotent (relançable à volonté)
REM  Télécharge/installe tout : Python, dépendances, Whisper, ffmpeg,
REM  gère les clés API Agnes, puis lance le serveur et ouvre le chat.
REM =====================================================================

set "REPO_URL=https://github.com/LaurentVoanhcool/wip-hal9000.git"
set "SUBDIR=ASIMOV"
set "PYTHON_MIN=3.10"
set "ROOT=%~dp0"
cd /d "%ROOT%"

echo.
echo ============================================================
echo   HAL 9000 ASIMOV - Systeme d'installation avance
echo ============================================================
echo   Dossier : %ROOT%
echo.

REM =====================================================================
REM  ETAPE 1 - Python
REM =====================================================================
echo [1/7] Verification de Python...
set "PY_EXE="
py --version >nul 2>&1 && set "PY_EXE=py"
if not defined PY_EXE python --version >nul 2>&1 && set "PY_EXE=python"
if not defined PY_EXE (
    echo        Python absent. Telechargement de l'installeur...
    curl -L -o python_installer.exe https://www.python.org/ftp/python/3.12.7/python-3.12.7-amd64.exe
    if errorlevel 1 (
        echo        [ERREUR] Telechargement impossible. Installe Python %PYTHON_MIN%+ manuellement.
        pause & exit /b 1
    )
    python_installer.exe /quiet InstallAllUsers=0 PrependPath=1
    del python_installer.exe
    set "PY_EXE=python"
)
%PY_EXE% --version
echo        OK.

REM =====================================================================
REM  ETAPE 2 - Git (pour telecharger les scripts du depot)
REM =====================================================================
echo [2/7] Verification de Git...
set "GIT_OK=0"
git --version >nul 2>&1 && set "GIT_OK=1"
if "%GIT_OK%"=="1" (
    if exist "%SUBDIR%\server.py" (
        echo        Mise a jour des scripts depuis %REPO_URL%...
        git pull --ff-only 2>nul
    ) else (
        echo        Telechargement des scripts depuis %REPO_URL%...
        if not exist "asimov_dl" git clone --depth 1 "%REPO_URL%" asimov_dl
        if exist "asimov_dl\%SUBDIR%" xcopy /E /I /Y "asimov_dl\%SUBDIR%" "%SUBDIR%\" >nul
    )
) else (
    echo        Git absent : telechargement du ZIP via curl...
    curl -L -o asimov_dl.zip https://github.com/LaurentVoanhcool/wip-hal9000/archive/refs/heads/main.zip
    if errorlevel 1 (
        echo        [ERREUR] Telechargement impossible. Verifie la connexion ou installe Git.
        pause & exit /b 1
    )
    powershell -NoProfile -Command "Expand-Archive -Path asimov_dl.zip -DestinationPath asimov_dl_zip -Force"
    if exist "asimov_dl_zip\wip-hal9000-main\%SUBDIR%" xcopy /E /I /Y "asimov_dl_zip\wip-hal9000-main\%SUBDIR%" "%SUBDIR%\" >nul
    del asimov_dl.zip 2>nul
)
if not exist "%SUBDIR%\server.py" (
    echo        [ERREUR] Les scripts n'ont pas pu etre telecharges.
    pause & exit /b 1
)
cd /d "%ROOT%%SUBDIR%" 2>nul || cd /d "%ROOT%"

REM =====================================================================
REM  ETAPE 3 - Venv + dependances (moteur de recherche vocal, galerie...)
REM =====================================================================
echo [3/7] Environnement virtuel et dependances...
if not exist "venv\Scripts\python.exe" (
    %PY_EXE% -m venv venv
    if errorlevel 1 ( echo        [ERREUR] venv impossible. & pause & exit /b 1 )
)
call venv\Scripts\activate.bat
python -m pip install --upgrade pip --quiet
python -m pip install --upgrade --quiet -r requirements.txt
if errorlevel 1 (
    echo        [ERREUR] Installation des dependances echouee. Verifie la connexion.
    pause & exit /b 1
)
echo        Dependances OK : fastapi, uvicorn, httpx, edge-tts, faster-whisper,
echo        pypdf, python-docx, Pillow, python-multipart.

REM Reprise automatique : si un paquet critique manque (installation
REM interrompue, pip partiel...), on l'installe individuellement.
set "MISSING="
python -c "import fastapi" 2>nul || set "MISSING=!MISSING! fastapi"
python -c "import uvicorn" 2>nul || set "MISSING=!MISSING! uvicorn[standard]"
python -c "import httpx" 2>nul || set "MISSING=!MISSING! httpx"
python -c "import edge_tts" 2>nul || set "MISSING=!MISSING! edge-tts"
python -c "import faster_whisper" 2>nul || set "MISSING=!MISSING! faster-whisper"
python -c "import pypdf" 2>nul || set "MISSING=!MISSING! pypdf"
python -c "import docx" 2>nul || set "MISSING=!MISSING! python-docx"
python -c "import PIL" 2>nul || set "MISSING=!MISSING! Pillow"
python -c "import multipart" 2>nul || set "MISSING=!MISSING! python-multipart"
if defined MISSING (
    echo        Paquets manquants detectes, reparation :!MISSING!
    python -m pip install --upgrade!MISSING!
    if errorlevel 1 (
        echo        [ERREUR] Reparation impossible. Verifie la connexion internet.
        pause & exit /b 1
    )
    echo        Reparation OK.
)

REM Pre-telechargement du modele Whisper (reconnaissance vocale, ~500 Mo)
if not exist ".whisper_ready" (
    echo        Pre-telechargement du modele Whisper ^(une fois, 2-3 min^)...
    python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')" 2>nul
    if not errorlevel 1 ( type nul > .whisper_ready & echo        Whisper pret. ) else ( echo        [WARN] Whisper sera telecharge au premier usage vocal. )
)

REM =====================================================================
REM  ETAPE 4 - ffmpeg (concatenation audio)
REM =====================================================================
echo [4/7] Verification de ffmpeg...
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo        ffmpeg absent. Tentative via winget...
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements 2>nul
    where ffmpeg >nul 2>&1 || echo        [WARN] ffmpeg manquant : concat binaire mp3 utilise (fonctionne).
) else (
    echo        ffmpeg present.
)

REM =====================================================================
REM  ETAPE 5 - GESTION DES CLES API AGNES
REM =====================================================================
echo [5/7] Gestion des cles API Agnes AI...
if not exist "api_keys.txt" (
    (
        echo #  HAL 9000 ASIMOV - Cles API Agnes AI
        echo #  UNE cle par ligne. Chaque cle = 1 requete / 30 s.
        echo #  Les cles travaillent EN PARALLELE entre elles.
        echo #  Les lignes commencant par # sont ignorees.
    ) > api_keys.txt
    echo        Fichier api_keys.txt cree.
)
set "KEYCOUNT=0"
for /f "usebackq tokens=* delims=" %%L in (`findstr /R /V "^#" api_keys.txt 2^>nul`) do set /a KEYCOUNT+=1
echo        Cles detectees : !KEYCOUNT!
if !KEYCOUNT! EQU 0 (
    echo.
    echo        >>> Ouvre api_keys.txt et colle tes cles Agnes AI (une par ligne),
    echo        >>> puis relance ce programme ou utilise le menu ci-dessous.
    notepad api_keys.txt
)

:KEYMENU
set /a KEYCOUNT=0
for /f "usebackq tokens=* delims=" %%L in (`findstr /R /V "^#" api_keys.txt 2^>nul`) do set /a KEYCOUNT+=1
echo.
echo   --- Cles API : !KEYCOUNT! active(s) ---
echo   [1] Ajouter / modifier les cles (notepad)
echo   [2] Tester le serveur maintenant
echo   [3] Quitter
choice /C 123 /N /M "Choix : "
if errorlevel 3 goto END
if errorlevel 2 goto LAUNCH
if errorlevel 1 notepad api_keys.txt & goto KEYMENU

REM =====================================================================
REM  ETAPE 6 - Verification rapide
REM =====================================================================
:LAUNCH
echo [6/7] Verification de la configuration...
python -c "import ast,sys; [ast.parse(open(f,encoding='utf-8').read()) for f in ['server.py','keys.py','llm.py','db.py','memory.py','radio.py','imaging.py','birth.py','voice.py','prompts.py']]; print('       Syntaxe OK.')" || ( echo        [ERREUR] Fichiers Python endommages. & pause & exit /b 1 )

REM =====================================================================
REM  ETAPE 7 - Demarrage du serveur
REM =====================================================================
echo [7/7] Demarrage de HAL 9000 ASIMOV...
echo.
echo   >>> Chat    : http://127.0.0.1:8000
echo   >>> Fermer la fenetre pour arreter.
echo.
start "" http://127.0.0.1:8000
python server.py

:END
pause
