# Banc Whisper GTX 1080 — résultats et choix du modèle (lot 0, saisie vocale)

CDC : « JDR 4.0 - CDC Saisie vocale avec Whisper » v1.0, lot 0 (SV-4, SV-6, SV-8). Tâche YVE-415, mère YVE-342.
Kit : `bench/gpu` (`run-whisper.ps1`, voir son README). Résultats **officiels** du 26/12/2026, lancés par
l'exécuteur `gpu-bancs` sur le PC Windows de la GTX 1080, au commit `3d22581e` de `main` :

| Partie | Travail `gpu-bancs` | Zip |
|---|---|---|
| `gpu` (vitesse, erreurs, VRAM) | 51937276950 | `resultats-whisper-20261226-1212.zip` |
| `cohab` (à côté de la voix et des images) | 51933749251 | `resultats-whisper-20261226-1136.zip` |
| `cpu` (dernier recours) | 51943967114 | `resultats-whisper-20261226-1306.zip` |

Le banc lancé à la main le 22/12 (`resultats-whisper-20261223-0024.zip`) n'est pas repris : un autre banc a démarré sur
la carte pendant sa partie cohabitation. Ses mesures sur la carte donnaient les mêmes ordres de grandeur.

## Verdict

**Modèle retenu : faster-whisper `large-v3-turbo` en int8 sur la carte, avec le vocabulaire de l'univers en
`initial_prompt`.**

- **Vitesse (SV-4)** : 0,59 s par phrase en médiane et **0,65 s au p95** à chaud, 1,61 s au pire, pour des phrases de
  2,4 à 7 s. Toutes les phrases sont sous la cible de 2 s, loin du seuil de 4 s.
- **Qualité** : 5,9 % de mots erronés et **83 % des noms propres inventés** retrouvés avec leur orthographe (5,7 % et
  85 % en français). Avec du bruit à 15 dB sous la voix, le taux reste à 5,9 %.
- **Mémoire** : **1 207 Mio** de VRAM, contre 3 479 Mio en float32. C'est ce qui permet de rester chargé à côté du
  modèle d'images (voir « Stratégie mémoire »).

