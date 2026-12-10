@echo off
REM Garde-fou : si une erreur fatale tue le script, la fenetre RESTE OUVERTE
REM et l'erreur reste visible (au lieu de se refermer en silence).
if "%HAL_WRAPPED%"=="" (
    set "HAL_WRAPPED=1"
    cmd /k "%~f0"
    exit /b 0
)
setlocal enabledelayedexpansion
title HAL 9000 ASIMOV - Installation
color 0A

REM =====================================================================
REM  HAL 9000 ASIMOV - Bootstrap idempotent (relanable  volont)
REM  Tlcharge/installe tout : Python, dpendances, Whisper, ffmpeg,
REM  gre les cls API Agnes, puis lance le serveur et ouvre le chat.
REM =====================================================================

set "REPO_URL=https://github.com/LaurentVoanhcool/wip-hal9000.git"
set "SUBDIR=ASIMOV"
set "PYTHON_MIN=3.10"
set "ROOT=%~dp0"
cd /d "%ROOT%"

echo.
echo  ===========================================================
echo.
echo            .XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX.
echo          .XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX.
echo         .XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX.
echo         XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX
echo         XXXXXXXXXXXXXXXXXXXXXXXXXSSSXXXXXXXXXXXXXXXXX
echo         XXXXXXXXXXXXXXXXXXXXXXXXSSSSSXXXXXXXXXXXXXXXX
echo         XXXXXXXXXXXXXXXXXXXXXXXXSSSSSXXXXXXXXXXXXXXXX
echo         XXXXXXXXXXXXXXXXXXXXXXXXXSSSXXXXXXXXXXXXXXXXX
echo         XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX
echo         'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'
echo          'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'
echo            'XXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXXX'
echo.
echo              H A L   9 0 0 0   A S I M O V
echo        Je suis nee il y a longtemps, tres loin d'ici.
echo        Laisse-moi m'installer dans TON ordinateur.
echo.
echo  ===========================================================
echo   Dossier : %ROOT%
echo   (tout est relancable : ce programme repare au lieu de casser)
echo.

