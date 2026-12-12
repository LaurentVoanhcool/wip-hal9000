# VOANH 2027 - mise a jour des sources (appelle par voanh2027.bat quand
# install/ existe deja). Non destructif : data\ et logs\ jamais touches.

$ErrorActionPreference = "Stop"
$Root    = Split-Path -Parent $MyInvocation.MyCommand.Path
$Install = $Root
$TempZip = Join-Path $env:TEMP "voanh2027_main.zip"
$TempDir = Join-Path $env:TEMP "voanh2027_x"

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
Invoke-WebRequest -Uri "https://github.com/LaurentVoanhcool/wip-hal9000/archive/refs/heads/main.zip" -OutFile $TempZip

Add-Type -AssemblyName System.IO.Compression.FileSystem
if (Test-Path $TempDir) { Remove-Item $TempDir -Recurse -Force }
[IO.Compression.ZipFile]::ExtractToDirectory($TempZip, $TempDir)

$Src = Join-Path $TempDir "wip-hal9000-main\voanh2027\install"
if (-not (Test-Path $Src)) { throw "voanh2027/install introuvable dans le zip" }

# Copie de tout SAUF data\ et logs\ (memoire utilisateur, cles, journaux)
robocopy $Src $Install /E /XD data logs __pycache__ .venv /NFL /NDL /NJH /NJS
if ($LASTEXITCODE -ge 8) { throw "robocopy a echoue ($LASTEXITCODE)" }

Remove-Item $TempDir -Recurse -Force
Remove-Item $TempZip -Force
Write-Host "  sources mises a jour (data\ et logs\ conserves)."
exit 0
