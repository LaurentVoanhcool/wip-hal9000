@echo off
setlocal EnableExtensions
title VOANH 2027 - installation / mise a jour

rem ===========================================================================
rem  VOANH 2027 - point d'entree unique
rem  1. verifie Python 3.10+ (installe via winget AVEC consentement si absent)
rem  2. cree le venv local .venv
rem  3. telecharge install/ depuis GitHub (ou met a jour si deja present)
rem  4. lance install/install.ps1 (dependances + configs + cle Agnes)
rem  5. demarre le serveur sur http://localhost:2027
rem  Idempotent : relancer = mise a jour, aucune casse.
rem  Journal : logs\install.log
rem ===========================================================================

set "DEST=%~dp0"
if "%DEST:~-1%"=="\" set "DEST=%DEST:~0,-1%"
cd /d "%DEST%"
if not exist "logs" mkdir "logs"
set "LOG=%DEST%\logs\install.log"

echo === VOANH 2027 - %date% %time% === >> "%LOG%"
echo [1/6] Dossier : %DEST%
echo [1/6] Dossier : %DEST% >> "%LOG%"

rem --- garde : serveur deja lance sur le port 2027 ---------------------------
netstat -ano | findstr ":2027" | findstr "LISTENING" >nul
if not errorlevel 1 (
  echo.
  echo  ATTENTION : un VOANH 2027 tourne DEJA sur le port 2027.
  echo  Ferme l ancienne fenetre puis relance voanh2027.bat.
  echo port 2027 deja occupe >> "%LOG%"
  goto :FIN
)

:PYCHECK
rem --- [2/6] Python 3.10+ ----------------------------------------------------
echo [2/6] Verification de Python...
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if "%PY%"=="" python --version >nul 2>&1 && set "PY=python"
if "%PY%"=="" goto :ASK_PYTHON
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if errorlevel 1 (
  echo  Python 3.10+ requis. Version actuelle :
  %PY% --version
  goto :ASK_PYTHON
)
echo        Python OK : %PY%
%PY% --version >> "%LOG%" 2>&1
goto :VENV

:ASK_PYTHON
echo.
echo  Python 3.10+ est introuvable sur cette machine.
set /p CONSENT="  Voulez-vous l'installer maintenant avec winget ? (O/N) : "
if /i "%CONSENT%"=="O" goto :WINGET
if /i "%CONSENT%"=="Y" goto :WINGET
echo  Installation annulee par l'utilisateur. >> "%LOG%"
echo  Installe Python 3 depuis python.org (coche Add to PATH) puis relance.
goto :FIN

:WINGET
echo        Installation de Python via winget...
echo winget install Python.Python.3.12 >> "%LOG%"
winget install --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
  echo  winget a echoue. Installe Python depuis python.org puis relance.
  goto :FIN
)
set "PY=py -3"
%PY% --version >> "%LOG%" 2>&1
goto :VENV

:VENV
rem --- [3/6] Environnement virtuel local -------------------------------------
echo [3/6] Environnement virtuel .venv...
if exist ".venv\Scripts\python.exe" (
  echo        .venv existant conserve.
) else (
  %PY% -m venv .venv
  if errorlevel 1 goto :FAIL_VENV
)
set "VPY=%DEST%\.venv\Scripts\python.exe"

:SOURCES
rem --- [4/6] Sources install/ ------------------------------------------------
echo [4/6] Recuperation des sources install/...
if exist "install\core" (
  echo        install/ existant : mise a jour depuis GitHub...
  powershell -NoProfile -ExecutionPolicy Bypass -File "install\update.ps1" >> "%LOG%" 2>&1
  goto :DEPS
)
where git >nul 2>&1 && goto :GIT_CLONE
goto :ZIP_DL

