@echo off
setlocal EnableExtensions
title SUPERMAN - installation
cd /d "%~dp0"

echo.
echo  ==========================================
echo    S U P E R M A N   -   installation
echo    Atelier IA local complet, sans Ollama
echo  ==========================================
echo.
echo  Open WebUI + Text-Generation-WebUI + agents AutoGen
echo  + scraping : Scrapy, Trafilatura, Newspaper3k, SeleniumBase
echo  Cles API Agnes : c EST TOI qui les colle, jamais dans le repo.
echo.

set "PY312=https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
set "GIT_EXE=https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/Git-2.56.1.2-64-bit.exe"
set "TGWEBUI_FALLBACK=https://github.com/oobabooga/text-generation-webui/releases/download/v4.9/textgen-portable-4.9-windows-cpu.zip"

echo [1/8] Verification de Python 3.12...
py -3.12 --version >nul 2>&1
if not errorlevel 1 goto :PY_FOUND_PY
where python >nul 2>&1
if errorlevel 1 goto :PY_INSTALL
python -c "import sys; exit(0 if sys.version_info[:2]==(3,12) else 1)" >nul 2>&1
if not errorlevel 1 goto :PY_FOUND_SYS
:PY_INSTALL
echo        Python 3.12 absent - telechargement silencieux depuis python.org...
powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -Uri $env:PY312 -OutFile $env:TEMP\python312.exe"
if errorlevel 1 goto :FAIL_PY
echo        installation silencieuse - quelques minutes...
"%TEMP%\python312.exe" /quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=1 /norestart
if errorlevel 1 goto :FAIL_PY
del "%TEMP%\python312.exe" >nul 2>&1
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%PY%" goto :PY_GO
set "PY=%ProgramFiles%\Python312\python.exe"
if exist "%PY%" goto :PY_GO
goto :FAIL_PY
:PY_FOUND_PY
set "PY=py -3.12"
goto :PY_GO
:PY_FOUND_SYS
set "PY=python"
:PY_GO
%PY% --version
echo        OK.

echo [2/8] Verification de Git...
git --version >nul 2>&1
if not errorlevel 1 goto :GIT_OK
echo        Git absent - installation silencieuse...
where winget >nul 2>&1
if errorlevel 1 goto :GIT_DIRECT
winget install --id Git.Git -e --silent --accept-package-agreements --accept-source-agreements
if not errorlevel 1 goto :GIT_OK
:GIT_DIRECT
echo        winget indisponible ou echec - telechargement direct...
powershell -NoProfile -Command "[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -Uri $env:GIT_EXE -OutFile $env:TEMP\git_setup.exe"
if errorlevel 1 goto :FAIL_GIT
"%TEMP%\git_setup.exe" /VERYSILENT /NORESTART
if errorlevel 1 goto :FAIL_GIT
del "%TEMP%\git_setup.exe" >nul 2>&1
set "PATH=%PATH%;%ProgramFiles%\Git\cmd"
git --version >nul 2>&1
if errorlevel 1 goto :FAIL_GIT
:GIT_OK
git --version
echo        OK.

echo [3/8] Environnements virtuels separes - venv_ui + venv ...
if not exist "venv_ui\Scripts\python.exe" %PY% -m venv venv_ui
if errorlevel 1 goto :FAIL_VENV
if not exist "venv\Scripts\python.exe" %PY% -m venv venv
if errorlevel 1 goto :FAIL_VENV
:DEPS
set "VUI=%~dp0venv_ui\Scripts\python.exe"
set "VPY=%~dp0venv\Scripts\python.exe"
"%VUI%" -m pip install --upgrade pip >nul 2>&1
"%VPY%" -m pip install --upgrade pip >nul 2>&1

echo [4/8] Open WebUI - interface de chat principale - venv_ui...
"%VUI%" -m pip show open-webui >nul 2>&1
if not errorlevel 1 goto :OWUI_OK
"%VUI%" -m pip install open-webui
if errorlevel 1 goto :FAIL_OWUI
:OWUI_OK
echo        OK.

echo [5/8] AutoGen - framework d agents IA - venv...
"%VPY%" -m pip show pyautogen >nul 2>&1
if not errorlevel 1 goto :AG_OK
"%VPY%" -m pip install pyautogen==0.2.32
if errorlevel 1 goto :FAIL_PIP
:AG_OK
echo        OK - autogen 0.2.32, l API classique avec module autogen.

echo [6/8] Scraping : Scrapy, Trafilatura, Newspaper3k, SeleniumBase...
"%VPY%" -c "import scrapy, trafilatura, newspaper, seleniumbase" >nul 2>&1
if not errorlevel 1 goto :SCRAPE_OK
"%VPY%" -m pip install scrapy trafilatura newspaper3k seleniumbase "lxml[html-clean]"
if errorlevel 1 goto :FAIL_PIP
:SCRAPE_OK
"%VPY%" -c "import scrapy, trafilatura, newspaper, seleniumbase" >nul 2>&1
if errorlevel 1 goto :FAIL_PIP
echo        OK - les 4 frameworks de scraping sont prets.

