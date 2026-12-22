# Banc musique GTX 1080 — résultats et choix du modèle (lot 0, musique générée)

CDC : « JDR 4.0 - CDC Musique générée en local » v1.1, lot 0 (MG-8, MG-9, MG-11, §7). Tâche YVE-441, mère YVE-347.
Kit : `bench/gpu` (`run-music.ps1`, voir son README). Banc lancé par Julien le 22/12/2026 sur le PC Windows de la GTX 1080
(`resultats-musique-20261222-1757.zip`, joint à la tâche). Un premier lancement le même jour n'avait rien donné
d'exploitable, à cause de défauts du kit corrigés dans rpg-platform#125.

## Verdict

**Modèle retenu : ACE-Step 1.5 (turbo), en bf16, avec délestage sur le processeur** (`ace15-turbo-offload-bf16`).

- Licence MIT pour le code et les poids : utilisable sans réserve en usage privé (§7).
- Un morceau de 2 min 30 se calcule en **37 s** (plus 11 s de chargement), loin sous la cible de 10 min.
- VRAM : **6 431 Mio** au-dessus du bureau Windows, qui en occupe 850 à 950 Mio : le modèle tient seul sur la carte.
- Les boucles se referment proprement **après découpe** du morceau (voir « Boucles ») : le lot 1 doit couper la fin de
  chaque morceau avant de le boucler.
- Chant : verdict **partiel** à la mesure, probablement oui. Le français est intelligible ; l'écoute de la chanson
  anglaise tranchera (voir « Chant »).

ACE Music v1 Flash n'est pas retenu : sa licence le permettrait, mais il ne s'est pas chargé sur la GTX 1080 dans la
configuration du banc (voir plus bas).

Le choix automatique du kit disait « aucun modèle utilisable ». Je passe outre pour deux raisons :

- il exigeait une boucle réussie sur le morceau **brut**, alors que les boucles passent toutes après découpe ;
- il exigeait une cohabitation réussie, alors que l'échec vient du chargement de la voix seule, pas de la musique
  (voir « Cohabitation avec la voix »).

## Matériel et logiciel

- NVIDIA GeForce GTX 1080, 8 192 Mio, pilote 582.78, Windows + WSL2 + Docker Desktop.
- ACE-Step 1.5.0 (révision des poids `19671f40`) avec torch 2.7.1+cu126 et transformers 4.57.3.
- ACE Music v1 Flash : acemusic 0.3.2 (poids `24af681c`) avec torch 2.14.1+cu126 et transformers 5.27.1.
- Le bureau Windows occupait 846 à 1 188 Mio de VRAM selon le moment ; la colonne « VRAM » le retire.

## Licences (MG-9, MG-11, §7)

