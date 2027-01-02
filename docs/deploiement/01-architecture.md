# 1. Architecture

## Les huit dépôts

| Dépôt | Rôle | Sous-domaine |
|---|---|---|
| `rpg-platform` | Assemblage : compose global, Traefik, scripts de déploiement, sauvegarde, recette, contrats communs ; seul conteneur propre : le collecteur de santé `rpg-sante` (`sante/`) | — (aucune route publique) |
| `rpg-hub` | Comptes, SSO et jetons JWT (émetteur du JWKS), campagnes, sessions, journal, front principal, OAuth « Claude comme MJ » | `hub.` |
| `rpg-rules` | Règles SRD 5.2.1 FR/EN en lecture seule : web, REST, MCP. Public par conception | `rules.` |
| `rpg-codex` | Univers, lore, scénarios, PNJ, préparation | `codex.` |
| `rpg-characters` | Fiches et état des personnages, validés contre les règles | `characters.` |
| `rpg-media` | Images, voix et musique générée (fournisseurs distants ou PC à GTX 1080), assets, visibilité | `media.` |
| `rpg-gm-agents` | MJ IA (arbitre, narrateur, directeur de scène) et passerelle MCP « Claude comme MJ » | `gm-agents.` |
| `rpg-table` | Table en temps réel : WebSocket, battlemap, dés, tours, jets cachés | `table.` |

Chaque service vendore la bibliothèque d'identité commune `rpg-kit` (roue dans `vendor/`, épinglée par sha256).

## Services du compose (`compose.yaml`)

