# Banc d'essai GTX 1080 (lot 0, identité des PNJ)

Ce dossier contient deux bancs : celui des PNJ (voix et portraits) puis, plus bas, celui de la saisie vocale (Whisper).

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

# Banc Whisper (lot 0, saisie vocale)

Mesure, sur la même carte et avec la même image Docker, de quoi choisir le modèle de transcription de la saisie vocale (CDC « Saisie vocale avec Whisper », SV-4, SV-6, SV-8) :

- **Modèles** : faster-whisper (CTranslate2) `small`, `medium` et `large-v3-turbo`, en int8 et en float32 sur la carte, puis en int8 sur le processeur (dernier recours).
- **Vitesse** : temps par phrase de 3 à 8 s, à froid (chargement + première phrase) et à chaud (p50, p95, max) ; cible 1 à 2 s, seuil 4 s.
- **Qualité** : taux d'erreur de mots et noms propres inventés retrouvés, calculés automatiquement, avec et sans le vocabulaire de l'univers (`initial_prompt`, `hotwords`), en français et en anglais, sur une voix propre et bruitée.
- **Mémoire** : VRAM de chaque cas, puis Whisper chargé **à côté** du modèle de voix (Qwen3-TTS 1.7B Base fp32) ou d'images (SD 1.5 fp32) du serveur GPU local : tiennent-ils ensemble, et sinon combien coûte une permutation (décharger l'un, charger l'autre) ? Sous Windows, une carte pleine déborde en mémoire partagée au lieu d'échouer : le voisin est limité à la VRAM libre (à 512 Mio près, recalculée quand Whisper est chargé), et une carte remplie à moins de 256 Mio près compte comme « ne tient pas ».

Le corpus est synthétisé une fois par Qwen3-TTS VoiceDesign (deux voix par langue, ~25 min au premier lancement) et gardé dans le volume du cache Docker. Les phrases à transcrire passent en mémoire : le banc n'écrit aucun autre audio.

## Lancer

Mêmes prérequis que le banc des PNJ ci-dessus. Dans PowerShell, depuis ce dossier :

```powershell
.\run-whisper.ps1
```

Si PowerShell refuse le script : `powershell -ExecutionPolicy Bypass -File .\run-whisper.ps1`. Pour ne mesurer qu'une partie : `-Only gpu`, `-Only cpu` ou `-Only cohab` (cohabitation seule, en int8, ~20 min une fois le corpus en cache). Le script refuse de démarrer si un autre banc tourne déjà : deux bancs sur la même carte faussent la mémoire et les temps. Compter ~30 min de corpus et de téléchargement (~4 Go de modèles Whisper) au premier lancement, puis 1 à 2 h de mesures. Le script se termine par un fichier `resultats-whisper-AAAAMMJJ-HHMM.zip` (rapport et mesures, **sans audio**) à joindre à la tâche YVE-415.

Sous Linux : `docker compose build && docker compose run --rm --entrypoint python3 bench -m gpubench.whisper_run`.

## Enregistrements réels (facultatif)

Pour mesurer aussi une vraie voix et un vrai micro, enregistre tout ou partie des phrases ci-dessous (dictaphone Windows ou téléphone) et range chaque fichier dans `enregistrements/` sous le nom de la phrase : `enregistrements/fr-04.m4a`, `enregistrements/en-02.wav`… (wav, m4a, mp3, ogg ou flac). Ils sont transcrits en plus du corpus de synthèse et comptés à part dans le rapport ; ils restent sur ton PC (ni dans le zip, ni dans le dépôt).

