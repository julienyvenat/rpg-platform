# Banc d'identité v1.2 (GTX 1080) : Fish Speech, ComfyUI et LivePortrait. À lancer dans PowerShell depuis ce dossier.
#   .\run-identite.ps1                    banc complet : voix (Qwen3-TTS puis Fish Speech), ComfyUI, LivePortrait
#   .\run-identite.ps1 -Only voix         voix seulement (ou -Only comfy, -Only liveportrait)
# Si PowerShell refuse le script : powershell -ExecutionPolicy Bypass -File .\run-identite.ps1
param(
    [ValidateSet("all", "voix", "comfy", "liveportrait")]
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

$tokenTyped = $false
# Fish Speech : dépôt Hugging Face protégé. Le jeton reste dans la mémoire de ce terminal, jamais sur le disque.
if ($Only -in @("all", "voix") -and -not $env:HF_TOKEN) {
    Write-Host ""
    Write-Host "Fish Speech demande un jeton Hugging Face (lecture seule) d'un compte qui a accepté les conditions sur" -ForegroundColor Yellow
    Write-Host "https://huggingface.co/fishaudio/s1-mini (bouton « Agree and access repository »)." -ForegroundColor Yellow
    Write-Host "Jeton : https://huggingface.co/settings/tokens. Laisser vide pour passer Fish Speech." -ForegroundColor Yellow
    $secure = Read-Host "Jeton Hugging Face" -AsSecureString
    $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    $env:HF_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr)
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
    $tokenTyped = $true
}

$results = Join-Path $PSScriptRoot "resultats-identite"
if (Test-Path $results) {
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    Rename-Item $results "resultats-identite-ancien-$stamp"
    Write-Host "Ancien dossier resultats-identite renommé en resultats-identite-ancien-$stamp"
}
New-Item -ItemType Directory -Path $results | Out-Null
$console = Join-Path $results "console.log"
$failed = $false

# Une image qui ne se construit pas est consignée : le banc continue avec les autres, et écrit quand même son rapport.
function Build($service, $label) {
    Write-Host "== Construction de l'image $label" -ForegroundColor Cyan
    # Out-Host : la sortie de docker s'affiche sans devenir la valeur de retour de la fonction (sinon $false est vrai).
    docker compose --profile identite build $service 2>&1 | Tee-Object -FilePath $console -Append | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Write-Host "La construction de l'image $label a échoué : le banc continue sans elle." -ForegroundColor Yellow
        $script:failed = $true
        return $false
    }
    return $true
}

function Stage($service, $label, $arguments) {
    Write-Host "== $label" -ForegroundColor Cyan
    docker compose --profile identite run --rm $service @arguments 2>&1 | Tee-Object -FilePath $console -Append
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Étape en erreur (code $LASTEXITCODE), le banc continue." -ForegroundColor Yellow
        $script:failed = $true
    }
}

if ($Only -in @("all", "voix")) {
    if (Build "qwen" "du banc des PNJ (Qwen3-TTS)") {
        Stage "qwen" "Voix de référence et clonage Qwen3-TTS (~10 Go au premier lancement, puis ~15 min)" @("--only", "qwen")
    }
    if (-not $env:HF_TOKEN) {
        Write-Host "Pas de jeton Hugging Face : Fish Speech n'est pas mesuré." -ForegroundColor Yellow
        $failed = $true
    } elseif (Build "fish" "Fish Speech (10 à 20 min au premier lancement)") {
        Stage "fish" "Fish Speech S1-mini, fp32 puis fp16 (~4 Go au premier lancement, puis ~30 min)" @("--only", "fish")
    }
}
if ($Only -in @("all", "comfy")) {
    if (Build "comfy" "ComfyUI") {
        Stage "comfy" "ComfyUI : portraits, reproduction depuis la recette, variantes (~4 Go au premier lancement)" @("--only", "comfy")
    }
}
if ($Only -in @("all", "liveportrait")) {
    if (Build "liveportrait" "LivePortrait") {
        Stage "liveportrait" "LivePortrait, fp32 puis fp16 (~500 Mo au premier lancement)" @("--only", "liveportrait")
    }
}
# Le jeton saisi ici est oublié à la fin ; un jeton déjà présent dans le terminal reste à son propriétaire.
if ($tokenTyped) { $env:HF_TOKEN = $null }

$zip = Join-Path $PSScriptRoot ("resultats-identite-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".zip")
Compress-Archive -Path (Join-Path $results "*") -DestinationPath $zip -Force
Write-Host ""
if ($failed) {
    Write-Host "Une étape s'est arrêtée en erreur. Joins quand même le zip à la tâche YVE-461 :" -ForegroundColor Yellow
} else {
    Write-Host "Terminé. Joins ce fichier à la tâche YVE-461 :" -ForegroundColor Green
}
Write-Host "  $zip"
Write-Host "Les voix sont dans resultats-identite\audio, les portraits dans resultats-identite\images, les vidéos dans"
Write-Host "resultats-identite\videos ; si tu remplis resultats-identite\ecoute-identite.md, joins-le aussi."