echo [7/8] Text-Generation-WebUI - interface alternative...
if exist "text-generation-webui\start_windows.bat" goto :TGW_OK
if exist "textgen_portable.zip" goto :TGW_UNZIP
echo        je cherche la derniere version portable windows sur GitHub...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$u=$env:TGWEBUI_FALLBACK; try{ $r=Invoke-RestMethod 'https://api.github.com/repos/oobabooga/text-generation-webui/releases/latest'; $a=$r.assets | Where-Object { $_.name -like 'textgen-portable-*-windows-cpu.zip' -and $_.name -notlike '*ik-*' } | Select-Object -First 1; if($a){ $u=$a.browser_download_url } }catch{}; [Net.ServicePointManager]::SecurityProtocol='Tls12'; Write-Host ('        telechargement : '+$u); Invoke-WebRequest -Uri $u -OutFile 'textgen_portable.zip'"
if errorlevel 1 goto :FAIL_TGW
:TGW_UNZIP
echo        extraction - 3 a 5 minutes...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -Path 'textgen_portable.zip' -DestinationPath 'text-generation-webui' -Force"
if errorlevel 1 goto :FAIL_TGW
del textgen_portable.zip >nul 2>&1
if exist "text-generation-webui\start_windows.bat" goto :TGW_OK
for /d %%d in ("text-generation-webui\*") do if exist "%%d\start_windows.bat" set "TGWDIR=%%d"
if defined TGWDIR (
    xcopy /E /I /Y "%TGWDIR%" "text-generation-webui" >nul
    rmdir /s /q "%TGWDIR%"
)
:TGW_OK
if not exist "text-generation-webui\start_windows.bat" goto :FAIL_TGW
echo        OK.

echo [8/8] Cles API Agnes - c est TOI qui les mets...
if exist "api_keys.txt" goto :KEYS_OK
echo # Colle ici tes cles API Agnes, une par ligne. > api_keys.txt
echo # Ce fichier est ignore par git - il ne part JAMAIS sur GitHub. >> api_keys.txt
:KEYS_OK
start notepad api_keys.txt
echo        notepad ouvert : colle tes cles Agnes, une par ligne, enregistre, ferme.
echo        - chat Agnes : https://apihub.agnes-ai.com/v1/chat/completions
echo        - images     : https://apihub.agnes-ai.com/v1/images/generations
echo        - AutoGen utilise ces cles via un client OpenAI-compatible.

echo.
echo  ==========================================
echo    SUPERMAN est installe.
echo  ==========================================
echo.
echo   DEMARRAGE :
echo     - Open WebUI            : venv_ui\Scripts\open-webui serve
echo       puis http://localhost:8080
echo       connecte-le a Agnes : Settings -^> Connections -^> OpenAI API
echo       URL http://apihub.agnes-ai.com/v1 + une de tes cles.
echo     - Text-Generation-WebUI : text-generation-webui\start_windows.bat
echo       puis http://localhost:7860
echo     - AutoGen et scraping   : scripts Python avec venv\Scripts\python.exe
echo.
echo   Aucune cle n est embarquee dans ce depot : elles vivent uniquement
echo   dans api_keys.txt, sur TON disque.
echo.
echo   Relancer ce fichier plus tard : il verifie, repare, ne casse rien.
echo.
choice /c ON /m "Lancer Open WebUI maintenant ? O pour oui, N pour non"
if errorlevel 2 goto :FIN
start "" http://localhost:8080
"%VUI%" -m open_webui.serve
goto :FIN

:FAIL_PY
echo.
echo  PROBLEME : Python 3.12 n a pas pu etre installe.
echo  Telecharge-le manuellement : %PY312%
goto :FIN_ERR
:FAIL_GIT
echo.
echo  PROBLEME : Git n a pas pu etre installe.
echo  Telecharge-le manuellement : %GIT_EXE%
goto :FIN_ERR
:FAIL_VENV
echo.
echo  PROBLEME : creation du venv impossible.
goto :FIN_ERR
:FAIL_OWUI
echo.
echo  PROBLEME : open-webui n a pas pu s installer via pip.
echo  Relance ce fichier : il reprendra ou il s etait arrete.
goto :FIN_ERR
:FAIL_PIP
echo.
echo  PROBLEME : un paquet pip n a pas pu s installer.
echo  Relance ce fichier : il reprendra ou il s etait arrete.
goto :FIN_ERR
:FAIL_TGW
echo.
echo  PROBLEME : Text-Generation-WebUI non telecharge.
echo  Verifie ta connexion ou telecharge manuellement :
echo  %TGWEBUI_FALLBACK%
goto :FIN_ERR
:FIN_ERR
echo.
pause >nul
exit /b 1
:FIN
echo.
pause >nul
exit /b 0
