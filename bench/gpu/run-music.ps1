# Banc musique GTX 1080 (lot 0, musique générée) : à lancer dans PowerShell depuis ce dossier.
#   .\run-music.ps1               banc complet : ACE-Step 1.5, cohabitation avec la voix, ACE Music v1 Flash, chant
#   .\run-music.ps1 -Only ace     ACE-Step 1.5 seulement (ou -Only flash)
# Si PowerShell refuse le script : powershell -ExecutionPolicy Bypass -File .\run-music.ps1
param(
    [ValidateSet("all", "ace", "flash")]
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

$results = Join-Path $PSScriptRoot "resultats-musique"
if (Test-Path $results) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    Rename-Item $results "resultats-musique-ancien-$stamp"
    Write-Host "Ancien dossier resultats-musique renommé en resultats-musique-ancien-$stamp"
}
New-Item -ItemType Directory -Path $results | Out-Null
$console = Join-Path $results "console.log"
$failed = $false

function Stage($service, $label, $arguments) {
    Write-Host "== $label" -ForegroundColor Cyan
    docker compose --profile musique run --rm $service @arguments 2>&1 | Tee-Object -FilePath $console -Append
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Étape en erreur (code $LASTEXITCODE), le banc continue." -ForegroundColor Yellow
        $script:failed = $true
    }
}

# Une image qui ne se construit pas est consignée : le banc continue avec l'autre, et écrit quand même son rapport.
$musicImage = $false
$flashImage = $false
Write-Host "== Construction de l'image ACE-Step 1.5 (10 à 20 min au premier lancement)" -ForegroundColor Cyan
docker compose --profile musique build music 2>&1 | Tee-Object -FilePath $console -Append
if ($LASTEXITCODE -eq 0) { $musicImage = $true } else {
    Write-Host "La construction de l'image ACE-Step 1.5 a échoué : le banc continue sans elle." -ForegroundColor Yellow
    $failed = $true
}
if ($Only -ne "ace") {
    Write-Host "== Construction de l'image ACE Music v1 Flash" -ForegroundColor Cyan
    docker compose --profile musique build flash 2>&1 | Tee-Object -FilePath $console -Append
    if ($LASTEXITCODE -eq 0) { $flashImage = $true } else {
        Write-Host "La construction de l'image Flash a échoué : le banc continue sans Flash." -ForegroundColor Yellow
        $failed = $true
    }
}
if ($musicImage -and $Only -ne "flash") {
    Stage "music" "ACE-Step 1.5 : licences, 3 réglages, cohabitation avec la voix (~15 Go au premier lancement, puis 1 à 4 h)" @("--only", "ace")
}
if ($flashImage) {
    Stage "flash" "ACE Music v1 Flash (~11 Go au premier lancement, jusqu'à 3 h)" @()
}
# Le chant est transcrit par Whisper dans l'image musique, puis le rapport final est écrit.
# Sans image musique, l'image Flash écrit le rapport (le chant y reste non mesuré, faute de Whisper).
if ($musicImage) {
    Stage "music" "Chant : intelligibilité des paroles et rapport" @("--only", "intelligibilite")
} elseif ($flashImage) {
    Stage "flash" "Rapport (sans mesure du chant)" @("--only", "intelligibilite")
}

$zip = Join-Path $PSScriptRoot ("resultats-musique-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".zip")
Compress-Archive -Path (Join-Path $results "*") -DestinationPath $zip -Force
Write-Host ""
if ($failed) {
    Write-Host "Une étape s'est arrêtée en erreur. Joins quand même le zip à la tâche YVE-441 :" -ForegroundColor Yellow
} else {
    Write-Host "Terminé. Joins ce fichier à la tâche YVE-441 :" -ForegroundColor Green
}
Write-Host "  $zip"
Write-Host "Les morceaux sont dans resultats-musique\audio ; si tu remplis resultats-musique\ecoute-musique.md, joins-le aussi."