| Modèle | Licence | Lien | Utilisable en usage privé |
|---|---|---|---|
| ACE-Step 1.5 | MIT (code et poids) | [fiche](https://huggingface.co/ACE-Step/Ace-Step1.5), [licence du code](https://github.com/ace-step/ACE-Step-1.5/blob/main/LICENSE) | oui, sans condition ; la fiche autorise même l'usage commercial des morceaux |
| ACE Music v1 Flash | ACE Music v1 Flash Community License | [licence](https://huggingface.co/ACE-Music/ACE-Music-V1-Flash/blob/main/LICENSE) | oui, avec mention « ACE Music », sorties interdites à l'entraînement d'un autre modèle, pas d'imitation d'un chanteur réel |

Le banc a relu les deux fiches Hugging Face le jour du lancement : `mit` et `other`, comme attendu.

Texte de la licence MIT d'ACE-Step 1.5 (extrait) : « Permission is hereby granted, free of charge, to any person
obtaining a copy of this software […] to deal in the Software without restriction, including without limitation the
rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software ». Seule
condition : garder l'avis de copyright et la licence avec les copies du logiciel. Les morceaux générés n'en portent
aucune.

## Mesures brutes

Morceaux instrumentaux de 150 s (taverne, forêt elfique, combat) et deux chansons de 60 s (FR, EN).
RTF = temps de calcul / durée produite.

| Cas | Statut | Précision | Chargement | Calcul d'un morceau de 150 s | RTF | VRAM | Chansons |
|---|---|---|---|---|---|---|---|
| ace15-turbo (tout sur la carte) | ne tient pas | fp16 | — | — | — | refusé au plafond de 6,77 Gio | — |
| ace15-turbo-offload | ok | fp16 | 16 s | 33 s | 0,22 | 6 319 Mio | 0/2 (NaN du fp16) |
| ace15-turbo-lm06 (avec le modèle de langue 0.6B) | ok | fp16 | 45 s | 94 s | 0,62 | 6 558 Mio | 0/2 (NaN du fp16) |
| **ace15-turbo-offload-bf16** | **ok** | **bf16** | **11 s** | **37 s** | **0,24** | **6 431 Mio** | **2/2** |
| flash-staged | ne se charge pas | — | — | — | — | — | 0/2 |

- **Tout sur la carte** : le chargement dépasse la VRAM libre dès l'encodeur de texte. Le délestage sur le processeur
  est donc obligatoire.
- **fp16** : les morceaux instrumentaux sortent bien, mais les deux chansons produisent des NaN (débordement du fp16 sur
  Pascal). Le bf16 corrige les chansons pour 10 % de temps en plus : c'est la précision retenue pour tout.
- **Modèle de langue 0.6B** : trois fois plus lent, sans gain mesurable sur les boucles (il les dégrade plutôt). Pas
  retenu ; il reste une piste si l'écoute trouve les morceaux sans structure.

### ACE Music v1 Flash

Le modèle de langue de Flash ne s'est pas chargé : `CUDA error: out of memory` au chargement, pour les cinq morceaux.
Le kit l'a lancé en mode « staged » (un seul modèle sur la carte à la fois), avec Transformers et le modèle de langue
**en BF16** (dossier `lm`, environ 4 Gio), car aucune précision n'était demandée. Or, pour une carte de 8 Go, la
documentation de Flash prévoit un modèle de langue **en INT8 ou INT4** (4,2 Gio en INT8, mesurés seulement sur une
RTX 3080). Le banc n'a donc pas mesuré Flash dans la précision prévue pour 8 Go. Une précision réduite avec Transformers
sur Pascal n'a pas été testée.

MG-11 ne demandait Flash qu'en second choix, et ACE-Step 1.5 suffit : Flash n'est pas retenté. Le banc serait à
relancer en INT4 seulement si l'écoute des morceaux d'ACE-Step déçoit.

## Boucles (MG-8)

Le banc juge la jointure du morceau brut : silence de bord d'au plus 1 s, saut de niveau d'au plus 6 dB, ressemblance
de timbre d'au moins 0,8. **Aucun morceau brut ne passe**, pour une raison simple : ACE-Step termine chaque morceau
comme une chanson, par un fondu ou un silence (3 à 13 s), et la fin ne ressemble plus au début.

J'ai donc cherché, sur les vrais morceaux du zip et avec les mêmes mesures, le meilleur point de coupe entre 120 s
(2 min, minimum de MG-8) et la fin, par pas de 0,5 s, après le silence de début :

| Morceau (bf16) | Brut : saut / timbre / silence de fin | Coupe | Boucle | Saut | Timbre | Jointure |
|---|---|---|---|---|---|---|
| taverne | 6,1 dB / 0,84 / 13,4 s | 133,5 s | 2 min 14 | 3,8 dB | 0,85 | oui |
| forêt elfique | 0,8 dB / 0,88 / 2,9 s | 147,0 s | 2 min 26 | 1,7 dB | 0,87 | oui |
| combat | 17,1 dB / 0,83 / 6,3 s | 138,0 s | 2 min 18 | 0,2 dB | 0,99 | oui |

Valeurs brutes du kit ; les mesures après coupe sont recalculées sur les OGG du zip, à 0,01 près des
valeurs du kit. Les six morceaux des deux cas fp16 passent aussi, avec une coupe trouvée entre 90 s et la fin. Ces mesures restent
grossières : elles ne disent pas si la coupe tombe sur un temps fort. Les extraits d'écoute des trois jointures
coupées sont joints à la tâche (`jointures-coupees.zip`).

Conséquences pour le lot 1 :

1. Ne jamais boucler le morceau brut. Le lot 1 demande 3 min au modèle, coupe les silences de bord, puis cherche le
   point de coupe dont la fin ressemble le plus au début, au-delà de 2 min, et enchaîne avec un fondu de 2 s.
2. Le morceau est rejeté si aucun point ne passe les seuils du banc. Il est alors régénéré avec une autre graine
   (45 s de plus), ou c'est la bibliothèque libre qui joue (MG-1).
3. La description envoyée au modèle garde « instrumental, steady tempo, loopable background music », qui limite les
   changements de tempo.

## Chant (lot 5)

Whisper `medium` sur les chansons du cas bf16 :

| Langue | Taux d'erreur de mots | Ce qu'on entend |
|---|---|---|
| Français | 26 % | Toutes les lignes sont chantées. Les erreurs portent sur les noms propres et les liaisons : « sanglidon » pour « Sanglier d'or », « Il solderie » pour « Ysolde rit ». |
| Anglais | 54 % | Les deux premiers vers et le début du refrain sont transcrits à un mot près (« While Thalgrim » pour « Old Thalgrim »), puis Whisper s'arrête (1,4 s de calcul pour 60 s d'audio). Le taux vient sans doute surtout de cette transcription coupée, mais la suite peut aussi être inintelligible. |

Verdict : **partiel** à la mesure, probablement oui. Le français est utilisable ; les noms propres inventés seront
parfois déformés, et le lot 5 peut les écrire phonétiquement dans les paroles. Pour l'anglais, l'écoute de
`song-en.ogg` tranchera.

## Cohabitation avec la voix

- **Ensemble : impossible.** La musique prend environ 6,3 Gio et la voix Qwen3-TTS 1.7B fp32 plus de 6 Gio : les deux ne tiennent
  pas sur 8 Go. C'était attendu (ID-11 : un seul modèle chargé à la fois).
- **Permutation dans un même processus : non mesurée.** Le cas de cohabitation (avec `ace15-turbo-offload`, en fp16)
  chargeait d'abord la voix seule, sous le plafond de VRAM
  ajouté par rpg-platform#125 (VRAM libre moins une marge, soit 6,77 Gio). Or la voix fp32 a besoin d'au moins 7,7 Gio au
  chargement (6,53 Gio alloués, puis 1,16 Gio demandés) : elle a été refusée avant que la musique entre en jeu. Ce n'est pas un défaut du modèle de musique.
- **Permutation par processus : vérifiée.** Chaque cas tourne dans son propre conteneur, et la VRAM revient au niveau du
  bureau (846 à 947 Mio) au début de chaque cas suivant. Le pilote rend donc toute la mémoire quand le processus de
  musique se termine.

Conséquence pour le lot 1 : la génération musicale tourne **dans un processus à part**, lancé par le gpu-worker quand
la file de la carte est vide (MG-3, dernière priorité), après déchargement de la voix, et qui se termine à la fin du
lot de morceaux. Le retour à la voix ne dépend ainsi d'aucune libération de mémoire dans le processus.

Remarque pour l'identité des PNJ : le pic de chargement de la voix VoiceDesign fp32 (au moins 7,7 Gio) dépasse la VRAM
dédiée libre à côté du bureau Windows. En novembre, elle se chargeait sans doute en débordant sur la mémoire partagée de
Windows, plus lente. Ça n'empêche pas la musique ; ce point est à surveiller si la voix ralentit.

## Temps GPU

| Volume | Calcul |
|---|---|
| 1 morceau de 2 min 30 | 37 s, plus 11 s de chargement une fois par lot |
| 1 morceau de 3 min (avant découpe) | environ 45 s, en extrapolant le RTF de 0,24 |
| 10 morceaux de 3 min pour une campagne (lieux et ambiances) | environ 8 min |
| 1 régénération (boucle refusée) | environ 45 s |

La génération par lot, à la préparation (MG-3), tient donc en quelques minutes : bien moins qu'une nuit de voix de PNJ.

## Écoute

Julien n'a pas encore rempli `ecoute-musique.md`. Le choix repose sur les mesures. L'écoute des morceaux du cas bf16
(`audio/ace15-turbo-offload-bf16/` dans le zip) peut encore changer :

- le verdict chant en anglais ;
- le choix du modèle de langue (le 0.6B si les morceaux manquent de structure) ;

mais pas le modèle : c'est le seul qui a tourné dans le banc.
