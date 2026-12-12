# VOANH 2027 - installation des dependances + configs + cle Agnes
# Appelle par voanh2027.bat avec -VenvPython <chemin du python du venv>
# Idempotent : re-executer ne casse rien.

param(
    [Parameter(Mandatory = $true)]
    [string]$VenvPython
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path   # dossier install/
Set-Location $Root

function Step($msg) { Write-Host "       $msg" }

# --- 1. Dependances (requirements.txt epingle) -------------------------------
Step "Verification des dependances..."
$NeedInstall = $true
if (Test-Path "$Root\data\.deps-ok") {
    $Stamp = (Get-Item "$Root\data\.deps-ok").LastWriteTime
    $Reqs  = (Get-Item "$Root\requirements.txt").LastWriteTime
    if ($Reqs -lt $Stamp) { $NeedInstall = $false }
}
if ($NeedInstall) {
    Step "Installation des dependances (pip)..."
    & $VenvPython -m pip install --disable-pip-version-check -r "$Root\requirements.txt"
    if ($LASTEXITCODE -ne 0) { throw "pip a echoue" }
    New-Item -ItemType Directory -Force -Path "$Root\data" | Out-Null
    (Get-Date).ToString("o") | Set-Content "$Root\data\.deps-ok"
} else {
    Step "Dependances deja a jour (requirements.txt inchange)."
}

# --- 2. Configs par defaut (copie non destructive vers data/) ----------------
Step "Configs par defaut..."
New-Item -ItemType Directory -Force -Path "$Root\data" | Out-Null
Copy-Item "$Root\config\*.json" "$Root\data\" -ErrorAction SilentlyContinue
Step "Configs copiees dans data\ (existantes conservees)."

# --- 3. Cle Agnes (ou vide pour configuration plus tard) ----------------------
$Secrets = "$Root\data\secrets.json"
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
