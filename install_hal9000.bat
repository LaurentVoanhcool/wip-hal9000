@echo off
setlocal enabledelayedexpansion
title HAL 9000 V2 - Installation
color 0C

REM =====================================================================
REM  HAL 9000 V2 - Bootstrap idempotent
REM  Relancable à volonté : ne refait que ce qui manque.
REM =====================================================================

REM ---------- CONFIGURATION (à personnaliser) ----------
REM Laisse CHANGE_ME si tu as déjà les fichiers en local.
set "REPO_URL=https://github.com/CHANGE_ME/hal9000.git"
set "PYTHON_MIN=3.10"
REM -----------------------------------------------------

cd /d "%~dp0"
set "ROOT=%CD%"

echo.
echo ==================================================
echo   HAL 9000 V2 - Systeme d'installation avance
echo ==================================================
echo   Dossier : %ROOT%
echo.

REM =====================================================================
REM  ETAPE 1 - Python
REM =====================================================================
echo [1/8] Verification de Python...

set "PY_EXE="
py --version >nul 2>&1
if %errorlevel%==0 (
    set "PY_EXE=py"
) else (
    python --version >nul 2>&1
    if %errorlevel%==0 (
        set "PY_EXE=python"
    )
)

if "%PY_EXE%"=="" (
    echo.
    echo [ERREUR] Python introuvable.
    echo          Installe Python %PYTHON_MIN%+ depuis https://www.python.org/
    echo          Pendant l'installation, coche "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

for /f "tokens=2" %%V in ('%PY_EXE% --version 2^>^&1') do set "PY_VER=%%V"
echo        Python detecte : %PY_VER%  (via %PY_EXE%)

REM =====================================================================
REM  ETAPE 2 - Git (optionnel mais recommande)
REM =====================================================================
echo.
echo [2/8] Verification de Git...

set "HAS_GIT=0"
git --version >nul 2>&1
if %errorlevel%==0 (
    set "HAS_GIT=1"
    for /f "tokens=3" %%V in ('git --version') do echo        Git detecte : %%V
) else (
    echo        Git absent. Le clone/pull sera desactive.
    echo        (Telecharge Git si tu veux : https://git-scm.com/download/win)
)

REM =====================================================================
REM  ETAPE 3 - Clone / pull du depot
REM =====================================================================
echo.
echo [3/8] Recuperation du code...

if not exist "server.py" (
    REM Le code n'est pas present : on tente le clone
    if "%REPO_URL%"=="https://github.com/CHANGE_ME/hal9000.git" (
        echo        [ATTENTION] server.py absent et REPO_URL non configure.
        echo.
        echo        Deux options :
        echo          A^) Place les fichiers HAL manuellement dans ce dossier
        echo             puis relance ce script.
        echo          B^) Edite install_hal9000.bat, remplace REPO_URL
        echo             par l'URL de ton depot, puis relance.
        echo.
        pause
        exit /b 1
    )
    if "%HAS_GIT%"=="0" (
        echo        [ERREUR] Git necessaire pour cloner, mais absent.
        pause
        exit /b 1
    )
    echo        Clonage depuis %REPO_URL%...
    git clone "%REPO_URL%" .
    if errorlevel 1 (
        echo        [ERREUR] Clone echoue. Verifie l'URL et ta connexion.
        pause
        exit /b 1
    )
    echo        Clone termine.
) else (
    REM Code deja present : pull si .git existe
    if exist ".git" (
        if "%HAS_GIT%"=="1" (
            echo        Depot deja present, mise a jour ^(git pull^)...
            git pull --quiet
            if errorlevel 1 (
                echo        [WARN] Pull echoue. Le code actuel reste utilise.
            ) else (
                echo        Pull OK.
            )
        ) else (
            echo        Code present, mais Git absent : pas de pull.
        )
    ) else (
        echo        Code present ^(pas de .git^) : pas de pull.
    )
)

REM =====================================================================
REM  ETAPE 4 - Venv
REM =====================================================================
echo.
echo [4/8] Environnement virtuel Python...

if not exist "venv\Scripts\python.exe" (
    echo        Creation du venv...
    %PY_EXE% -m venv venv
    if errorlevel 1 (
        echo        [ERREUR] Creation du venv impossible.
        pause
        exit /b 1
    )
    echo        Venv cree.
) else (
    echo        Venv deja present.
)

call venv\Scripts\activate.bat

REM =====================================================================
REM  ETAPE 5 - Dependances Python
REM =====================================================================
echo.
echo [5/8] Installation des dependances ^(patience, ~1-3 min^)...

if not exist "requirements.txt" (
    echo        [ATTENTION] requirements.txt absent. Install inline.
    python -m pip install --upgrade pip --quiet
    python -m pip install --quiet fastapi "uvicorn[standard]" httpx edge-tts faster-whisper openai numpy python-multipart
    python -m pip install --quiet "av<19"
) else (
    python -m pip install --upgrade pip --quiet
    python -m pip install --quiet -r requirements.txt
)

if errorlevel 1 (
    echo        [ERREUR] Installation des dependances echouee.
    echo                 Verifie ta connexion internet.
    pause
    exit /b 1
)
echo        Dependances installees.

REM Pre-telechargement du modele Whisper (une seule fois, ~500 Mo)
if not exist ".whisper_small_installed" (
    echo        Verification du modele Whisper ^(peut prendre 2-3 min^)...
    python -c "from faster_whisper import WhisperModel; WhisperModel('small', device='cpu', compute_type='int8')" 2>nul
    if errorlevel 1 (
        echo        [WARN] Whisper non pre-charge. Il le sera au 1er usage.
    ) else (
        type nul > .whisper_small_installed
        echo        Whisper pret.
    )
)

