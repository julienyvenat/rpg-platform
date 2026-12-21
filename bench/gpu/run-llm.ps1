# Banc du modèle local GTX 1080 (lot 8, Fournisseurs d'IA en production) : à lancer dans PowerShell depuis ce dossier.
#   .\run-llm.ps1                 banc complet : chaque modèle seul, puis à côté de la voix, des images et de Whisper
#   .\run-llm.ps1 -Only modeles   modèles seuls (ou -Only cohab : partage de la carte seulement)
# Si PowerShell refuse le script : powershell -ExecutionPolicy Bypass -File .\run-llm.ps1
param(
    [ValidateSet("all", "modeles", "cohab")]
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

$results = Join-Path $PSScriptRoot "resultats-llm"
if (Test-Path $results) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    Rename-Item $results "resultats-llm-ancien-$stamp"
    Write-Host "Ancien dossier resultats-llm renommé en resultats-llm-ancien-$stamp"
}
New-Item -ItemType Directory -Path $results | Out-Null
$console = Join-Path $results "console.log"

Write-Host "== Construction des images (quelques minutes si le banc des PNJ a déjà tourné, puis ~20 min pour llama.cpp)" -ForegroundColor Cyan
docker compose build bench 2>&1 | Tee-Object -FilePath $console -Append
if ($LASTEXITCODE -ne 0) { Fail "la construction de l'image du banc des PNJ a échoué (voir resultats-llm\console.log)." }
docker compose --profile llm build llm 2>&1 | Tee-Object -FilePath $console -Append
if ($LASTEXITCODE -ne 0) { Fail "la construction de l'image du modèle local a échoué (voir resultats-llm\console.log)." }

Write-Host "== Banc du modèle local ($Only) : ~13 Go de modèles au premier lancement, puis 3 à 6 h de mesures" -ForegroundColor Cyan
docker compose --profile llm run --rm llm --only $Only 2>&1 | Tee-Object -FilePath $console -Append
$benchExit = $LASTEXITCODE

$zip = Join-Path $PSScriptRoot ("resultats-llm-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".zip")
Compress-Archive -Path (Join-Path $results "*") -DestinationPath $zip -Force
Write-Host ""
if ($benchExit -ne 0) {
    Write-Host "Le banc s'est arrêté en erreur (code $benchExit). Joins quand même le zip à la tâche YVE-462 :" -ForegroundColor Yellow
} else {
    Write-Host "Terminé. Joins ce fichier à la tâche YVE-462 :" -ForegroundColor Green
}
Write-Host "  $zip"
Write-Host "Les extraits de narration sont à la fin de resultats-llm\rapport-llm.md ; si tu les notes, joins-le aussi."