| Service compose | Image / rôle | Démarre après |
|---|---|---|
| `rpg-postgres` | `pgvector/pgvector:pg16` ; une base et un rôle par service, réseau interne `db`, aucun port publié | — |
| `rpg-hub-init` | Exécution unique : migrations du hub et première clé de signature si aucune n'existe | `rpg-postgres` sain |
| `rpg-hub` | Hub | `rpg-hub-init` terminé |
| `rpg-rules` | Règles | `rpg-hub` sain |
| `rpg-media` | Médias | `rpg-hub` sain |
| `rpg-characters` | Personnages | `rpg-hub` sain |
| `rpg-codex-migrate` | Exécution unique : `rpg-codex migrate` | `rpg-postgres` sain |
| `rpg-codex` | Codex | `rpg-codex-migrate` terminé, `rpg-hub` sain |
| `rpg-gm-agents` | MJ IA | `rpg-hub`, `rpg-rules`, `rpg-characters`, `rpg-codex` et `rpg-media` sains |
| `rpg-gm-agents-identities` | Architecte d'univers en continu : `rpg-gm-agents identities --watch` vide la file de tâches du codex (portraits et voix des PNJ, images des lieux, tables aléatoires proposées, fiche de direction artistique et sa planche). Même image, mêmes volumes et même environnement que `rpg-gm-agents` (jetons de service, URL MCP, plafonds `GM_AGENTS_ARCHITECT_MAX_*`) ; aucun port, aucune route Traefik, pas de sonde de santé (celle de l'image vise le port 8000). **Un seul processus** : il garde ses jobs en mémoire, ne pas le répliquer | `rpg-gm-agents` sain |
| `rpg-gm-agents-prepare` | Préparation des scènes en continu : `rpg-gm-agents prepare --watch` vide la file de préparation du codex ; mêmes réglages que ci-dessus, un seul processus | `rpg-gm-agents` sain |
| `rpg-table` | Table | `rpg-postgres` et `rpg-hub` sains |
| `rpg-turn` | `coturn/coturn` (`TURN_IMAGE`) : relais audio TURN du chat vocal (CDC Chat vocal, lot 0, CV-11), profil compose `turn` (production seulement, `COMPOSE_PROFILES=turn`) ; seul service à ports publiés (`TURN_PORT` UDP/TCP, `TURN_MIN_PORT`–`TURN_MAX_PORT` UDP), sans Traefik ni volume, réseau `turn` (sortie), refuse de relayer vers les adresses privées | — |
| `rpg-relais` | Relais interne (YVE-540) : porte sur le réseau `proxy` les alias `<service>.<PLATFORM_DOMAIN>` des sept services et recopie le TCP du port 443 vers Traefik (`RELAIS_CIBLE`, défaut `traefik:443`) sans déchiffrer, pour que les appels entre services restent sur le NAS ; image de `rpg-sante` (`python -m rpg_sante relais`), rien n'est écrit (le volume anonyme hérité de l'image reste vide) ; `/healthz` (réseau `sante`) orange si un nom se résout vers une adresse publique, rouge si Traefik est injoignable ([3. Prérequis](03-prerequis.md#relais-interne-entre-services)) | — (arrêté : les appels repassent par Internet) |
| `rpg-sante` | Collecteur de santé (page santé, lots 1, 4 et 5) : sonde `/healthz` des sept services toutes les 30 s, relève leurs journaux toutes les 10 s, calcule le voyant, envoie les alertes Pushover, garde 14 jours de détail puis un historique compressé jusqu'à 60 jours ; réseaux `sante` (interne) et `alertes` (sortie vers Pushover), sans route Traefik | — (tolère les services absents) |

Réseaux : `proxy` (réseau externe `proxy-rpg`, Traefik ↔ services, et le relais `rpg-relais` qui y porte les noms publics), `db` (interne, Postgres seulement), `sante` (interne :
le collecteur, les sept services et le hub), `alertes` (sortie vers `api.pushover.net`, le collecteur seul) et `turn`
(sortie du relais audio `rpg-turn` vers les joueurs). Volumes : `postgres_data`, `hub_data`, `rules_data`, `media_data`,
`characters_data`, `codex_data`, `gm_agents_data`, `table_data`, `sante_data` (mesures et journaux de la page santé).

## Comment ils se parlent

- **Navigateur → services** : HTTPS par Traefik, un sous-domaine par service (`<sous-domaine>.<PLATFORM_DOMAIN>`), HTTP
  redirigé vers HTTPS, en-têtes de sécurité, limitation de débit sur les routes de connexion du hub.
- **SSO du hub** : le hub signe les jetons (RS256) et publie `https://hub.<PLATFORM_DOMAIN>/.well-known/jwks.json` ; chaque
  service vérifie les jetons contre ce JWKS **en HTTPS par le nom public**. Les pages web des services renvoient vers le hub
  et reviennent sur leur `/auth/callback`.
- **Service → service** : REST (`/api/v1/...`) et MCP (`/mcp`) en HTTPS par les noms publics, avec un jeton de service
  obtenu du hub à partir du secret de client machine du service ([4. Secrets](04-secrets.md)). Sur le réseau `proxy`, ces
  noms se résolvent vers `rpg-relais`, qui recopie la connexion vers Traefik : l'appel reste sur le NAS, le certificat
  reste celui de Traefik et reste vérifié ([relais interne](03-prerequis.md#relais-interne-entre-services)).
- **MJ IA** : `rpg-gm-agents` appelle les MCP de rules, characters, codex, media et table (`*_MCP_URL`) et le fournisseur
  d'IA (`LLM_PROVIDER`).
- **Journal de campagne en PDF** (exports PDF, lot 2) : le hub appelle gm-agents
  (`POST /api/v1/campaigns/{id}/journal-texts`, origine `HUB_GM_AGENTS_ORIGIN`) et media (`GET /api/v1/assets`, fichiers,
  origine `HUB_MEDIA_ORIGIN`) avec un jeton frais du membre qui exporte ; le PDF est rendu en mémoire par le hub et jamais
  écrit sur disque (contrat : `docs/journal-pdf.md` de rpg-hub).
- **Journal souvenir de fin de campagne** (exports PDF, lot 3) : quand le MJ termine la campagne, le hub écrit le même
  journal (versions joueurs et MJ, en français et en anglais) avec un jeton frais du MJ et le **garde dans sa base**
  (table `campaignsouvenir`, migration Alembic `0017`) : seul PDF conservé, sauvegardé avec la base `hub` (quelques Mo par
  campagne terminée).
- **Observateurs** (rôle observateur, lot 0) : le hub tient les observateurs des campagnes (table `observer`, migration
  Alembic `0018`, aucune donnée existante touchée) ; la table les admet en lisant `GET /api/v1/sessions/{id}/observer`
  avec son jeton machine (contrat : `docs/observers.md` de rpg-hub). Aucun service, secret ni variable nouveaux.
- **Capteur de bugs du signalement** (messages d'erreur guidés v1.1, lot 4) : le hub garde le numéro et l'état technique
  de chaque signalement, et sa capture d'écran facultative (tables `reportcapture` et `reportcounter`, colonnes `number`
  et `state` de `playerreport`, migration Alembic `0019` ; les signalements existants reçoivent un numéro). Captures de
  2 Mo au plus, 5 par compte et par minute, purgées à 30 jours avec leur signalement : quelques dizaines de Mo au plus
  dans la base `hub`, sauvegardés avec elle. Seule la session de l'admin les ouvre. Aucun service, secret ni variable
  nouveaux (la version de l'écran est `RPG_VERSION`, déjà posée).
- **Partage d'univers** (CDC « Partage d'univers, monde partagé et co-création », lot 0) : le codex garde le niveau de
  partage des univers et des scénarios, les personnes qui les reçoivent et les campagnes de ces personnes (tables
  `codex_share`, `codex_share_recipient` et `codex_shared_campaign`, migration **27** du codex). Le hub garde les liens
  de partage à usage unique (table `universesharelink`, migration Alembic `0020`). Aucune donnée existante n'est
  touchée : tout univers reste privé tant que son créateur ne le partage pas. Aucun service, secret ni variable nouveaux.
- **Monde partagé** (même CDC, lot 3) : le codex garde les mondes partagés par plusieurs campagnes d'un univers, leurs
  campagnes et leurs événements officiels (tables `codex_world`, `codex_world_campaign` et `codex_world_event`, migration
  **28** du codex) ; rpg-gm-agents garde les nouvelles du monde lues une fois par séance du MJ IA (table
  `world_news_delivery`, créée au démarrage). Aucune donnée existante n'est touchée : aucune campagne n'est dans un monde
  tant que le créateur ne l'y relie pas. Le MJ IA garde les droits que le hub lui accorde déjà (`codex:write` sur son
  jeton, `read` sur la campagne). Aucun service, secret ni variable nouveaux.
- **Systèmes de règles par univers et par campagne** (CDC « Systèmes de règles multiples », lot 3) : le codex garde les
  systèmes compatibles de chaque univers (colonne `editions` de `codex_universe`, migration **29** du codex, remplie avec
  l'édition actuelle de chaque univers) et, pour le rattachement, les univers en texte seul en attente et les éditions
  déjà vues (tables `codex_text_only_wait` et `codex_rules_edition`, même migration) ; aucune autre donnée touchée. Le hub fait choisir le système d'une nouvelle
  campagne parmi eux (pas de migration). Le codex rattache seul un univers en texte seul dès que rpg-rules publie son
  système : il interroge `https://rules.<domaine>` (`/api/v1/editions`, `/api/v1/systems`) au démarrage puis toutes les
  `CODEX_RULES_ATTACH_SECONDS` secondes (facultative, 300 par défaut, 0 la coupe), avec l'origine déjà configurée
  (`CODEX_RULES_ORIGIN`). Aucun service ni secret nouveaux.
- **Co-création** (même CDC, lot 2) : le codex garde l'historique des modifications de chaque univers de base (table
  `codex_history`) et range les propositions des contributeurs dans la file de l'avant / après (colonnes `origin` et
  `proposed_by_name` de `codex_pending_change`, contrainte élargie à la création) : migration **30** du codex. Le hub
  garde le rôle des invités d'un univers (colonne `role` de `universecocreator` et `universeinvitation`, migration
  Alembic `0021` ; les co-créateurs existants le restent) et ajoute le nom du membre (claim `name`) aux jetons du codex.
  Le Studio reçoit l'édition simultanée par Server-Sent Events (`GET /api/v1/universes/{slug}/live`, connexion longue,
  une ligne toutes les 15 s) : tenue en mémoire du seul processus codex, rien à configurer dans Traefik. **Ordre** : le
  codex 30 avec ou avant le hub 0021, car un codex plus ancien refuse un jeton dont un univers porte le rôle
  `contributor`. Aucun service, secret ni variable nouveaux.