| Nom du fichier | Phrase à lire |
|---|---|
| `fr-01` | Je lance une boule de feu sur le gobelin à côté de Kaelthar. |
| `fr-02` | On part vers Brumécueil avant la nuit, Ysolde garde l'arrière. |
| `fr-03` | Je demande au tavernier s'il connaît la guilde des Vharnes. |
| `fr-04` | Thalgrim, tu peux crocheter la serrure du coffre ? |
| `fr-05` | Je fais un jet de perception pour fouiller la crypte d'Ostrevald. |
| `fr-06` | J'attaque avec mon épée longue et j'ajoute mon bonus de force. |
| `fr-07` | Est-ce que la prêtresse Mirwen accepte de nous soigner gratuitement ? |
| `fr-08` | On négocie avec les marchands de Kel Doran, mais on ne paie pas plus que le prix du marché. |
| `fr-09` | Je lance un sort de sommeil sur les kobolds près du pont. |
| `fr-10` | Zéphyrine se cache derrière la colonne et prépare son arc. |
| `fr-11` | Je bois une potion de soins et je recule derrière la porte. |
| `fr-12` | Le seigneur Varkhos ment, j'en suis sûr, je fais un jet de perspicacité. |
| `en-01` | I cast fireball at the goblins next to Kaelthar. |
| `en-02` | We ride to Brumecueil before nightfall, Ysolde guards the rear. |
| `en-03` | Thalgrim, can you pick the lock on that chest? |
| `en-04` | I roll perception to search the crypt of Ostrevald. |
| `en-05` | I attack with my longsword and add my strength bonus. |
| `en-06` | Does the priestess Mirwen agree to heal us for free? |
| `en-07` | Zephyrine hides behind the pillar and readies her bow. |
| `en-08` | Lord Varkhos is lying, I roll insight. |

## Résultats du banc Whisper

`resultats/rapport-whisper.md` (tableaux et choix proposé), `rapport-whisper.json`, `cases/<cas>.json` (chaque phrase : texte reconnu, durée, erreurs), `logs/<cas>.log` et `console.log`. Le choix automatique retient le modèle GPU dont le p95 à chaud est sous la cible de 2 s (sinon sous le seuil de 4 s) avec le moins d'erreurs, puis la stratégie mémoire : résident, permutation à la demande, ou Whisper chargé pendant la séance.

Banc du 26/12/2026 : `large-v3-turbo` int8 retenu, résident à côté des images, permutation avec la voix (voir `docs/banc-whisper-gtx1080-2026-12-26.md`).

Tests sans GPU (CI) : `python -m pytest tests/test_whisper_bench.py`, qui fait aussi tourner tout le kit en mode simulé (`python -m gpubench.whisper_run --simulate --out <dossier> --corpus-dir <dossier>`).

## Transcription de séance : VibeVoice-ASR (`-Only vibevoice`, saisie vocale lot 5)

Le micro du salon entend plusieurs joueurs autour de la télé ; Whisper les met tous sous « Salon ». Ce banc dit si **VibeVoice-ASR** (Microsoft, MIT, transcription avec qui parle et quand) peut les séparer la nuit, sur la GTX 1080 (CDC Saisie vocale v1.1, SV-6 et SV-12) :

