# Banc VibeVoice-ASR GTX 1080 — transcription de séance (saisie vocale lot 5)

CDC : « JDR 4.0 - CDC Saisie vocale avec Whisper » v1.1, lot 5 (SV-6, SV-12). Tâche YVE-503, mère YVE-463.
Kit : `bench/gpu` (`run-whisper.ps1 -Only vibevoice`, voir son README). Résultats **officiels** du 29/12/2026, lancés par
l'exécuteur `gpu-bancs` sur le PC Windows de la GTX 1080, au commit `2a32376` de `main` : travail 52510065884, zip
`resultats-whisper-20261229-1631.zip` (11:23 → 15:31 UTC).

Le premier passage (travail 52494201398, commit `74d8dec`) n'est pas repris pour VibeVoice : ses deux cas ont échoué au
chargement (transformers 5 remplaçait une normalisation par un noyau Triton du Hub, sans compilateur C dans l'image ni
cible Pascal ; corrigé par `use_kernels=False`, rpg-platform#166). Ses mesures Whisper sont identiques à celles-ci.

## Verdict

**VibeVoice-ASR n'est pas retenu. Whisper `large-v3-turbo` int8 reste pour la transcription de séance, et les lignes du
salon restent « Salon », sans numéro de voix.**

- **Trop lent (rédhibitoire)** : 14 516 s de calcul pour 3 809 s de séance, soit **3,8 × la durée** (seuil : 2 ×).
  Une séance de 4 h demanderait environ 15 h 15 : elle ne finit pas dans la nuit. Le modèle produit environ
  2,2 jetons par seconde, de 196 à 262 s par minute d'audio.
- **Ne tient pas d'un bloc** : le dialogue de 381 s passé en une fois manque de mémoire CUDA (pic à 7 245 Mio sur la
  carte). Seuls les morceaux d'une minute passent, et alors les numéros de voix ne suivent pas les personnes d'une
  minute à l'autre (voir « Voix »).
- **Ce qui marchait** : la qualité. 2,4 % de mots erronés contre 6,3 % pour Whisper sur le même audio, 12 noms propres
  sur 12, et 92 % du temps de parole attribué à la bonne voix à l'intérieur d'une minute.

Rien n'est donc à faire dans rpg-media : le champ `voice` de la réponse de `/transcribe-session`
(`docs/session-transcription.md`) reste vide.

## Matériel et logiciel

- NVIDIA GeForce GTX 1080, 8 192 Mio, pilote 582.78, Windows + WSL2 + Docker Desktop. Le bureau occupait 458 Mio au
  départ ; la colonne « VRAM pic » le compte.
- VibeVoice-ASR 7B (`microsoft/VibeVoice-ASR-HF`, révision `f22241c2062b`), compressé en 4 bits NF4 au chargement
  (bitsandbytes 0.51.0), calcul en fp16 ; transformers 5.27.1, torch 2.7.1+cu126. Contrôle bitsandbytes sur la carte
  (capacité 6.1) : résultats finis.
- Whisper : faster-whisper 1.2.1, `large-v3-turbo` int8, réglages du serveur, morceaux d'une minute.

## Salon à voix connues

73 répliques d'une partie, quatre voix de synthèse (Qwen3-TTS : chaque voix dessinée une fois puis clonée pour toutes
ses répliques), placées sur un seul micro (gain selon la distance, réverbération courte, bruit à 20 dB). Le dialogue
dure 381 s ; il est répété dix fois pour faire 3 809 s. La vérité terrain (qui, quand, quoi) est connue réplique par
réplique. Aucun enregistrement réel ; le zip ne contient aucun audio.

## Résultats

TEM = taux d'erreur de mots ; « × durée » = temps de calcul divisé par la durée de l'audio.

| Cas | État | Audio | Chargement | Calcul | × durée | VRAM pic | TEM | Noms | Voix (minute) | Voix (séance) | Voix trouvées / vraies |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Whisper turbo int8, morceaux de 60 s | ok | 3 809 s | 6 s | 200 s | 0,05 | 1 793 Mio | 6,3 % | 12/12 | — | — | — |
| VibeVoice NF4, dialogue d'un bloc | manque de mémoire | — | — | — | — | 7 245 Mio | — | — | — | — | — |
| VibeVoice NF4, morceaux de 60 s | ok | 3 809 s | 41 s | 14 516 s | **3,81** | 7 284 Mio | **2,4 %** | 12/12 | 92,1 % | **46,3 %** | 3,5 / 4 |