- **Droits du partage** (même CDC, lot 1 : copie à soi, mises à jour proposées, retrait) : la migration **31** du codex ajoute la permission de copie
  au partage de l'univers (refusée pour tous les partages existants) et deux tables vides, `codex_universe_copy` et
  `codex_copy_baseline`. Aucun service, secret ni variable nouveaux.
- **Bibliothèque publique** (même CDC, lot 4) : le hub garde les publications et leur déclaration de droits, les avis et
  les signalements (migration Alembic `0022`). Le codex sert la fiche des univers et scénarios publics
  (`GET /api/v1/library`, lu avec le jeton du membre), porte le genre et l'illustration de l'univers et le retrait décidé
  par la modération (`PUT /api/v1/universes/{slug}/withdrawal`, jeton de l'admin, rôle `admin`) : colonnes
  `codex_universe.genre`, `codex_universe.cover` et `codex_share.withdrawn_at`, ajoutées vides par la migration **32**
  du codex. **Ordre** : le codex 32 avec ou avant le hub qui appelle `withdrawal` (rpg-hub après YVE-509), sinon un
  retrait de la modération reste sans effet dans le codex (`codex_private: false`, la bibliothèque du hub le cache
  quand même). Aucun service, secret ni variable nouveaux.
- **Bibliothèque musicale de l'univers** (musique générée, lot 2) : le codex tient les morceaux générés de chaque univers
  (tables `codex_music_request` et `codex_music_track`, migration **24** du codex, aucune donnée existante touchée). Il
  soumet lui-même les jobs `music` de rpg-media et les suit, avec les portées déjà accordées au codex
  (`media:generate media:prepare media:read`, lot 4 : rpg-media refuse une soumission sans `media:generate`) ; la table relaie au pupitre le morceau choisi depuis le codex (WAV de 20 Mo au plus). Aucun
  service, secret ni variable obligatoire nouveaux : `CODEX_MUSIC_PROVIDER` (`default`, ou `fake-music` sur une pile de
  test sans carte graphique) reste à sa valeur par défaut en préprod et en production.
- **Chansons du monde du jeu** (musique générée, lot 5) : table `codex_song` et colonnes `song_id` / `song` des tables
  de la bibliothèque musicale (migration **25** du codex, aucune donnée existante touchée). gm-agents écrit les paroles
  pendant la préparation (outils MCP du codex sous `codex:prepare`, déjà accordé) ; le créateur les valide dans le Studio,
  et seule cette validation fait soumettre le job chanté à rpg-media, qui refuse toute chanson sans paroles validées.
  Aucun service, secret ni variable nouveaux. Pour chanter, le serveur du **PC à GTX 1080** doit être reconstruit depuis
  rpg-media (`docker/gpu-worker`, route `/music` avec paroles) ; un serveur plus ancien refuse la chanson
  (`provider_unavailable`), les morceaux instrumentaux continuent.
- **Voix des PNJ par Fish Speech** (identité v1.2, YVE-496) : sur le **PC à GTX 1080**, les répliques des PNJ sont
  clonées par Fish Speech S1-mini fp32 (poids CC-BY-NC-SA 4.0, usage privé seulement) ; la conception d'une voix reste
  sur Qwen3-TTS. Les répliques fétiches de peur, de colère et de menace portent `speech.emotion` (rpg-gm-agents →
  rpg-media → serveur du PC) : ordre **serveur du PC, puis rpg-media, puis (ou avec) rpg-gm-agents**. Un rpg-media plus
  ancien refuse ce champ dès la demande de rpg-gm-agents (422) ; un serveur du PC plus ancien le refuse aussi, et
  rpg-media marque ces répliques `provider_unavailable`. Le serveur du PC est reconstruit par le workflow `maj-serveur`
  du dépôt privé gpu-bancs ; il lit les poids, protégés sur Hugging Face, dans le volume du banc
  `rpg-gpu-bench_hf-cache` (lecture seule) : aucun secret nouveau, mais ce volume doit exister (sur un nouveau PC,
  lancer d'abord la partie voix du banc d'identité), sinon le serveur ne démarre pas. En fp32, Fish occupe presque toute
  la carte (8 032 Mio sur 8 192) : il décharge Whisper et l'image, la dictée passe d'abord, d'où la génération des
  répliques la nuit. Aucun service, secret, migration ni variable obligatoire nouveaux sur le NAS. Contrat :
  `docs/local-gpu.md` de rpg-media.
- **Direction artistique par univers** (lot 1, YVE-251) : à chaque image d'un univers, rpg-media lit la partie
  « images » de la fiche auprès du codex (`MEDIA_CODEX_ORIGIN`, `GET /api/v1/universes/{slug}/art-direction/generation`,
  jeton de service `codex:read` du client `media`) et la met à la place du style fixe. Codex absent, fiche vide ou droit
  manquant : la charte commune, la génération continue. Aucune migration ; ordre indifférent (un rpg-media plus récent
  que le codex reçoit `not_found` et applique la charte). Contrat : `docs/art-direction.md` du codex,
  `docs/image-providers.md` de rpg-media.
- **Direction artistique par univers** (lot 2, YVE-252) : créer un univers met en file, dans le codex, la tâche
  `art_direction` (migration codex **33**, automatique, `rpg-codex-migrate`). L'architecte de rpg-gm-agents
  (`rpg-gm-agents identities`, jetons `codex:prepare` et `media:prepare` existants) propose la fiche et fait générer par
  rpg-media la planche de référence : un PNJ, un lieu, un objet (nouveau type d'image `item`) et un extrait de musique
  (`GM_AGENTS_ART_BOARD_MUSIC_PROVIDER`, facultatif, `default` = PC de calcul ; absent, la planche est prête sans
  musique). Aucun secret, aucun droit nouveau. Ordre : le codex avant ou avec rpg-gm-agents (un codex plus ancien refuse
  le type de tâche et le passage de l'architecte échoue jusqu'à sa mise à jour). **Limite actuelle** : aucun service de
  `compose.yaml` ne lance encore `rpg-gm-agents identities` (ni `prepare`) ; tant que YVE-523 ne l'ajoute pas, la tâche
  reste « en file » en préprod et en production, comme les portraits des PNJ et les images des lieux. Contrat :
  `docs/art-direction.md` du codex, `docs/npc-identity.md` de rpg-gm-agents.
- **Direction artistique par univers** (lot 3, YVE-253) : précision de style d'un PNJ, d'un lieu ou d'une scène, écrite
  par le créateur dans le Studio (migration codex **37**, automatique, `rpg-codex-migrate` : table `codex_style_precision`).
  rpg-gm-agents passe `subject_ref` (`codex:npc/…`, `codex:location/…`, `codex:scene/…`) dans les demandes de portrait,
  d'image de lieu et d'image de scène préparée ; rpg-media le transmet au codex en lisant la fiche et applique la
  précision (jamais pour un joueur). Aucun secret, aucun droit nouveau (lecture `codex:read` du lot 1). Ordre :
  rpg-media avant ou avec rpg-gm-agents (un rpg-media plus ancien refuse `subject_ref` et le portrait échoue) ; le codex
  avant ou avec rpg-media (un codex plus ancien ignore `subject_ref` : la fiche s'applique sans la précision, la génération continue). Sans précision, les empreintes des jobs media ne changent pas.
  Contrat : `docs/art-direction.md` du codex, `docs/image-providers.md` de rpg-media.
- **Cartes 3D** (YVE-526, lots 1 et 3) : les migrations codex **34** et **35**, automatiques (`rpg-codex-migrate`), ajoutent
  la voie 2D/3D des cartes et les tables `codex_map_file` (fichiers du paquet de chaque version), `codex_campaign_maps`
  (versions épinglées par campagne, remises à jour à chaque `POST /universes/{slug}/campaigns`) et `codex_map_snapshot`
  (contenu des versions jouées). Les fichiers et instantanés des versions encore jouées par une campagne sont gardés
  en base : prévoir leur poids dans la sauvegarde. Ordre : le codex avant le hub et la table. Contrat : `docs/maps-3d.md`
  du codex.
- **Tables personnelles du MJ** (YVE-536, TA-13) : la migration codex **36**, automatique (`rpg-codex-migrate`), ajoute la
  colonne `campaign_ref` à `codex_random_table`. Les tables existantes la gardent vide et restent des tables de l'univers :
  rien n'est supprimé ni caché, aucune action à faire. Aucun autre service ne change. Contrat : `docs/random-tables.md` du codex.
- **Portraits des PNJ par Cloudflare** (identité v1.2, YVE-495) : rpg-media dessine les portraits FLUX.2 klein 4B sur
  l'offre **gratuite** de Cloudflare Workers AI (`api.cloudflare.com` en sortie), tant que le quota du jour le permet
  (10 000 neurons, environ 90 portraits, remis à zéro à 00:00 UTC), puis sur le PC à GTX 1080 ; sans PC, les portraits
  attendent le lendemain (`daily_quota_exhausted`). Le compteur est une nouvelle table SQLite de rpg-media
  (`cloudflareneurons`), créée au démarrage, sans migration à lancer. Deux secrets nouveaux et facultatifs,
  `CLOUDFLARE_ACCOUNT_ID` et `CLOUDFLARE_API_TOKEN` ; sans eux, rien ne change. `MEDIA_CLOUDFLARE_DAILY_NEURONS` reste à
  son défaut. Contrat : `docs/image-providers.md` de rpg-media.
- **Portrait animé des PNJ** (identité des PNJ v1.2, lot 6, ID-14) : la nuit, le **PC à GTX 1080** anime le portrait
  confirmé d'un PNJ pendant chacune de ses répliques fétiches enregistrées (LivePortrait, job `animation` de rpg-media
  en dernière priorité, jamais pendant une partie, PC éteint : il attend) ; la table joue la vidéo (WebM) sur la TV, sinon
  le portrait fixe. Le codex soumet les jobs avec les portées déjà accordées (`media:generate media:prepare media:read`)
  et garde l'état dans les répliques (JSON, sans migration). Il faut **reconstruire** le serveur du PC depuis rpg-media
  (`docker/gpu-worker` : environnement LivePortrait, ~500 Mo de poids à la première animation) ; un serveur plus ancien
  fait échouer l'animation et la TV garde le portrait fixe. Aucun service, secret, migration ni variable obligatoire
  nouveaux ; `CODEX_ANIMATION_PROVIDER` (`default`, ou `fake-animation` sur une pile de test sans carte) et
  `MEDIA_LOCAL_GPU_ANIMATION_TIMEOUT` (1800 s) restent à leur défaut.
- **Saisie vocale** (lot 1) : rpg-media transcrit une phrase dictée avec Whisper sur le **PC à GTX 1080**
  (`POST /api/v1/transcriptions`, appelée par la table seulement ; contrat : `docs/transcription.md` de rpg-media). C'est
  synchrone et sans job : l'audio reste en mémoire et n'est jamais écrit. Sur le PC, le serveur passe la transcription
  avant les images et les voix en attente. Il faut **reconstruire** le serveur depuis rpg-media (`docker/gpu-worker`,
  faster-whisper et ~1,6 Go de poids au premier démarrage). Un serveur plus ancien répond `transcription_unavailable`,
  et le joueur garde la reconnaissance du navigateur ou le clavier. Aucun service, secret, migration ni variable
  obligatoire nouveaux. `MEDIA_TRANSCRIPTION_TIMEOUT` (4),
  `MEDIA_TRANSCRIPTION_PER_MINUTE` (20) et `MEDIA_TRANSCRIPTION_PROVIDER` (`local`, ou `fake` sur une pile de test sans
  carte) restent à leur défaut.
- **Saisie vocale, secours payant** (lot 3) : carte saturée ou PC absent, et seulement si le joueur a accepté à l'écran
  que son audio parte à l'extérieur, rpg-media envoie la phrase à **OpenRouter** avec **la clé du joueur** (celle du hub,
  cochée pour ses médias), après réservation sous ses plafonds par séance et par mois dans le hub. rpg-media appelle
  donc `openrouter.ai` en sortie, comme pour les modèles personnels, avec la clé maître et le secret du hub déjà montés.
  Aucun service, secret, migration ni variable obligatoire nouveaux ; `MEDIA_TRANSCRIPTION_EXTERNAL` (`openrouter`, `fake`
  sur une pile de test, `off` pour s'en passer) et le modèle (`openai/whisper-large-v3-turbo`) restent à leur défaut.
- **Saisie vocale, transcription de la séance** (lot 5) : avec l'accord de tous les joueurs de la campagne (connectés ou non), les écrans du chat
  vocal envoient leur micro par morceaux d'une minute à la table, qui les relaie à rpg-media
  (`/api/v1/session-recordings`, contrat : `docs/session-transcription.md` de rpg-media et de rpg-table). rpg-media
  **garde l'audio sur son volume de données** (`recordings/`, 0700) jusqu'à la transcription, faite **la nuit** (hors
  partie, comme la musique, avec `MEDIA_GAME_ACTIVITY_URL` et `RPG_SANTE_TOKEN` déjà montés) sur le PC à GTX 1080, puis
  l'efface ; seul le texte reste, pour le MJ. Il faut **reconstruire** le serveur du PC (`maj-serveur.yml`, nouvelle route
  `/transcribe-session`) ; un serveur plus ancien laisse les séances en attente, audio compris, au plus 7 jours. La
  sauvegarde du volume de rpg-media peut donc contenir de l'audio de séance non encore transcrit. Aucun service, secret,
  migration manuelle ni variable obligatoire nouveaux (tables SQLite créées au démarrage) ;
  `MEDIA_RECORDING_IDLE_HOURS` (6) et `MEDIA_RECORDING_KEEP_DAYS` (7) restent à leur défaut.
- **Temps réel** : WebSocket de la table `/api/v1/sessions/{id}/ws`.
- **Chat vocal** (CDC Chat vocal, lot 0) : le son passe directement d'un navigateur à l'autre (WebRTC, chiffré
  DTLS-SRTP) ; la table ne fait que relayer la signalisation par sa WebSocket et n'enregistre rien. Quand la connexion
  directe échoue, le son passe par `rpg-turn` (`turn:` sur `TURN_PORT`), avec des identifiants éphémères que la table
  signe avec `TURN_SECRET` (contrat : `docs/voice-chat.md` de rpg-table).
- **Santé** : `rpg-sante` appelle `http://rpg-<service>:<port>/healthz` et `/healthz/journaux` sur le réseau `sante`, avec
  l'en-tête `Host` public du service et le jeton `SANTE_PROBE_TOKEN` ; `GET /healthz` renvoie aussi la version déployée
  (commit, argument de construction `RPG_VERSION` posé par `scripts/platform.sh`) et l'état de la base
  ([contrat](../conventions-inter-services.md)). `scripts/backup.sh` y enregistre le résultat de chaque sauvegarde. Les
  alertes partent vers `https://api.pushover.net` par le réseau `alertes` (clé `PUSHOVER_*`, [4. Secrets](04-secrets.md)).
- **Claude comme MJ** : connecteur OAuth du hub (`/oauth/claude/...`) et passerelle `https://gm-agents.<PLATFORM_DOMAIN>/claude/mcp`
  ([`../claude-mj.md`](../claude-mj.md)).
- **Base** : hub, codex et table utilisent Postgres ; media, characters et gm-agents restent sur SQLite dans leur volume
  (leur base Postgres est provisionnée mais inutilisée) ; rules n'a pas de base persistante.

## Inventaire par service

Source : `origin/main` de chaque dépôt au 01/12/2026 et rapports de livraison (`docs/` de chaque dépôt). Port interne :
celui du conteneur, jamais publié (Traefik seul y accède).

| Service | Base et migrations | Point de santé | Données persistantes | Docs de déploiement du dépôt |
|---|---|---|---|---|
| hub | Postgres (`hub`) ; Alembic, dernière révision **0022** ; `rpg-hub db-upgrade` lancé par `rpg-hub-init` (et au démarrage) | `GET /healthz` (HEALTHCHECK Docker), port 8000 | `hub_data` → `/var/hub` : clés privées JWT, clé de chiffrement des secrets | `docker-smoke.md`, `identity.md`, `service-tokens.md` |
| rules | Aucune : SQLite en lecture seule reconstruite depuis `data/` au démarrage | `GET /healthz` ; HEALTHCHECK Docker sur `/api/v1/editions`, port 8000 | `rules_data` → `/var/lib/rpg-rules` (`RULES_STATE_DIR` : file de traduction `translations.sqlite`, sessions SSO `sso.sqlite`) ; jetons vérifiés contre `hub.<domaine>` (`RULES_ISSUER`) | `spec-v1.md`, `translations.md` |
| codex | Postgres (`codex`, extension `vector`) ; schéma maison, version **36** ; `rpg-codex migrate` lancé par `rpg-codex-migrate`, contrôle `rpg-codex db-status` | `GET /healthz` (HEALTHCHECK Docker ; ne teste pas Postgres), port 8000 | `codex_data` → `/var/lib/rpg-codex` : sessions SSO | `docker.md`, `storage.md`, `migration-7-universe-ids.md` |
| characters | SQLite (`characters.sqlite`, `rules-cache.sqlite`) ; tables créées au démarrage, pas de version | `GET /healthz` (HEALTHCHECK Docker), port **8002** | `characters_data` → `/var/lib/characters` | `docker.md`, `service-tokens.md` |
| media | SQLite (`media.sqlite`) ; tables et colonnes ajoutées au démarrage, pas de version | `GET /healthz` (HEALTHCHECK Docker), port 8000 | `media_data` → `/var/media` : assets | `docker.md`, `local-gpu.md`, `image-providers.md` |
| gm-agents | SQLite (`gm-agents.sqlite`) ; tables créées au démarrage, migration de données `migrate_universe_refs` au démarrage | `GET /healthz` (HEALTHCHECK Docker), port 8000 | `gm_agents_data` → `/var/gm-agents` | `docker.md`, `budget.md`, `claude-gm.md` |
| table | Postgres (`table`) ; migrations maison, version **15** (`table_schema_version`), appliquées au démarrage sous verrou | `GET /healthz` (HEALTHCHECK Docker), port 8000 | `table_data` → `/var/lib/table` | `docker.md`, `postgres-validation.md` |
| postgres | — | `pg_isready` (healthcheck compose) | `postgres_data` | [`../deployment.md`](../deployment.md) |

**Migrations sans retour arrière automatique** : aucune migration (hub, codex, table, migrations au démarrage de media et
gm-agents) ne se défait. Le retour arrière est la restauration de la sauvegarde faite juste avant
([8. Retour arrière](08-retour-arriere.md)).

À mettre à jour à chaque nouvelle migration : le numéro de version ci-dessus et l'ordre de [7. Migration](07-migration-production.md),
qu'applique `cmd_deploy` dans `scripts/platform.sh` (`deploy`).