REM =====================================================================
REM  ETAPE 6 - Dossiers et fichiers
REM =====================================================================
echo.
echo [6/8] Dossiers et fichiers de travail...

for %%D in (audio_out audio_warmup audio_radio audio_installation generated_images vj_assets plugins knowledge_seed) do (
    if not exist "%%D" (
        mkdir "%%D"
        echo        Cree : %%D\
    )
)

if not exist "plugins\__init__.py" (
    type nul > "plugins\__init__.py"
)

if not exist "api_keys.txt" (
    (
        echo # ============================================================
        echo #  HAL 9000 V2 - Cles API Agnes AI
        echo # ============================================================
        echo #
        echo # Format : une cle par ligne.
        echo # Optionnel : ajoute des metadonnees apres un # :
        echo #   sk-xxxx  # account:acc1  types:text,image
        echo #
        echo # Recommandation : 10 comptes separes = 200 RPM texte + 200 RPM image.
        echo # Ne JAMAIS commit ce fichier sur Git.
        echo #
        echo # ============================================================
    ) > api_keys.txt
    echo        Cree : api_keys.txt ^(vide, a remplir^)
)

if not exist "config.json" (
    (
        echo {
        echo   "fast_prompt": "Tu es HAL 9000.",
        echo   "voice": "fr-FR-DeniseNeural",
        echo   "voice_male": "fr-FR-HenriNeural",
        echo   "voice_female": "fr-FR-DeniseNeural",
        echo   "model": "agnes-3.0-flash",
        echo   "mode": "fast"
        echo }
    ) > config.json
    echo        Cree : config.json
)

if not exist ".gitignore" (
    (
        echo api_keys.txt
        echo .key_cache/
        echo config.json
        echo hall_memory.db
        echo hall_memory.db-journal
        echo audio_out/
        echo audio_warmup/
        echo audio_radio/
        echo audio_installation/
        echo generated_images/
        echo vj_assets/
        echo knowledge_seed/
        echo piper_voices/
        echo venv/
        echo __pycache__/
        echo *.pyc
        echo .whisper_small_installed
        echo debug_report.txt
        echo .DS_Store
        echo Thumbs.db
    ) > .gitignore
    echo        Cree : .gitignore
)

REM =====================================================================
REM  ETAPE 7 - Diagnostic rapide + verification des cles
REM =====================================================================
echo.
echo [7/8] Diagnostic rapide...

if exist "debug.py" (
    python debug.py --no-api --quiet
    set "DBG_ERRS=%errorlevel%"
    if "%DBG_ERRS%"=="0" (
        echo        Diagnostic OK ^(0 erreur^).
    ) else (
        echo        [WARN] %DBG_ERRS% probleme^(s^) detecte^(s^). Voir debug_report.txt.
    )
) else (
    echo        debug.py absent, skip.
)

REM Verifier qu'il y a au moins une cle dans api_keys.txt
set "KEY_COUNT=0"
for /f "usebackq tokens=*" %%L in (`findstr /R /V "^#" api_keys.txt 2^>nul`) do (
    if not "%%L"=="" set /a KEY_COUNT+=1
)

if %KEY_COUNT% LSS 1 (
    echo.
    echo        ============================================
    echo        [ATTENTION] Aucune cle API configuree.
    echo        ============================================
    echo.
    echo        Ouvre le fichier api_keys.txt qui vient d'etre cree,
    echo        ajoute tes cles Agnes AI ^(une par ligne^), sauvegarde,
    echo        puis reviens ici et appuie sur une touche.
    echo.
    echo        ^(10 comptes separes = 200 RPM texte + 200 RPM image^)
    echo.
    pause
    notepad api_keys.txt
    echo.
    echo        Verification apres saisie...
    python debug.py --no-api --quiet
) else (
    echo        %KEY_COUNT% cle^(s^) API detectee^(s^).
)

REM =====================================================================
REM  ETAPE 8 - Lancement
REM =====================================================================
echo.
echo [8/8] Lancement de HAL 9000 V2...

REM Tuer un ancien serveur s'il tourne deja
tasklist /FI "WINDOWTITLE eq HALL9000_Server*" 2>nul | find /I "cmd.exe" >nul
if not errorlevel 1 (
    echo        Ancien serveur detecte, fermeture...
    taskkill /FI "WINDOWTITLE eq HALL9000_Server*" /F >nul 2>&1
    timeout /t 2 /nobreak >nul
)

REM Detecter si l'installation a deja ete faite
set "INSTALL_DONE=1"
python -c "from installation import is_installation_done; import sys; sys.exit(0 if is_installation_done() else 1)" 2>nul
if errorlevel 1 set "INSTALL_DONE=0"

start "HALL9000_Server" cmd /k "call venv\Scripts\activate.bat && python server.py"

echo        Attente du demarrage ^(5 sec^)...
timeout /t 5 /nobreak >nul

REM Ouvrir le navigateur sur la bonne page
set "CHROME=C:\Program Files\Google\Chrome\Application\chrome.exe"
if not exist "!CHROME!" set "CHROME=C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
if not exist "!CHROME!" set "CHROME="

if "%INSTALL_DONE%"=="0" (
    set "URL=http://localhost:8000/install"
    echo.
    echo ==================================================
    echo   PREMIERE NAISSANCE DE HAL 9000
    echo ==================================================
    echo   La naissance dure environ 5 minutes.
    echo   Tu peux soumettre tes infos a tout moment.
    echo ==================================================
) else (
    set "URL=http://localhost:8000/"
    echo.
    echo ==================================================
    echo   HAL 9000 V2 EST PRET
    echo ==================================================
    echo   Interface : http://localhost:8000/
    echo ==================================================
)

if defined CHROME (
    start "" "!CHROME!" "!URL!"
) else (
    start "" "!URL!"
)

echo.
pause
endlocal