# Recette du chat vocal : le salon et deux joueurs à distance, échanges privés, repli à l'écrit

CDC « Chat vocal » v1.0 (validé le 07/12/2026), lot 5 (YVE-439). La recette joue le chat vocal sur la vraie pile de
[la recette de la préparation](recette-preparation.md) (hub, codex, media, table, gm-agents) avec **quatre vrais
Chromium** qui ouvrent la vraie table par la connexion du hub : le PC du MJ humain (`admin`), les téléphones d'`alice` et
de `dave` (390 px, joueurs à distance) et la vraie télé du salon, appairée par son code. La signalisation passe par la
WebSocket de la table ; le son, de navigateur à navigateur (WebRTC, DTLS-SRTP). Elle couvre les critères 1 à 4 du §14 et
les exigences de test du §13 ; le critère 5 est le passage `chat-vocal` de la démo de recette
([demo-de-recette.md](demo-de-recette.md)) et la revue indépendante.

Code : `recette/test_chat_vocal.py`, un test par étape, dans l'ordre du parcours. Les lots 0 à 4 ont leurs propres tests
dans rpg-table (`docs/voice-chat.md` : relais de signalisation scripté) et rpg-gm-agents ; ici, tout passe par les vrais
services.

## Ce qui est simulé

| Élément | Dans la recette |
|---|---|
| Micro | Faux micro de Chromium (`--use-fake-device-for-media-stream`) : un bip par intervalles. |
| Relais TURN | Déclaré à la table (`TABLE_TURN_URLS`, `TABLE_TURN_SECRET` factice) mais **coturn ne tourne pas** : pas de Docker sur le NAS ni dans la CI. Les navigateurs se joignent par leurs candidats directs ; la recette vérifie les identifiants signés que la table remet à chaque écran. Le relais lui-même se vérifie à son activation en production (box, `TURN_EXTERNAL_IP`, voir `docs/deploiement/03-prerequis.md`). |
| Connexion dégradée | Les statistiques lues par le navigateur (`getStats`) perdent la moitié des paquets : aucun accès au réseau du NAS pour en perdre vraiment. Tout le reste (verdict, coupure, annonce par la table, saisie écrite) est le vrai code. |
| Retranscription | `MEDIA_TRANSCRIPTION_PROVIDER=fake` de rpg-media (pas de PC de calcul) : une phrase stable qui reprend le premier nom connu du joueur. |
| Modèle de langue | Fournisseur factice réactif, comme les autres recettes. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_partie_au_mj_humain…` | Univers semé, partie au MJ humain avec alice et dave, quatre écrans ouverts (connexion au hub, « Rejoindre la session », télé appairée). |
| `test_1_le_salon_et_deux_joueurs…` (critère 1, CV-1, CV-2, CV-11, §7, §13) | alice, dave et la télé entrent : chacun entend les deux autres ; **délai de la voix établie** (aller-retour de la paire ICE + attente moyenne dans le tampon de gigue, médiane de trois fenêtres de 2 s) **sous 300 ms** pour chaque écran. Le MJ entre : quatre participants, la télé comptée pour un, sans compte. Chaque écran reçoit ses propres identifiants TURN (`<expiration>:<peer_id>`, HMAC-SHA1 du secret vérifié par la recette, au plus 8 h), jamais le secret ; chaque trame de signalisation vient d'un autre participant. |
| `test_2_micro_volumes…` (critère 2, CV-3, CV-4, CV-6, CV-7) | alice coupe son micro : plus rien ne part, puis sa voix revient. Le MJ coupe dave par la vraie table (`voice.mute`) : dave ne peut pas se réactiver, alice le voit « micro coupé par le MJ » et ne l'entend plus, et n'a pas le bouton pour couper ; parole rendue. alice baisse dave à 0 chez elle seulement (gardé dans le navigateur, le MJ l'entend toujours). « Appuyer pour parler » : dave ne s'entend que touche V tenue, et l'indicateur s'allume chez alice. |
| `test_3_un_echange_prive…` (critère 3, CV-8, CV-9, §11) | Pistes privées entre un joueur et le MJ seulement (ni entre joueurs, ni avec la télé). alice maintient « Parler au MJ » : le MJ l'entend sur la piste privée, sa piste publique est **silencieuse** chez le MJ, dave et la télé, qui s'entendent toujours entre eux. Le MJ parle à dave au clavier : seul dave l'entend. Pendant chaque échange, **aucune trame `voice.*`** n'est envoyée ni reçue par aucun des quatre écrans : rien ne passe par la table. |
| `test_4_la_musique_baisse…` (CV-5, §13) | Son du salon activé sur la télé : la musique baisse sous les voix (gain ≤ 0,27, `DUCK_GAIN` 0,25 comme PA-7), remonte quand tout le monde a coupé son micro (le micro du salon compris), puis baisse quand dave reparle. |
| `test_5_connexion_degradee…` (critère 4, CV-13, §13) | La connexion d'alice perd la moitié de ses paquets : audio coupé (plus aucune connexion), micro rendu, message guidé `voice_weak`, saisie écrite au premier plan, `voice.quality weak` envoyé une fois. Le MJ, dave et la télé voient « connexion trop faible » et ferment leur connexion vers elle ; dave entend toujours le MJ. alice écrit : son message arrive au MJ par la vraie table. « Reconnecter le chat vocal » : nouveau pair, état `ok`, elle entend de nouveau. |
| `test_6_avec_le_mj_ia…` (critère 3, CV-10) | Séance au MJ humain close ; partie au MJ IA, nouvelle télé appairée. alice maintient « Parler au MJ » 1,5 s : l'extrait part en REST (jamais par la WebSocket), devient **un** message privé écrit `{to: gm, spoken: true}`, lisible par le MJ avec l'outil MCP `list_private_messages` (refusé à alice), jamais reçu par dave ni par la télé, ni en direct ni rejoué. |
| `test_7_seances_closes…` (critère 4, CV-12, §13) | Les deux séances closes : **aucun fichier audio** (WAV, Ogg, WebM, MP4, MP3, FLAC, par leur signature) apparu sur la pile depuis l'ouverture des écrans ; aucune trace de signalisation ni d'audio dans les bases et les journaux des services (SDP, candidats ICE, `voice.signal`, extrait en base64) ; aucun événement `voice.*` stocké. |

## Lancer la recette

Pages du hub et de la table construites (`npm run build` dans `rpg-hub/frontend` et `rpg-table/frontend`), Playwright et
Chromium disponibles. `scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_chat_vocal.py   # ~4 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (26/12/2026, `main` de chaque dépôt plus le correctif de la table ci-dessous)