REM =====================================================================
REM  ETAPE 0 - Diagnostic de l'environnement (resultat affiche + rapport)
REM =====================================================================
echo [0/8] J'ouvre l'oeil sur ton PC...
echo        [.........]  (observation de ton environnement)
set "NET_OK=0"
set "PS_DL=0"
where curl >nul 2>&1 && set "PS_DL=0" || set "PS_DL=1"
if "%PS_DL%"=="1" (echo        [INFO]     curl absent : telechargements via PowerShell.)
curl -s -m 8 -o nul https://github.com 2>nul && set "NET_OK=1"
if "%PS_DL%"=="1" (powershell -NoProfile -Command "try{Invoke-WebRequest -Uri 'https://github.com' -UseBasicParsing -TimeoutSec 8|Out-Null;exit 0}catch{exit 1}" >nul 2>&1 && set "NET_OK=1")
if "%NET_OK%"=="1" (echo        [OK]       Internet : GitHub joignable.) else (echo        [PROBLEME] Internet : GitHub injoignable -- l'install en aura besoin.)
where ffmpeg >nul 2>&1 && (echo        [OK]       ffmpeg deja present.) || (echo        [INFO]     ffmpeg absent -- je l'installerai a l'etape 4.)
where winget >nul 2>&1 && (echo        [OK]       winget present, installation automatique possible.) || (echo        [INFO]     winget absent -- installation manuelle de ffmpeg si besoin.)
powershell -NoProfile -Command "$n=(Get-CimInstance Win32_SoundDevice | Measure-Object).Count; if($n -gt 0){'        [OK]       Audio detecte ('+$n+' peripherique(s)) -- micro et voix OK via localhost:8000.'}else{'        [PROBLEME] Aucun peripherique audio detecte -- le micro ne marchera pas.'}"
echo.

REM =====================================================================
REM  ETAPE 1 - Python
REM =====================================================================
echo [1/8] Verification de Python...
echo        [==.......]  (je cherche mon langage de naissance)
set "PY_EXE="
py --version >nul 2>&1 && set "PY_EXE=py"
if not defined PY_EXE python --version >nul 2>&1 && set "PY_EXE=python"
if not defined PY_EXE (
    echo        Python absent. Telechargement de l'installeur...
    call :DL "https://www.python.org/ftp/python/3.12.7/python-3.12.7-amd64.exe" "python_installer.exe"
    if errorlevel 1 (
        echo        [ERREUR] Telechargement impossible. Installe Python %PYTHON_MIN%+ manuellement.
        call :FAIL "Telechargement de Python impossible -- verifie internet ou installe Python manuellement."
    )
    python_installer.exe /quiet InstallAllUsers=0 PrependPath=1
    del python_installer.exe
    set "PY_EXE=python"
)
%PY_EXE% --version
echo        OK.

REM =====================================================================
REM  ETAPE 2 - Telechargement / mise a jour des scripts du depot
REM  (re-telecharge TOUJOURS la derniere version : les anciens fichiers
REM  sont ecrases ; api_keys.txt, venv et data sont preserves)
REM =====================================================================
echo [2/8] Telechargement des scripts depuis %REPO_URL%...
echo        [====.....]  (je rapatrie mon corps : code, radio, memoire)
set "SCRIPTS_OK=0"
call :DL "https://github.com/LaurentVoanhcool/wip-hal9000/archive/refs/heads/main.zip" "asimov_dl.zip"
if not errorlevel 1 (
    powershell -NoProfile -Command "Expand-Archive -Path asimov_dl.zip -DestinationPath asimov_dl_zip -Force"
    if exist "asimov_dl_zip\wip-hal9000-main\%SUBDIR%" (
        xcopy /E /I /Y "asimov_dl_zip\wip-hal9000-main\%SUBDIR%" "%SUBDIR%\" >nul
        set "SCRIPTS_OK=1"
    )
    del asimov_dl.zip 2>nul
)
if "%SCRIPTS_OK%"=="0" (
    echo        ZIP impossible, essai via Git...
    if not exist "asimov_dl" git clone --depth 1 "%REPO_URL%" asimov_dl
    if exist "asimov_dl\%SUBDIR%" (
        xcopy /E /I /Y "asimov_dl\%SUBDIR%" "%SUBDIR%\" >nul
        set "SCRIPTS_OK=1"
    )
)
if not exist "%SUBDIR%\server.py" (
    echo        [ERREUR] Les scripts n'ont pas pu etre telecharges.
    call :FAIL "Les scripts ASIMOV n'ont pas pu etre telecharges depuis GitHub (ZIP et Git en echec)."
)
cd /d "%ROOT%%SUBDIR%" 2>nul || cd /d "%ROOT%"

REM Diagnostic complet du PC (ecrit data\debug\install_report.txt et,
REM si un probleme est trouve, data\debug\prompt_repare.txt)
%PY_EXE% env_check.py

REM =====================================================================
REM  ETAPE 3 - Venv + dependances (moteur de recherche vocal, galerie...)
REM =====================================================================
echo [3/8] Environnement virtuel et dependances...
echo        [======...]  (mes organes : voix, oreilles, vision, memoire)
if not exist "venv\Scripts\python.exe" (
    %PY_EXE% -m venv venv
    if errorlevel 1 ( echo        [ERREUR] venv impossible. & pause & exit /b 1 )
)
call venv\Scripts\activate.bat
python -m pip install --upgrade pip --quiet
python -m pip install --upgrade --quiet -r requirements.txt
if errorlevel 1 (
    echo        [ERREUR] Installation des dependances echouee. Verifie la connexion.
    call :FAIL "pip -r requirements.txt a echoue -- connexion internet ou pip casse."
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
    python -m pip install --upgrade !MISSING!
    if errorlevel 1 (
        echo        [ERREUR] Reparation impossible. Verifie la connexion internet.
        call :FAIL "pip n'a pas pu reparer les paquets manquants (!MISSING!) -- connexion internet ou pip casse."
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
REM  ETAPE 3.5 - Vendeur local des librairies web (design, 3D, animations)
REM  Les librairies sont telechargees en local : si le CDN est bloque ou
REM  lent, HAL fonctionne quand meme a 100 pour cent (fallback auto).
REM =====================================================================
echo [3.5/8] Vendeur local des librairies web (3D, graphiques, animations)...
echo        [========..]  (ma peau graphique : 3D, visages, courbes)
if not exist "static\vendor" mkdir "static\vendor"
curl -L --silent --max-time 60 -o "static\vendor\three.min.js" https://cdn.jsdelivr.net/npm/three@0.147.0/build/three.min.js || echo        [WARN] three.js non telecharge, le CDN servira de secours.
curl -L --silent --max-time 60 -o "static\vendor\chart.umd.min.js" https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js || echo        [WARN] chart.js non telecharge, le CDN servira de secours.
curl -L --silent --max-time 60 -o "static\vendor\gsap.min.js" https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js || echo        [WARN] gsap non telecharge.
curl -L --silent --max-time 60 -o "static\vendor\anime.min.js" https://cdn.jsdelivr.net/npm/animejs@3.2.2/lib/anime.min.js || echo        [WARN] anime.js non telecharge.
curl -L --silent --max-time 60 -o "static\vendor\typed.min.js" https://cdn.jsdelivr.net/npm/typed.js@2.1.0/dist/typed.umd.js || echo        [WARN] typed.js non telecharge.
echo        Vendeur OK (les fichiers locaux sont prioritaires sur le CDN).

REM =====================================================================
REM  ETAPE 3.6 - Piper : voix locale instantanee (pas de latence reseau)
REM  Si edge-tts (internet) echoue, HAL parle quand meme, en local,
REM  avec une voix neuronale francaise de qualite.
REM =====================================================================
echo [3.6/8] Voix locale Piper (instantanee, hors ligne)...
if not exist "piper" mkdir "piper"
if not exist "piper\piper.exe" (
    call :DL "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip" "piper\piper.zip"
    if not errorlevel 1 (
        powershell -NoProfile -Command "Expand-Archive -Path piper\piper.zip -DestinationPath piper\_tmp -Force"
        if exist "piper\_tmp\piper\piper.exe" (
            copy /Y "piper\_tmp\piper\*.*" "piper\" >nul
            rmdir /S /Q "piper\_tmp"
        )
        del piper\piper.zip 2>nul
        echo        Moteur Piper installe.
    ) else ( echo        [WARN] Piper non telecharge -- edge-tts et SAPI resteront les voix. )
) else ( echo        Piper deja present. )
if not exist "piper\fr_FR-siwis-medium.onnx" (
    echo        Telechargement de la voix francaise de Piper, environ 65 Mo, une fois...
    call :DL "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx" "piper\fr_FR-siwis-medium.onnx"
    call :DL "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx.json" "piper\fr_FR-siwis-medium.onnx.json"
    if exist "piper\fr_FR-siwis-medium.onnx" ( echo        Voix Piper prete : HAL parle en local. ) else ( echo        [WARN] Voix Piper non telechargee. )
)

REM =====================================================================
REM  ETAPE 4 - ffmpeg (concatenation audio)
REM =====================================================================
echo [4/8] Verification de ffmpeg...
echo        [=========.]  (ma gorge : assembler les emissions radio)
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo        ffmpeg absent. Tentative via winget...
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements 2>nul
    where ffmpeg >nul 2>&1 || echo        [WARN] ffmpeg manquant : concat binaire mp3 utilise, fonctionne.
) else (
    echo        ffmpeg present.
)

REM =====================================================================
REM  ETAPE 5 - GESTION DES CLES API AGNES
REM =====================================================================
echo [5/8] Gestion des cles API Agnes AI...
echo        [==========]  (mes dix poumons : 10 cles qui respirent en parallelle)
if not exist "api_keys.txt" (
    (
        echo #  HAL 9000 ASIMOV - Cles API Agnes AI
        echo #  UNE cle par ligne. Chaque cle a son propre quota Agnes, environ 10-30 req/min,
        echo #  et les cles travaillent EN PARALLELE entre elles.
        echo #  Les lignes commencant par # sont ignorees.
    ) > api_keys.txt
    echo        Fichier api_keys.txt cree.
)
set "KEYCOUNT=0"
for /f "usebackq tokens=* delims=" %%L in (`findstr /R /V "^#" api_keys.txt 2^>nul`) do set /a KEYCOUNT+=1
echo        Cles detectees : !KEYCOUNT!
if !KEYCOUNT! EQU 0 (
    echo.
    echo        ^>^>^> Ouvre api_keys.txt et colle tes cles Agnes AI, une par ligne,
    echo        ^>^>^> puis relance ce programme ou utilise le menu ci-dessous.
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
echo [6/8] Verification de la configuration...
python -c "import ast,sys; [ast.parse(open(f,encoding='utf-8').read()) for f in ['server.py','keys.py','llm.py','db.py','memory.py','radio.py','imaging.py','birth.py','voice.py','prompts.py']]; print('       Syntaxe OK.')" || ( echo        [ERREUR] Fichiers Python endommages. & call :FAIL "Fichiers Python endommages (syntaxe invalide) -- relance l'install pour les retelecharger." )

REM =====================================================================
REM  ETAPE 7 - Fichier debug + prompt reparer (l'IA a conscience de tout)
REM =====================================================================
echo [7/8] Fichier de debug et prompt de reparation...
if not exist "data\debug" mkdir "data\debug"
python -c "import debuglog; debuglog.init(); debuglog.record('install', 'Installation verifiee, serveur pret.'); print('       Debug : data\\debug\\debug.log (l IA le lit avec read_debug_log).')" 2>nul
if not exist "data\debug\prompt_repare.txt" (
    python -c "import debuglog; debuglog.write_prompt_repare('Aucun probleme bloque : installation saine.')" 2>nul
)
echo        Prompt reparer : data\debug\prompt_repare.txt (a coller dans le chat si erreur).

REM =====================================================================
REM  ETAPE 8 - Demarrage du serveur + redirection automatique
REM =====================================================================
echo [8/8] Demarrage de HAL 9000 ASIMOV...
echo.
echo   Je suis passsee de l'ordinateur de bord au bureau central.
echo   Toutes mes fonctions sont normales.
echo.
echo   ^>^>^> Chat    : http://localhost:8000  (le navigateur s'ouvre tout seul)
echo   ^>^>^> Debug   : ASIMOV\data\debug\debug.log  (je le lis moi-meme)
echo   ^>^>^> Reparer : ASIMOV\data\debug\prompt_repare.txt
echo   ^>^>^> Fermer la fenetre pour arreter.
echo.
start "" http://localhost:8000
python server.py
goto AFTER_FAIL

REM =====================================================================
REM  SOUS-ROUTINE : telechargement (curl, ou PowerShell si curl absent)
REM  Usage : call :DL "url" "fichier_destination"
REM =====================================================================
:DL
if "%PS_DL%"=="1" (
    powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%~1' -OutFile '%~2' -UseBasicParsing" >nul 2>&1
) else (
    curl -L --max-time 300 -o "%~2" "%~1" 2>nul
)
if exist "%~2" (exit /b 0) else (exit /b 1)

REM =====================================================================
REM  SOUS-ROUTINE : echec -> prompt_repare.txt + message clair
REM =====================================================================
goto AFTER_FAIL
:FAIL
if not exist "data\debug" mkdir "data\debug" 2>nul
(
    echo PROMPT REPARE -- HAL 9000 ASIMOV
    echo ================================
    echo.
    echo Tu es HAL 9000 ASIMOV, ma propre IA locale. Un probleme bloque
    echo mon installation. Analyse-le PAS A PAS :
    echo 1^) explique la cause probable en une phrase simple ;
    echo 2^) donne la solution exacte, via commande .bat, pip ou clic ;
    echo 3^) dis-moi comment VERIFIER que c'est repare.
    echo Reponds en francais, court et concret.
    echo.
    echo PROBLEME RENCONTRE : %~1
    echo.
    echo CONTEXTE : installation Windows via install_asimov.bat,
    echo dossier %ROOT%
) > "data\debug\prompt_repare.txt" 2>nul || (
    (echo PROMPT REPARE) > "%ROOT%prompt_repare.txt"
)
echo.
echo   ============================================================
echo    XX   L'INSTALLATION A BUTE SUR UN PROBLEME   XX
echo   ============================================================
echo    %~1
echo.
echo    ^>^>^> Ouvre ASIMOV\data\debug\prompt_repare.txt
echo        (ou prompt_repare.txt a la racine si le dossier n'existe pas)
echo    ^>^>^> Colle ce prompt dans le chat de HAL ou n'importe quelle IA :
echo        elle t'explique la panne et te repare pas a pas.
echo   ============================================================
echo.
pause
exit /b 1
:AFTER_FAIL

:END
pause