:GIT_CLONE
git clone --depth 1 --filter=blob:none --sparse https://github.com/LaurentVoanhcool/wip-hal9000 "%TEMP%\voanh2027_src" >> "%LOG%" 2>&1
if errorlevel 1 goto :ZIP_DL
cd /d "%TEMP%\voanh2027_src"
git sparse-checkout set voanh2027/install >> "%LOG%" 2>&1
cd /d "%DEST%"
robocopy "%TEMP%\voanh2027_src\voanh2027\install" "install" /E /NFL /NDL /NJH /NJS >nul
rmdir /s /q "%TEMP%\voanh2027_src"
echo        sources recuperees via git.
goto :DEPS

:ZIP_DL
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol='Tls12'; Invoke-WebRequest -Uri 'https://github.com/LaurentVoanhcool/wip-hal9000/archive/refs/heads/main.zip' -OutFile \"$env:TEMP\voanh2027_main.zip\"" >> "%LOG%" 2>&1
if errorlevel 1 goto :FAIL_DL
powershell -NoProfile -ExecutionPolicy Bypass -Command "Add-Type -AssemblyName System.IO.Compression.FileSystem; if(Test-Path \"$env:TEMP\voanh2027_x\"){Remove-Item \"$env:TEMP\voanh2027_x\" -Recurse -Force}; [IO.Compression.ZipFile]::ExtractToDirectory(\"$env:TEMP\voanh2027_main.zip\", \"$env:TEMP\voanh2027_x\")" >> "%LOG%" 2>&1
if errorlevel 1 goto :FAIL_DL
robocopy "%TEMP%\voanh2027_x\wip-hal9000-main\voanh2027\install" "install" /E /NFL /NDL /NJH /NJS >nul
rmdir /s /q "%TEMP%\voanh2027_x"
del /q "%TEMP%\voanh2027_main.zip" >nul 2>&1
echo        sources recuperees via zip.
echo sources recuperees >> "%LOG%"

:DEPS
rem --- [5/6] install.ps1 : dependances + configs + cle Agnes ------------------
echo [5/6] Dependances et configuration...
if not exist "install\install.ps1" goto :FAIL_DL
rem  (journalisation DIRECTE : aucun pipe, pour que l errorlevel de
rem   powershell soit preserve et qu un echec de pip ne passe plus inapercu)
powershell -NoProfile -ExecutionPolicy Bypass -File "install\install.ps1" -VenvPython "%VPY%" >> "%LOG%" 2>&1
if errorlevel 1 goto :FAIL_DEPS

:START
rem --- [6/6] Demarrage --------------------------------------------------------
echo [6/6] Demarrage de VOANH 2027 sur http://localhost:2027 ...
start "VOANH 2027 navigateur" /min cmd /c "timeout /t 4 /nobreak >nul & start http://localhost:2027"
cd /d "%DEST%\install"
"%VPY%" -m core.main >> "%DEST%\logs\app.log" 2>&1
if errorlevel 1 (
  echo.
  echo  ============================================================
  echo  PROBLEME : le serveur n a pas demarre (port 2027 inaccessible).
  echo  Dernieres lignes du journal logs\app.log :
  echo  ------------------------------------------------------------
  powershell -NoProfile -Command "Get-Content '%DEST%\logs\app.log' -Tail 12"
  echo  ============================================================
  echo fail serveur >> "%LOG%"
  pause
)
goto :FIN

:FAIL_VENV
echo  PROBLEME : creation du venv impossible.
echo fail venv >> "%LOG%"
goto :FIN

:FAIL_DL
echo  PROBLEME : telechargement des sources impossible. Verifie ta connexion.
echo fail download >> "%LOG%"
goto :FIN

:FAIL_DEPS
echo  PROBLEME : installation des dependances impossible (voir logs\install.log).
echo fail deps >> "%LOG%"
goto :FIN

:FIN
echo.
echo  Journal complet : logs\install.log
echo  Pour relancer plus tard : reclique voanh2027.bat (mise a jour automatique).
pause >nul
exit /b 0