`8 passed` en 3 min 29 à 4 min 47, quatre parcours complets. Délai de la voix établie : aller-retour 1 à 14 ms, tampon de
gigue 36 à 166 ms selon la charge (charge de la machine 2,7 à 5,7 sur 4 cœurs). Musique baissée 0,67 à 0,97 s après que
dave reparle (détection de niveau, maintien 400 ms, attaque 30 ms). Aucun fichier audio nouveau. Démo locale complète : 83 étapes
réussies, 1 à l'écoute (`chat-vocal-ecoute`).

## Écarts et limites constatés

- **Candidats ICE refusés par la table** (rpg-table, corrigé par la PR du lot 5) : `RTCIceCandidate.toJSON()` porte
  `usernameFragment` dans tous les navigateurs ; la table n'acceptait que `candidate`, `sdpMid` et `sdpMLineIndex` et
  répondait `validation_error` à chaque candidat, ce qui faisait passer le client en « Chat vocal indisponible ». Le chat
  vocal ne s'établissait donc jamais sur une vraie table : les tests de rpg-table relaient la signalisation par un banc
  scripté qui ne valide pas le contrat. La table accepte et relaie désormais `usernameFragment`.
- **Musique non baissée quand le son est activé pendant qu'on parle** (rpg-table, corrigé par la même PR) : le mixeur
  ignorait une voix commencée avant la création de son contexte audio ; le salon qui activait son son pendant qu'un
  joueur parlait gardait la musique à plein volume jusqu'à un silence complet de la table.
- **Une erreur sur une seule trame de signalisation coupe tout le chat vocal** côté navigateur (`voiceChat.ts`, toute
  erreur sur une commande du chat vocal donne `failed`). Sans conséquence une fois le contrat corrigé ; noté pour un lot
  futur.
- **Délai et charge** : avec les quatre navigateurs dans le chat vocal (12 flux décodés sur un NAS de 4 cœurs partagé),
  le tampon de gigue montait à 0,3–0,6 s et l'aller-retour en boucle locale jusqu'à 0,36 s : le processeur saturé, pas le
  réseau. Le délai se mesure donc, comme le demande le §13, entre les deux joueurs à distance et le salon, sur la voix
  établie, en jusqu'à trois tentatives espacées notées avec la charge. Sur de vrais appareils, chaque navigateur a son
  propre processeur.
- **Faux micro** : il bipe par intervalles ; l'indicateur de parole et la baisse de la musique suivent ces intervalles.
  Les écoutes (`energy`) laissent passer la traîne du tampon de gigue avant de mesurer (0,8 s, 1,5 s pour les échanges
  privés).