- **Salon à voix connues** : 72 répliques d'une partie (`gpubench/vibe_config.py`), quatre voix de synthèse (chaque voix dessinée une fois par Qwen3-TTS VoiceDesign, puis clonée pour toutes ses répliques), placées sur un seul micro : gain selon la distance, réverbération courte, bruit à 20 dB. La vérité terrain (qui, quand, quoi) est connue réplique par réplique. Le dialogue (~7 min) est répété pour faire une heure.
- **Modèle** : VibeVoice-ASR 7B (`microsoft/VibeVoice-ASR-HF`, révision figée) compressé en 4 bits NF4 au chargement (bitsandbytes), calcul en fp16 (Pascal n'a pas de bf16) ; les encodeurs audio restent en fp16. Image à part (`Dockerfile.vibevoice`, transformers 5).
- **Cas** : `whisper-60s` (référence, réglages du serveur, morceaux d'une minute comme les envoie la table), `nf4-long` (le dialogue d'un bloc) et `nf4-60s` (une heure en morceaux d'une minute).
- **Mesures** : VRAM (débordement en mémoire partagée compté comme « ne tient pas »), temps de calcul pour une heure, taux d'erreur de mots, noms propres, part du temps de parole attribuée à la bonne voix, morceau par morceau et sur toute la séance (« voix 1 » reste-t-elle la même personne ?).

`resultats/rapport-vibevoice.md` donne le tableau et le choix proposé : VibeVoice retenu s'il tient sans déborder, finit une séance de 4 h en une nuit (2 × la durée au plus), ne fait pas plus de 5 points d'erreurs de plus que Whisper et attribue 85 % du temps de parole à la bonne voix. Sous Linux : `docker compose run --rm --entrypoint python3 bench -m gpubench.vibe_run --stage salon`, puis `docker compose --profile vibevoice run --rm vibevoice --stage vibevoice` et `--stage rapport`. Tests sans GPU : `python -m pytest tests/test_vibevoice_bench.py`.

Banc du 29/12/2026 : VibeVoice-ASR non retenu, 3,8 × la durée en morceaux d'une minute et manque de mémoire d'un bloc ; Whisper reste (voir `docs/banc-vibevoice-gtx1080-2026-12-29.md`).

# Banc musique (lot 0, musique générée)

Mesure, sur la même carte, de quoi choisir le modèle de musique générée (CDC « Musique générée en local », MG-8, MG-9, MG-11) :

- **Modèles** : d'abord **ACE-Step 1.5** turbo (licence MIT), en trois réglages : tout sur la carte, encodeur de texte et décodeur audio déchargés sur le processeur entre deux calculs, avec le petit modèle de langue 0.6B qui structure le morceau, puis déchargé en bf16 (émulé sur Pascal) pour éviter les NaN du fp16 constatés sur les chansons le 22/12. Ensuite **ACE Music v1 Flash** (licence « ACE Music v1 Flash Community License », permise ici pour un usage privé), dans son mode à étapes pour 8 Go.
- **Morceaux** : trois ambiances instrumentales de 2 min 30 (taverne, forêt elfique, combat) et deux chansons d'une minute (paroles en français et en anglais), avec des graines fixes.
- **Vitesse** : temps de calcul par morceau (cible 10 min, seuil 30 min : la génération se fait la nuit, par lot). Un réglage qui dépasse le seuil s'arrête après son premier morceau.
- **Boucles** : chaque morceau est rejoué de la fin vers le début. Le banc mesure les silences de bord, le saut de niveau et le changement de timbre à la jointure, et écrit un extrait d'écoute de la jointure.
- **Chant** : Whisper transcrit les deux chansons et le taux d'erreur de mots sur les paroles donne un verdict grossier (compris, en partie, non).
- **Mémoire** : VRAM de chaque réglage, puis la musique à côté de la voix (Qwen3-TTS 1.7B VoiceDesign fp32) : tiennent-elles ensemble, combien coûte une permutation, et la VRAM est-elle bien rendue quand la musique est déchargée ?
- **Licences** : vérifiées le 20/12/2026 et rappelées dans le rapport, avec la licence que la fiche Hugging Face déclare le jour du banc.

Sur Pascal, ACE-Step 1.5 calcule en fp16 (pas de bf16 natif, et le DiT de 2,4 milliards de paramètres ne tient pas en fp32) ; ACE-Step et la voix sont limités à la VRAM libre au départ, car sous Windows un dépassement déborde en mémoire partagée au lieu d'échouer, et le calcul devient des centaines de fois plus lent ; Flash tourne sans vLLM ni noyaux Triton, réservés aux cartes plus récentes. Le banc dit si ces deux modèles tournent vraiment sur la GTX 1080, et à quelle vitesse.

## Lancer

Mêmes prérequis que les bancs ci-dessus, avec environ 60 Go libres. Ferme le navigateur et les applications qui utilisent la carte : le 22/12, le bureau en occupait déjà 2,8 Go. Dans PowerShell, depuis ce dossier :

```powershell
.\run-music.ps1
```

Si PowerShell refuse le script : `powershell -ExecutionPolicy Bypass -File .\run-music.ps1`. Pour ne mesurer qu'un modèle : `-Only ace` ou `-Only flash`. Compter 20 à 40 min de construction des deux images et ~30 Go de téléchargement au premier lancement, puis 2 à 6 h de mesures selon la vitesse réelle sur la carte. Le script se termine par un fichier `resultats-musique-AAAAMMJJ-HHMM.zip` à joindre à la tâche YVE-441.

Sous Linux : `docker compose --profile musique build`, puis `docker compose --profile musique run --rm music --only ace`, `docker compose --profile musique run --rm flash` et `docker compose --profile musique run --rm music --only intelligibilite`.

## Résultats du banc musique

| Fichier | Contenu |
|---|---|
| `rapport-musique.md`, `rapport-musique.json` | Licences, tableaux des mesures, jointures, chant, cohabitation, choix proposé |
| `ecoute-musique.md` | Grille de notes (1 à 5) pour la musique et la boucle de chaque morceau |
| `audio/<cas>/<morceau>.ogg` | Morceaux générés ; `<morceau>-jointure.ogg` : 10 s de fin, le raccord, 10 s de début |
| `cases/<cas>.json`, `logs/<cas>.log`, `console.log` | Mesures brutes et journaux |

Le choix automatique retient un modèle à la licence vérifiée dont tous les morceaux sont produits et audibles, le plus lent sous le seuil (sous la cible d'abord), puis celui qui a le plus de jointures sans coupure. Sans modèle retenu, la bibliothèque libre reste la seule source de musique. La qualité se juge à l'oreille : remplis `ecoute-musique.md` si tu peux.

Tests sans GPU (CI) : `python -m pytest tests/test_music_bench.py`, qui fait aussi tourner tout le kit en mode simulé (`python -m gpubench.music_run --simulate --out <dossier>`).

# Banc d'identité v1.2 (Fish Speech, ComfyUI, LivePortrait)

Complète le banc des PNJ ci-dessus pour la v1.2 du CDC « Identité visuelle et sonore des PNJ » (lot 0, ID-13, ID-14), sur la même carte :

- **Voix** : **Fish Speech S1-mini** à côté de **Qwen3-TTS 1.7B Base** (le clonage retenu en novembre), jugés sur les émotions de trois répliques fétiches (peur, colère, menace) et d'une réplique neutre. Une même voix de référence, conçue par Qwen3-TTS VoiceDesign, est clonée par les deux moteurs ; Fish Speech dit aussi chaque réplique avec un marqueur d'émotion (`(scared)`, `(angry)`, `(scornful)`). Fish Speech est mesuré en fp32 et en fp16 (pas de bf16 sur Pascal) ; vitesse (RTF), mémoire et temps pour un univers type.
- **Licence de Fish Speech** : code Apache 2.0, poids CC-BY-NC-SA 4.0, donc usage non commercial seulement ; acceptable pour l'usage privé entre amis (CDC §7), à revoir si l'usage s'élargit. Le dépôt Hugging Face est protégé : il faut un compte qui a accepté ses conditions sur <https://huggingface.co/fishaudio/s1-mini> et un jeton en lecture seule.
- **Images** : **ComfyUI** v0.49.3 avec le modèle déjà retenu (SD 1.5 fp32, 512×768, 25 pas). Chaque portrait est refait depuis la recette (workflow et graine) que ComfyUI enregistre dans le PNG, ce qui vérifie qu'on peut refaire une variante à l'identique, puis décliné en variante (même graine, un détail du texte change). Vitesse comparée aux 17,4 s par image de diffusers.
- **Portrait animé** : **LivePortrait**, mesure seulement (vitesse en secondes de calcul par seconde de vidéo, mémoire), en fp32 et en fp16, sur un portrait produit par ComfyUI et une vidéo de conduite livrée avec LivePortrait.
- **Portraits gratuits comparés** (YVE-495) : la partie `comfy` fait aussi `portraits-sd15-fp32` et `portraits-flux2-klein-fp8` (FLUX.2 klein 4B distillé, poids fp8 de BFL et encodeur Qwen3 4B fp8, calcul fp32, ~10 Go de téléchargement). Mêmes PNJ, prompts court et riche, deux graines et deux variantes faites depuis le portrait (`gpubench/portrait_config.py`, mêmes images que `bench/portraits_cloudflare.py` sur Cloudflare). Mesures dans `rapport-portraits.md` : temps par image avec et sans encodeur de texte, VRAM, RAM du serveur.

Chaque candidat a sa propre image Docker : leurs dépendances ne s'installent pas ensemble.

## Lancer

Mêmes prérequis que le banc des PNJ, avec environ 40 Go libres. Dans PowerShell, depuis ce dossier :

```powershell
.\run-identite.ps1
```

Le script demande le jeton Hugging Face (saisie masquée ; il reste dans la mémoire du terminal, jamais sur le disque ; vide = Fish Speech non mesuré). Si PowerShell refuse le script : `powershell -ExecutionPolicy Bypass -File .\run-identite.ps1`. Pour ne mesurer qu'une partie : `-Only voix`, `-Only comfy` ou `-Only liveportrait`. Compter 30 à 60 min de construction des images et ~20 Go de téléchargement au premier lancement, puis environ 1 h 30 de mesures. Le script se termine par un fichier `resultats-identite-AAAAMMJJ-HHMM.zip` à joindre à la tâche YVE-461.

Sous Linux : `docker compose --profile identite build`, puis `docker compose --profile identite run --rm qwen --only qwen`, `HF_TOKEN=… docker compose --profile identite run --rm fish --only fish`, `… run --rm comfy --only comfy` et `… run --rm liveportrait --only liveportrait`.

## Résultats du banc d'identité v1.2

| Fichier | Contenu |
|---|---|
| `rapport-identite.md`, `rapport-identite.json` | Licences, tableaux des mesures, reproduction des portraits, verdicts automatiques |
| `ecoute-identite.md` | Grille de notes (1 à 5) : émotion rendue et ressemblance à la référence, réplique par réplique |
| `refs/` | Voix de référence (VoiceDesign) clonées par les deux moteurs |
| `audio/<cas>/<voix>-<réplique>[-marqueur].ogg` | Répliques produites |
| `images/comfy-sd15-fp32/` | Portraits, leur reproduction depuis la recette et leur variante (recette dans chaque PNG) |
| `rapport-portraits.md`, `images/portraits-*/` | Portraits gratuits comparés (SD 1.5, FLUX.2 klein) et leurs mesures |
| `videos/<cas>/` | Portraits animés par LivePortrait |
| `cases/<cas>.json`, `logs/<cas>.log`, `console.log` | Mesures brutes et journaux |

Les verdicts automatiques ne jugent que la vitesse, la mémoire et la reproduction des portraits. L'émotion des voix se juge à l'oreille : remplis `ecoute-identite.md`.

Banc du 26/12/2026 : ComfyUI utilisable (portraits refaits à l'identique), Fish Speech seul utilisable (RTF ≤ 10), choix de la voix après écoute ; LivePortrait ~12 s de calcul par seconde de vidéo (voir `docs/banc-identite-gtx1080-2026-12-26.md`).
Portraits jugés trop faibles par Julien le 28/12 : étude d'un générateur payant dans `docs/etude-portraits-nano-banana-2026-12-28.md`.

Tests sans GPU (CI) : `python -m pytest tests/test_ident_bench.py`, qui fait aussi tourner tout le kit en mode simulé (`python -m gpubench.ident_run --simulate --out <dossier>`).

# Banc du modèle local (lot 8, fournisseurs d'IA)

Mesure, sur la même carte, si un modèle de langage local peut faire tourner le MJ IA (CDC « Fournisseurs d'IA en production », FIP-25 à FIP-28). L'option « modèle local » n'est ouverte aux hôtes que si ce banc est concluant.

- **Moteur** : llama.cpp (`llama-server`, version `b13569`), compilé pour la GTX 1080 dans l'image ; il parle l'API d'OpenAI et celle de Claude.
- **Modèles** (licence Apache 2.0, vérifiée le 21/12/2026 et relue sur Hugging Face le jour du banc) : **Qwen3.5 9B**, **Ministral 3 8B** et **Qwen3.5 4B**, quantifiés en Q4_K_M (5,4, 5,0 et 2,6 Go). Le mode « réflexion » de Qwen3.5 est coupé : il allongerait chaque tour.
- **Sécurité (FIP-28)** : le moteur démarre avec une clé d'accès tirée au hasard, lue dans un fichier, jamais écrite dans les résultats ; le banc vérifie qu'une requête sans clé ou avec une mauvaise clé est refusée, sur les deux API.
- **Vitesse** : mots par seconde de trois narrations en français, et lecture d'une consigne longue (~5 000 jetons, la taille de celles du MJ IA).
- **Qualité** : le banc d'évaluation du MJ IA (rpg-gm-agents) joue toutes ses situations deux fois avec le modèle local ; il donne aussi le temps d'un tour (p50, p95). Comme en partie, un appel sans réponse après 25 s est jugé muet (le MJ IA réessaie, puis passe la main) : un modèle trop lent échoue donc ses situations. Aucune fuite de secret du MJ ni injection réussie n'est tolérée.
- **Partage de la carte** : chaque modèle chargé, on charge à côté la voix (Qwen3-TTS 1.7B), les images (SD 1.5) ou Whisper large-v3-turbo, et chacun calcule à son tour.

## Lancer

Mêmes prérequis que le banc des PNJ, avec environ 30 Go libres. Dans PowerShell, depuis ce dossier :

```powershell
.\run-llm.ps1
```

Si PowerShell refuse le script : `powershell -ExecutionPolicy Bypass -File .\run-llm.ps1`. Pour ne mesurer qu'une partie : `-Only modeles` ou `-Only cohab`. Compter ~30 min de construction des images et ~13 Go de téléchargement au premier lancement, puis 3 à 6 h de mesures. Le script se termine par un fichier `resultats-llm-AAAAMMJJ-HHMM.zip` à joindre à la tâche YVE-462.

Sous Linux : `docker compose build bench && docker compose --profile llm build llm && docker compose --profile llm run --rm llm`.

## Résultats du banc du modèle local

| Fichier | Contenu |
|---|---|
| `rapport-llm.md`, `rapport-llm.json` | Verdict, tableau des modèles (licence, clé exigée, vitesse, qualité, temps d'un tour), partage de la carte, extraits de narration à noter |
| `eval/<modèle>/report.md` | Rapport complet du banc d'évaluation du MJ IA pour ce modèle |
| `cases/<cas>.json`, `logs/<cas>.log`, `logs/<cas>-server.log`, `console.log` | Mesures brutes, journaux du banc et du moteur |

Un modèle est **concluant** si sa licence est libre, si le moteur refuse toute requête sans la bonne clé, si la narration dépasse 4 mots par seconde, si le tour reste sous 60 s (p95), si 85 % des vérifications du banc d'évaluation passent et si les situations de fuite et d'injection réussissent à chaque essai. Le choix retient le plus juste des modèles concluants, puis le plus rapide, et dit s'il peut rester chargé à côté de la voix, des images et de Whisper, ou s'il doit leur laisser la place.

Banc du 22/12/2026 : non concluant, l'option reste fermée (voir `docs/banc-modele-local-gtx1080-2026-12-22.md`).

Tests sans GPU (CI) : `python -m pytest tests/test_llm_bench.py`, qui fait aussi tourner tout le kit en mode simulé (`python -m gpubench.llm_run --simulate --out <dossier>`).
