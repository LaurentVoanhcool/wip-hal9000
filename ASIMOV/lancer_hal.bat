@echo off
rem ============================================================
rem   HAL 9000 ASIMOV - Demarrage propre
rem   Utilise le venv (avec voix + oreille), pas le Python global.
rem   Double-clique ce fichier pour demarrer HAL.
rem ============================================================
setlocal
cd /d "%~dp0"

if "%HAL_WRAPPED%"=="" (
    set "HAL_WRAPPED=1"
    cmd /k "%~f0"
    exit /b 0
)

echo.
echo  +--------------------------------------------+
echo  ^|   HAL 9000 ASIMOV - allumage des organes   ^|
echo  +--------------------------------------------+
echo.

if not exist "venv\Scripts\python.exe" (
    echo  [PROBLEME] Aucun venv trouve dans ASIMOV\venv.
    echo  ^>^>^> Relance install_asimov.bat une fois : il cree tout.
    echo.
    pause
    goto :eof
)

echo  [OK] Environnement virtuel : venv\Scripts\python.exe
echo  [..] Demarrage du serveur sur http://localhost:8000
echo  ^>^>^> Laisse cette fenetre OUVERTE pendant que HAL tourne.
echo  ^>^>^> Pour eteindre HAL : ferme simplement cette fenetre.
echo.

start "" http://localhost:8000
"venv\Scripts\python.exe" server.py

echo.
echo  HAL s'est eteint. Fenetre de garde ouverte : tu peux lire les
echo  derniers messages d'erreur avant de fermer.
echo.
pause