Le choix automatique du kit proposait `large-v3-turbo` en **float32** avec `hotwords` : 5,6 % d'erreurs au lieu de
5,9 %, soit environ un mot de plus sur 300. Je passe outre : le float32 prend 2,2 Gio de plus, et avec le modèle
d'images la carte n'aurait plus la place (7 426 Mio au pic avec l'int8, sur 8 192). Cet écart d'erreurs ne vaut pas une
permutation à chaque phrase.

**Stratégie mémoire : Whisper résident à côté du modèle d'images ; permutation avec le modèle de voix.**

**Secours sans la carte : `small` int8 sur le processeur**, 3,0 s par phrase au p95, sous le seuil de 4 s.

## Matériel et logiciel

- NVIDIA GeForce GTX 1080, 8 192 Mio, pilote 582.78, Windows + WSL2 + Docker Desktop.
- faster-whisper 1.2.1, CTranslate2 4.9.4, torch 2.7.1+cu126.
- Le bureau Windows occupait 845 à 1 083 Mio de VRAM selon le moment ; la colonne « VRAM » le retire.

## Corpus

40 phrases de jeu de synthèse (Qwen3-TTS VoiceDesign, deux voix par langue, français et anglais), de 2,4 à 7,0 s, avec
des noms propres inventés de l'univers. Chaque phrase est aussi passée avec un bruit blanc à 15 dB sous la voix. Aucun
enregistrement réel cette fois. Le zip ne contient aucun audio : seulement les textes reconnus, les temps et les
erreurs.

Réglages comparés : `base` (faisceau 5, sans vocabulaire), `prompt` (noms de l'univers en `initial_prompt`), `hotwords`
(mêmes noms en `hotwords`), `beam1` (glouton, sans vocabulaire).

## Vitesse, erreurs et VRAM sur la carte

À froid = chargement depuis le disque et première phrase ; à chaud = toutes les phrases du meilleur réglage.
TEM = taux d'erreur de mots ; noms = part des noms inventés retrouvés.

| Cas | À froid | Chaud p50 | p95 | max | VRAM | TEM base | prompt | hotwords | beam1 | Noms base | prompt | hotwords |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| small int8 | 2,5 s | 0,33 s | 0,44 s | 1,10 s | 599 Mio | 17,8 % | 8,0 % | 8,8 % | 18,0 % | 5,6 % | 83,3 % | 81,9 % |
| small float32 | 2,0 s | 0,35 s | 0,46 s | 0,47 s | 1 239 Mio | 17,1 % | 7,5 % | 8,9 % | 18,2 % | 6,9 % | 81,9 % | 80,6 % |
| medium int8 | 6,0 s | 0,73 s | 0,93 s | 0,97 s | 1 398 Mio | 14,4 % | 7,5 % | 7,2 % | 15,1 % | 9,7 % | 77,8 % | 76,4 % |
| medium float32 | 5,4 s | 0,83 s | 1,06 s | 1,12 s | 3 784 Mio | 15,8 % | 7,4 % | 7,6 % | 15,3 % | 6,9 % | 76,4 % | 75,0 % |
| **large-v3-turbo int8** | **5,7 s** | **0,59 s** | **0,65 s** | **1,61 s** | **1 207 Mio** | 13,5 % | **5,9 %** | 6,2 % | 14,0 % | 11,1 % | **83,3 %** | 86,1 % |
| large-v3-turbo float32 | 5,4 s | 0,76 s | 0,82 s | 0,83 s | 3 479 Mio | 13,0 % | 5,8 % | 5,6 % | 13,5 % | 11,1 % | 81,9 % | 87,5 % |

Tous les modèles passent la cible de 2 s ; le choix se fait donc sur les erreurs et la mémoire.

- `small` est le plus rapide et le plus léger, mais fait 35 % d'erreurs de plus que `large-v3-turbo` (8,0 % contre
  5,9 %), surtout en français (9,6 % contre 5,7 %).
- `medium` est plus lent et plus lourd que `large-v3-turbo`, pour plus d'erreurs : il n'a aucun intérêt ici.
- Le faisceau glouton (`beam1`) ne fait rien gagner en qualité, et le gain de temps ne sert à rien sous la cible.

Détail du réglage retenu (`large-v3-turbo` int8, `prompt`) :

| Groupe | TEM | Noms | p95 | Phrases |
|---|---|---|---|---|
| français | 5,7 % | 85,0 % | 0,67 s | 48 |
| anglais | 6,5 % | 81,2 % | 0,61 s | 32 |
| sans bruit | 5,9 % | 80,6 % | 0,65 s | 40 |
| avec bruit | 5,9 % | 86,1 % | 0,64 s | 40 |

## Vocabulaire de l'univers (SV-8)

Sans vocabulaire, Whisper ne retrouve que **6 à 11 %** des noms inventés. Avec les noms de l'univers, il en retrouve
**75 à 88 %**, et le taux d'erreur global est **divisé par deux ou plus** (13,5 % à 5,9 % pour le modèle retenu).

`initial_prompt` et `hotwords` se valent à 0,3 point près pour `medium` et `large-v3-turbo` (0,8 à 1,4 point pour
`small`). Le lot 1 utilise `initial_prompt`, le meilleur réglage du
modèle retenu. Il y met les noms de l'univers de la campagne, puis ceux des personnages présents.

## Stratégie mémoire (cohabitation)

Le serveur GPU local garde un modèle d'images (SD 1.5 fp32) ou de voix (Qwen3-TTS 1.7B Base fp32). Le banc charge ce
voisin, le fait calculer, charge Whisper à côté, transcrit les phrases françaises, puis refait calculer le voisin. Il
mesure ensuite une permutation : décharger le voisin, charger Whisper, transcrire une phrase (« vers Whisper ») ; puis
décharger Whisper et recharger le voisin (« retour »). Le voisin est plafonné à la VRAM libre moins 512 Mio : sous
Windows, une carte pleine déborde sans erreur en mémoire partagée, ce qui ne compte pas comme tenir.

| Voisin | Whisper (int8) | Tient ensemble | Phrase la plus lente | VRAM voisin | VRAM les deux | Vers Whisper | Retour |
|---|---|---|---|---|---|---|---|
| images | small | oui | 0,45 s | 5 136 Mio | 5 414 Mio | 1,0 s | 4,1 s |
| images | medium | oui | 0,92 s | 5 136 Mio | 5 926 Mio | 2,8 s | 2,6 s |
| images | **large-v3-turbo** | **oui** | **0,66 s** | 5 136 Mio | 5 958 Mio | **2,4 s** | **2,6 s** |
| voix | les trois | **non** : la voix ne se charge pas seule | — | 7 134 Mio au refus | — | — | — |

VRAM de la carte entière, bureau compris (845 Mio au départ). Le « retour » de `small` (4,1 s) vient de l'ordre des
cas : c'est le premier du banc, le modèle d'images était encore lu sur le disque (premier chargement en 7,5 s, contre
2,7 à 3 s ensuite).

**Images** : Whisper `large-v3-turbo` int8 tient à côté, sans débordement, et les images se recalculent normalement
après lui. Au pic de calcul d'une image, la carte est à 7 426 Mio sur 8 192, bureau compris : il reste environ 750 Mio.
En float32, Whisper prendrait 2,2 Gio de plus : ça ne tiendrait pas (estimation, la cohabitation n'a été mesurée
qu'en int8).

**Voix** : le modèle de voix fp32 ne tient pas sur la carte, **même seul**. Avec le bureau à 845 Mio, le plafond du
banc est de 6,52 Gio ; la voix en a déjà pris 5,99 et en demande encore 0,58 au chargement. C'est cohérent avec le banc
de novembre (7,3 Go pour la voix, plus 1,6 à 2 Go pour le bureau) et avec le banc musique du 22/12. Sur le serveur de
génération, qui n'a pas de plafond, la voix se charge quand même, mais en débordant dans la mémoire partagée. Le
déchargement et le rechargement de la voix ne sont donc pas mesurés.

**Stratégie retenue pour le lot 1** :

1. **Whisper `large-v3-turbo` int8 reste chargé** pendant une séance, à côté du modèle d'images. Une phrase prend alors
   0,6 s environ (p95 0,65 s).
2. **Quand le modèle de voix est chargé, on permute** : décharger la voix, charger Whisper, transcrire. La première
   phrase attend environ **2,4 s** (mesuré avec les images : 0,2 s de déchargement, 1,6 s de chargement, 0,6 s de
   transcription). C'est au-dessus de la cible de 2 s, mais sous le seuil de 4 s. Le rechargement de la voix se fait
   ensuite, en tâche de fond. Le temps de déchargement de la voix reste à confirmer au lot 1.
3. **Premier chargement de la séance** : 5 à 6 s (lecture du modèle sur le disque). Le lot 1 charge Whisper à
   l'ouverture de la séance, avant la première phrase.

## Transcription sur le processeur (dernier recours)

int8 sur le processeur du PC de la GTX 1080 (4 fils dans le conteneur), sur les 20 phrases sans bruit. Réglage
`hotwords`, le meilleur des deux mesurés ici (`base` et `hotwords`).

| Cas | À froid | Chaud p50 | p95 | max | TEM base | TEM hotwords | Noms hotwords |
|---|---|---|---|---|---|---|---|
| **small int8** | **5,7 s** | **2,54 s** | **3,01 s** | **3,05 s** | 12,3 % | **5,0 %** | **83,3 %** |
| medium int8 | 11,1 s | 6,41 s | 7,75 s | 8,19 s | 12,3 % | 4,1 % | 72,2 % |
| large-v3-turbo int8 | 13,0 s | 8,34 s | 8,47 s | 8,51 s | 10,5 % | 4,6 % | 83,3 % |

**Secours sur le processeur : `small` int8 avec le vocabulaire.** Une phrase prend 2,5 s en médiane, 3,0 s au p95 et 3,05 s au pire :
au-dessus de la cible de 2 s, mais sous le seuil de 4 s. `medium` et `large-v3-turbo` dépassent le seuil (7,8 et
8,5 s au p95) : ils ne servent pas de secours. Ce secours ne sert que si la carte est indisponible ; le clavier reste
toujours disponible.

Le banc lancé à la main le 22/12 donnait plus de 9 s par phrase pour `small` sur le processeur. Sa partie processeur
est passée en dernier, quand l'autre banc occupait déjà la machine : ce chiffre n'est pas repris.

## Ce qui reste ouvert

- La voix fp32 déborde déjà seule sur la carte. Réduire sa mémoire relève du CDC Identité des PNJ, pas de ce lot. Si
  elle descend au niveau du modèle d'images (environ 4,2 Gio), Whisper int8 pourra rester chargé à côté d'elle aussi.
- Le corpus est de synthèse. Des enregistrements réels de joueurs (micro de PC portable, accents, bruit de table)
  peuvent changer les taux d'erreur. Le kit les accepte (`D:\gpu-jdr\enregistrements`, jamais publiés) : à relancer
  dès que quelques phrases sont enregistrées.
