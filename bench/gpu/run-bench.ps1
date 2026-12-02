# Banc GTX 1080 (lot 0, identité des PNJ) : à lancer dans PowerShell depuis ce dossier.
#   .\run-bench.ps1               banc complet (voix puis images)
#   .\run-bench.ps1 -Only tts     voix seulement
#   .\run-bench.ps1 -Only image   images seulement
# Si PowerShell refuse le script : powershell -ExecutionPolicy Bypass -File .\run-bench.ps1
param(
    [ValidateSet("all", "tts", "image")]
    [string]$Only = "all"
)

# Continue : les messages de docker sur stderr ne doivent pas arrêter le script (PowerShell 5.1).
$ErrorActionPreference = "Continue"
Set-Location -Path $PSScriptRoot

function Fail($message) {
    Write-Host "ERREUR : $message" -ForegroundColor Red
    exit 1
}

Write-Host "== Vérifications" -ForegroundColor Cyan
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Fail "Docker Desktop est introuvable." }
docker info *> $null
if ($LASTEXITCODE -ne 0) { Fail "Docker Desktop n'est pas démarré." }
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
if ($LASTEXITCODE -ne 0) { Fail "la carte n'est pas visible depuis Docker (--gpus all)." }

$drive = (Get-Item $PSScriptRoot).PSDrive
$freeGb = [math]::Round($drive.Free / 1GB)
Write-Host "Espace libre sur $($drive.Name): : $freeGb Go (les modèles sont dans le disque WSL de Docker, ~40 Go)"

$results = Join-Path $PSScriptRoot "resultats"
if (Test-Path $results) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    Rename-Item $results "resultats-ancien-$stamp"
    Write-Host "Ancien dossier resultats renommé en resultats-ancien-$stamp"
}
New-Item -ItemType Directory -Path $results | Out-Null

Write-Host "== Construction de l'image (premier lancement : 10 à 20 min)" -ForegroundColor Cyan
docker compose build
if ($LASTEXITCODE -ne 0) { Fail "la construction de l'image a échoué." }

Write-Host "== Banc ($Only) : téléchargement des modèles puis mesures, compter 1 à 3 h" -ForegroundColor Cyan
docker compose run --rm bench --only $Only 2>&1 | Tee-Object -FilePath (Join-Path $results "console.log")
$benchExit = $LASTEXITCODE

$zip = Join-Path $PSScriptRoot ("resultats-gtx1080-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".zip")
Compress-Archive -Path (Join-Path $results "*") -DestinationPath $zip -Force
Write-Host ""
if ($benchExit -ne 0) {
    Write-Host "Le banc s'est arrêté en erreur (code $benchExit). Joins quand même le zip à la tâche YVE-74 :" -ForegroundColor Yellow
} else {
    Write-Host "Terminé. Joins ce fichier à la tâche YVE-74, puis remplis resultats\ecoute.md si tu peux :" -ForegroundColor Green
}
Write-Host "  $zip"