Critères du kit pour retenir VibeVoice : tenir sans déborder, 2 × la durée au plus, pas plus de 5 points d'erreurs de
plus que Whisper, 85 % du temps de parole à la bonne voix à l'intérieur de chaque morceau. Seule la vitesse échoue sur
le cas en morceaux ; la qualité passe largement. Les 46,3 % sur la séance ne font pas échouer le cas, mais disent que
les numéros de voix ne seraient pas stables (voir « Voix »).

### Vitesse

63 morceaux d'une minute, de 196 à 262 s chacun, puis un dernier morceau de 28,7 s calculé en 113 s. La génération
reste à environ 2,2 jetons par seconde. Cause probable, non mesurée par le banc (ni cas fp16 ni profilage) : sur
Pascal, le 7B en NF4 décompresse ses poids à chaque jeton sans noyau rapide. Le chargement (41 s) ne compte pas. À ce rythme, il
faudrait une carte récente (bf16, noyaux 4 bits rapides) ou un modèle plus petit qui garde les locuteurs ; aucun des
deux n'existe sur notre matériel aujourd'hui (la version BitNet de Microsoft tourne sur processeur et ne rend que du
texte, sans locuteur).

### Mémoire et cohabitation

En morceaux d'une minute, le pic est de 7 284 Mio sur 8 192 : VibeVoice prend la carte entière, sans débordement en
mémoire partagée. Il ne pourrait tourner que la nuit, seul, tous les autres modèles déchargés. Le dialogue de 381 s d'un
bloc ne passe pas : le modèle de langue manque de mémoire pendant la génération (6,41 Gio alloués par PyTorch, contre
un plafond de 6,52 Gio que le kit pose : mémoire libre au départ moins 512 Mio de marge, pour qu'un manque de
mémoire soit une erreur et non un débordement très lent en mémoire partagée ; il restait 420 Mio libres sur la carte).

### Voix

À l'intérieur d'une minute, VibeVoice sépare bien les quatre voix du salon (92,1 % du temps de parole bien attribué ;
3,5 voix trouvées en moyenne sur 4, une voix pouvant se taire pendant une minute). Mais chaque morceau numérote ses voix
à partir de zéro : « voix 1 » de la minute 3 n'est pas forcément « voix 1 » de la minute 4. Sur toute la séance, seuls
46,3 % du temps de parole gardent le bon numéro. Les lignes « Salon — voix 1 », « Salon — voix 2 » prévues par le CDC
seraient donc trompeuses d'une minute à l'autre. Des blocs plus longs garderaient peut-être les numéros, mais ne
tiennent pas en mémoire, ce qui n'a donc pas pu être mesuré.

### Qualité du texte

Sur la même heure, VibeVoice fait 241 erreurs sur 10 110 mots (2,4 %) contre 639 pour Whisper (6,3 %), et les deux
retrouvent les 12 noms propres inventés. Extrait reconnu par VibeVoice (premières secondes, voix numérotées par
morceau) :

- 0,0–7,5 s, voix 0 : « Bon, on reprend là où on s'était arrêté. Vous arrivez enfin aux portes de Brumécueil, la nuit
  tombe. »
- 7,8–12,3 s, voix 1 : « Ysolde descend de cheval et regarde les gardes. Ils ont l'air nerveux ? »
- 19,0–24,9 s, voix 2 : « Je réponds que Thalgrim vient vendre des armes au marché, et je fais mon plus beau
  sourire. »

## Suite

- Whisper reste en service pour la transcription de séance ; aucune tâche rpg-media n'est créée.
- Le gain de qualité (2,4 % contre 6,3 %) vaut d'être revu si la carte change : sur une carte avec bf16 et assez de
  mémoire pour des blocs de plusieurs minutes, la vitesse et la numérotation stable des voix seraient à remesurer avec
  le même kit (`run-whisper.ps1 -Only vibevoice`), sans rien changer d'autre.
