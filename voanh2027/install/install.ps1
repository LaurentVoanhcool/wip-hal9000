# VOANH 2027 - installation des dependances + configs + cle Agnes
# Appelle par voanh2027.bat avec -VenvPython <chemin du python du venv>
# Idempotent : re-executer ne casse rien.

param(
    [Parameter(Mandatory = $true)]
    [string]$VenvPython
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path   # dossier install/
$Base = Split-Path -Parent $Root                           # dossier projet (parent de install/)
$Data = Join-Path $Base "data"                             # MEME chemin que core/config.py (BASE/data)
Set-Location $Root

function Step($msg) { Write-Host "       $msg" }

# --- 1. Dependances (requirements.txt epingle) -------------------------------
Step "Verification des dependances..."
$NeedInstall = $true
if (Test-Path "$Data\.deps-ok") {
    $Stamp = (Get-Item "$Data\.deps-ok").LastWriteTime
    $Reqs  = (Get-Item "$Root\requirements.txt").LastWriteTime
    if ($Reqs -lt $Stamp) { $NeedInstall = $false }
}
if ($NeedInstall) {
    Step "Installation des dependances (pip)..."
    & $VenvPython -m pip install --disable-pip-version-check -r "$Root\requirements.txt"
    if ($LASTEXITCODE -ne 0) { throw "pip a echoue" }
    New-Item -ItemType Directory -Force -Path "$Data" | Out-Null
    (Get-Date).ToString("o") | Set-Content "$Data\.deps-ok"
} else {
    Step "Dependances deja a jour (requirements.txt inchange)."
}

# --- 2. Configs par defaut (copie non destructive vers data/) ----------------
Step "Configs par defaut..."
New-Item -ItemType Directory -Force -Path "$Data\config" | Out-Null
Copy-Item "$Root\config\*.json" "$Data\config\" -ErrorAction SilentlyContinue
Step "Configs copiees dans data\config\ (existantes conservees)."

# --- migration : ancienne install (bug de chemin) -> bons emplacements ---
if (Test-Path "$Root\data\secrets.json") {
    if (-not (Test-Path "$Data\secrets.json")) {
        Copy-Item "$Root\data\secrets.json" "$Data\secrets.json"
        Step "MIGRATION : secrets.json deplace vers le bon emplacement (data\ du projet)."
    }
}
if (Test-Path "$Root\data\*.json") {
    Copy-Item "$Root\data\*.json" "$Data\config\" -ErrorAction SilentlyContinue
}

# --- 3. Cle Agnes (ou vide pour configuration plus tard) ----------------------
$Secrets = "$Data\secrets.json"
if (Test-Path $Secrets) {
    Step "secrets.json existant CONSERVE (aucune cle effacee)."
} else {
    Write-Host ""
    $Key = Read-Host "  Colle ta cle Agnes (ENTREE pour configurer plus tard)"
    $Obj = @{ agnes_keys = @(); created = (Get-Date).ToString("o") }
    if ($Key -and $Key.Trim().Length -gt 10) { $Obj.agnes_keys += $Key.Trim() }
    $Obj | ConvertTo-Json | Set-Content -Encoding UTF8 $Secrets
    if ($Obj.agnes_keys.Count -gt 0) { Step "Cle enregistree dans data\secrets.json (jamais dans le depot)." }
    else { Step "Aucune cle pour l'instant : tu pourras l'ajouter dans l'UI (Config > API)." }
}

Write-Host ""
Write-Host "  VOANH 2027 pret."
exit 0
