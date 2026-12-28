# Banc identité GTX 1080 — Fish Speech, ComfyUI, LivePortrait (lot 0, identité v1.2)

CDC : « JDR 4.0 - CDC Identité visuelle et sonore des PNJ » v1.2, lot 0 (ID-13). Tâche YVE-461, mère YVE-232.
Kit : `bench/gpu` (`run-identite.ps1`, voir son README). Résultats **officiels** du 26/12/2026, lancés par l'exécuteur
`gpu-bancs` sur le PC Windows de la GTX 1080 :

| Partie | Commit de `main` | Travail `gpu-bancs` | Zip |
|---|---|---|---|
| `all` (voix, ComfyUI, LivePortrait) | `52631cba` | 51952228749 | `resultats-identite-20261226-1448.zip` |
| `comfy` (relance) | `fea9f088` | 51965071100 | `resultats-identite-20261226-1606.zip` |

Dans la partie `all`, ComfyUI s'est arrêté au démarrage : triton, chargé par ComfyUI, cherchait un compilateur C absent
de l'image. rpg-platform#138 retire triton de l'image (il ne sert pas sur une carte Pascal). Seule la partie `comfy` a
été relancée ; les autres résultats viennent de la partie `all`.

## Verdict

- **Voix : Fish Speech S1-mini en fp32, avec marqueurs d'émotion** (choix de Julien à l'écoute,
  voir « Décision après écoute et regard »).
  Fish Speech tient la cadence de nuit, Qwen3-TTS Base non.
- **Images : ComfyUI utilisable** comme moteur local, mais la qualité de SD 1.5 ne
  convient pas (voir « Décision après écoute et regard »). 4 portraits sur 4 refaits **à l'identique** (écart 0,00) depuis
  la recette et la graine enregistrées dans le PNG ; la variante reprend la même graine. 19,4 s par image, 12 % plus lent que
  diffusers (17,4 s au banc du 27/11), chargement compris.
- **LivePortrait : mesure seulement**, comme le demande le CDC. Environ 12 s de calcul par seconde de vidéo : un univers
  type demanderait 11 h, il ne tient pas dans une nuit. Le lot 6 devra animer à la demande ou seulement quelques
  répliques.

## Décision après écoute et regard (Julien, 28/12/2026)

- **Voix : Fish Speech S1-mini en fp32, avec les marqueurs d'émotion.** Le fp32 est nettement meilleur que le fp16 à
  l'écoute. Il occupe presque toute la carte (8 032 Mio) : il tourne seul, la nuit, sans Whisper à côté.
