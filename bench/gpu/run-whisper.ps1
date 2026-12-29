# Banc Whisper GTX 1080 (lot 0, saisie vocale) : à lancer dans PowerShell depuis ce dossier.
#   .\run-whisper.ps1               banc complet (corpus, GPU, CPU, cohabitation)
#   .\run-whisper.ps1 -Only gpu     transcription sur la carte seulement (ou -Only cpu, ou -Only cohab)
#   .\run-whisper.ps1 -Only vibevoice  transcription de séance : VibeVoice-ASR face à Whisper, salon à voix connues
# Si PowerShell refuse le script : powershell -ExecutionPolicy Bypass -File .\run-whisper.ps1
param(
    [ValidateSet("all", "gpu", "cpu", "cohab", "vibevoice")]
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
# Un autre banc sur la même carte fausse la mémoire et les temps mesurés (YVE-415, 22/12 : banc du modèle local en même temps).
$running = docker ps -q --filter "label=com.docker.compose.project=rpg-gpu-bench"
if ($running) { Fail "un autre banc tourne déjà sur la carte (docker ps). Attends qu'il finisse, puis relance." }
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
if ($LASTEXITCODE -ne 0) { Fail "la carte n'est pas visible depuis Docker (--gpus all)." }

$results = Join-Path $PSScriptRoot "resultats"
if (Test-Path $results) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    Rename-Item $results "resultats-ancien-$stamp"
    Write-Host "Ancien dossier resultats renommé en resultats-ancien-$stamp"
}
New-Item -ItemType Directory -Path $results | Out-Null
# Enregistrements réels facultatifs (voir README) : ils restent sur ce PC, hors du zip.
$recordings = Join-Path $PSScriptRoot "enregistrements"
if (-not (Test-Path $recordings)) { New-Item -ItemType Directory -Path $recordings | Out-Null }
$count = (Get-ChildItem $recordings -File | Measure-Object).Count
Write-Host "Enregistrements réels trouvés : $count"

Write-Host "== Construction de l'image (quelques minutes si le banc des PNJ a déjà tourné)" -ForegroundColor Cyan
docker compose build
if ($LASTEXITCODE -ne 0) { Fail "la construction de l'image a échoué." }

$console = Join-Path $results "console.log"
if ($Only -eq "vibevoice") {
    # Salon et Whisper dans l'image du banc (Qwen3-TTS, faster-whisper), VibeVoice-ASR dans la sienne (transformers 5).
    docker compose --profile vibevoice build vibevoice
    if ($LASTEXITCODE -ne 0) { Fail "la construction de l'image VibeVoice a échoué." }
    Write-Host "== Banc VibeVoice-ASR : salon de synthèse et Whisper (30 min à 1 h au premier lancement)" -ForegroundColor Cyan
    docker compose run --rm --entrypoint python3 bench -m gpubench.vibe_run --out /resultats --stage salon 2>&1 | Tee-Object -FilePath $console
    $benchExit = $LASTEXITCODE
    if ($benchExit -eq 0) {
        Write-Host "== VibeVoice-ASR 7B en 4 bits : 17 Go au premier lancement, puis une heure de séance (2 à 5 h)" -ForegroundColor Cyan
        docker compose --profile vibevoice run --rm vibevoice --stage vibevoice 2>&1 | Tee-Object -FilePath $console -Append
        $benchExit = $LASTEXITCODE
    }
    docker compose --profile vibevoice run --rm vibevoice --stage rapport 2>&1 | Tee-Object -FilePath $console -Append
    if ($benchExit -eq 0) { $benchExit = $LASTEXITCODE }
} else {
    Write-Host "== Banc Whisper ($Only) : corpus et modèles au premier lancement, puis mesures, compter 1 à 2 h" -ForegroundColor Cyan
    docker compose run --rm --entrypoint python3 bench -m gpubench.whisper_run --out /resultats --only $Only 2>&1 | Tee-Object -FilePath $console
    $benchExit = $LASTEXITCODE
}

$zip = Join-Path $PSScriptRoot ("resultats-whisper-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".zip")
Compress-Archive -Path (Join-Path $results "*") -DestinationPath $zip -Force
Write-Host ""
if ($benchExit -ne 0) {
    Write-Host "Le banc s'est arrêté en erreur (code $benchExit). Joins quand même le zip à la tâche :" -ForegroundColor Yellow
} else {
    Write-Host "Terminé. Joins ce fichier à la tâche :" -ForegroundColor Green
}
Write-Host "  $zip"
