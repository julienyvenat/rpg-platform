# Banc d'essai GTX 1080 (lot 0, identité des PNJ)

Mesure sur la vraie carte, avant tout développement du fournisseur local de rpg-media :

- **Voix** : Qwen3-TTS VoiceDesign 1.7B (conception d'une voix à partir d'une description), Base 0.6B et Base 1.7B (clonage de cette voix sur des répliques), en français, en fp32 et en fp16.
- **Images** : Stable Diffusion 1.5 (512×768) et SDXL (832×1216, déchargement CPU), en fp32 et en fp16.
- Pour chaque cas : temps de chargement, vitesse (RTF pour la voix, secondes par image), pic de VRAM, échecs (manque de mémoire, images noires).
- Temps GPU estimé pour un univers type (30 PNJ, 8 types de monstres parlants ; hypothèses dans `gpubench/config.py`).

La GTX 1080 (Pascal) n'a pas de bf16 et calcule le fp16 très lentement : c'est pour cela que les deux précisions sont mesurées. Chaque cas tourne dans son propre processus, donc un manque de mémoire est consigné sans arrêter le banc.

## Prérequis (Windows 10)

1. Windows 10 21H2 ou plus récent, pilote NVIDIA 535 ou plus récent.
2. WSL2 et Docker Desktop (moteur WSL2).
3. `docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi` affiche la GTX 1080.
4. Environ 40 Go libres et un accès Internet vers Hugging Face et download.pytorch.org.

Ferme les jeux et les applications gourmandes en carte graphique pendant le banc : la VRAM du bureau Windows (environ 2 Go) est déduite, mais elle réduit la place disponible.

## Lancer

Dans PowerShell, depuis ce dossier :

```powershell
.\run-bench.ps1
```

Si PowerShell refuse le script : `powershell -ExecutionPolicy Bypass -File .\run-bench.ps1`. Pour ne mesurer qu'une partie : `-Only tts` ou `-Only image`.

Premier lancement : 10 à 20 min de construction de l'image, puis le téléchargement des modèles (~25 Go, gardés dans un volume Docker) et 1 à 3 h de mesures. Le script se termine par un fichier `resultats-gtx1080-AAAAMMJJ-HHMM.zip` à joindre à la tâche YVE-74.

Sous Linux : `docker compose build && docker compose run --rm bench`.

## Contenu de `resultats/`

| Fichier | Contenu |
|---|---|
| `rapport.md`, `rapport.json` | Tableaux des mesures, choix proposé des modèles, estimation pour l'univers type |
| `ecoute.md` | Grille de notes (1 à 5) pour l'écoute des voix et le regard sur les portraits |
| `refs/` | Voix de référence conçues par VoiceDesign, clonées ensuite par les modèles Base |
| `audio/<cas>/`, `images/<cas>/` | Échantillons produits par chaque cas |
| `cases/<cas>.json`, `logs/<cas>.log` | Mesures brutes et journal de chaque cas |
| `console.log` | Sortie complète du banc |

Le choix proposé dans `rapport.md` ne tient compte que de la vitesse et de la mémoire. La qualité du français et la ressemblance du clonage se jugent à l'oreille : remplis `ecoute.md` si tu peux, sinon je propose une écoute ensemble.

## Tests

La logique d'agrégation, de choix et d'estimation est testée sans GPU : `python -m pytest tests/test_gpu_bench.py` depuis la racine du dépôt.