- **LivePortrait : rendu jugé parfait** sur les deux vidéos. Le coût de calcul reste celui mesuré plus bas.
- **Images : la reproduction ComfyUI convient, la variante s'éloigne trop du personnage.** Surtout, les portraits SD 1.5
  sont jugés de trop basse qualité, peu réalistes et peu jolis : Julien propose de passer à un générateur payant
  (Nano Banana, c'est-à-dire Gemini image). Ce changement de moteur et sa dépense sont traités dans une tâche à part.

## Matériel et logiciel

- NVIDIA GeForce GTX 1080, 8 192 Mio, pilote 582.78, Windows + WSL2 + Docker Desktop.
- Images Docker du kit `bench/gpu` (`Dockerfile.fish`, `Dockerfile.comfy`, …), versions figées dans le kit.

## Licences

| Candidat | Licence | Usage privé |
|---|---|---|
| Fish Speech S1-mini | Code Apache 2.0, poids **CC-BY-NC-SA 4.0** (non commercial, attribution, partage à l'identique) | oui ; à revoir si l'usage s'élargit ou devient commercial |
| Qwen3-TTS 1.7B | Apache 2.0 | oui |
| ComfyUI v0.49.3 + SD 1.5 | GPL 3.0 (lancé à part, rien n'est lié au code), CreativeML OpenRAIL-M | oui |
| LivePortrait | MIT ; détecteur InsightFace buffalo_l réservé à la recherche non commerciale | oui ; à revoir sinon |

## Voix (ID-13)

Même voix de référence (Qwen3-TTS VoiceDesign) clonée par chaque moteur, pour deux PNJ (nain ronchon, voleuse), sur une
réplique neutre et trois d'émotion (peur, colère, menace). Fish Speech les dit aussi avec un marqueur d'émotion
(`(scared)`, `(angry)`, `(scornful)`). RTF = temps de calcul / durée produite. Univers type : 560 répliques de 6 s.

| Cas | Répliques | Chargement | RTF | VRAM (carte entière au pic) | Univers type | Utilisable (RTF ≤ 10) |
|---|---|---|---|---|---|---|
| Qwen3-TTS Base 1.7B fp32 | 8/8 | 12 s | 11,75 | 8 039 Mio sur 8 192 | 10 h 58 | non |
| Fish Speech S1-mini fp32 | 14/14 | 125 s | 3,84 | 8 032 Mio sur 8 192 | 3 h 35 | oui |
| Fish Speech S1-mini fp16 | 14/14 | 25 s | 4,91 | 6 132 Mio sur 8 192 | 4 h 35 | oui |

- **Qwen3-TTS est deux fois plus lent qu'au banc du 27/11** (RTF 5,61, `banc-gtx1080-2026-11-27.md`). Le bureau
  occupait 864 Mio au départ (192 Mio pendant Fish Speech) et la carte a fini à 153 Mio du plein : sous Windows, une carte pleine déborde sans erreur
  dans la mémoire partagée, ce qui ralentit le calcul. C'est la cause probable, non vérifiée ; le banc Whisper a aussi vu la voix fp32 déborder seule. Même à 5,6, Qwen3-TTS
  demande 5 h 14 pour un univers type.
- **Fish Speech fp32 frôle aussi le plein** (8 032 Mio). Le fp16 est un peu plus lent (sur Pascal, le fp16 n'accélère
  pas le calcul) mais laisse 2 Gio libres : c'est lui qui pourrait cohabiter avec Whisper (1,2 Gio,
  `banc-whisper-gtx1080-2026-12-26.md`). D'où la proposition fp16, faite sous réserve de l'écoute ; à l'écoute, Julien a retenu le fp32
  (voir « Décision après écoute et regard »).
- L'émotion et la ressemblance ne se mesurent pas automatiquement : la grille `ecoute-identite.md` les note de 1 à 5.

## Images : ComfyUI (ID-13)

SD 1.5 fp32, 512×768, 25 pas, euler/normal, le même modèle que le serveur GPU actuel. Chaque portrait est refait depuis
la recette (workflow et graine) que ComfyUI écrit dans le PNG, puis décliné en variante (même graine, « wearing a red
hood » ajouté au texte). Écart moyen par pixel sur 255. ComfyUI tourne sans cache (`--cache-none`) : le temps par image
compte le rechargement du modèle et majore le temps réel.

| Portrait | Graine | Calcul | Refait | Écart de la reproduction | Écart de la variante |
|---|---|---|---|---|---|
| nain | 11 | 20,1 s | 19,6 s | 0,00 | 23,9 |
| nain | 22 | 19,2 s | 19,2 s | 0,00 | 11,4 |
| voleuse | 11 | 19,2 s | 19,2 s | 0,00 | 21,2 |
| voleuse | 22 | 19,2 s | 19,6 s | 0,00 | 24,5 |

Aucune image noire. VRAM : 4 941 Mio au-dessus du bureau (pic 5 516 Mio). Diffusers : 17,4 s par image au banc du
27/11.

Le cadrage 512×768 coupe parfois la tête (portrait en pied) : sans importance pour la reproduction, mais LivePortrait
a besoin d'un visage entier. Le lot 6 devra demander un cadrage buste.

## Portrait animé : LivePortrait (mesure seulement)

ComfyUI n'ayant pas tourné dans la partie `all`, LivePortrait a animé la photo d'exemple qu'il fournit (`s0.jpg`) avec
une vidéo de conduite livrée. Il anime d'après une vidéo, pas d'après l'audio : la synchronisation avec la réplique
demandera une étape de plus au lot 6. Le temps compte toute la commande (chargement, détection du visage) sur 3,1 s de
vidéo et majore donc le coût d'une longue réplique. Cette partie n'est pas relancée : la mesure ne dépend pas du
portrait.

| Cas | Vidéo | Calcul | s de calcul par s de vidéo | VRAM delta | Univers type |
|---|---|---|---|---|---|
| fp32 | 3,1 s | 38,4 s | 12,3 | 5 927 Mio | 11 h 29 |
| fp16 | 3,1 s | 37,1 s | 11,9 | 5 439 Mio | 11 h 06 |
