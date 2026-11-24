# Présence pendant les actions IA — correctif bêta

Julien a signalé une sortie de table après « Agir avec le MJ IA », suivie de la
consigne « Autorisez votre présence ». Après plusieurs tentatives, Mara est apparue
sur le plateau. La démo concernée est Le Phare des Brumes, session
`f92e76ee-8ce6-4e12-b008-729566d51493`.

## Diagnostic et correction

Le heartbeat supprimait le grant de présence pour toute erreur Hub, y compris
une panne temporaire. Le navigateur effaçait également son contexte de présence
pour toute erreur du heartbeat ou du chargement suivant. Enfin, un timeout de
lecture WebSocket était classé1008, comme un refus d’autorité ; la reprise1008
ne relançait pas la connexion même après confirmation d’un contexte encore valide.

Le grant encore valide est maintenant conservé sur erreur temporaire, sans
modifier expiration ni dernier heartbeat réussi et sans retourner un faux succès.
Le refus définitif le retire ; une réponse ancienne ne supprime pas un grant qui
vient d’être remplacé. L’acteur est revalidé après attente du verrou et du réseau,
y compris dans le chemin heartbeat déjà récent. Les contrôles Hub sur commandes
et données restent obligatoires. Les timeouts WS sont1013 ; après1008, le contexte
est revérifié avant une éventuelle reconnexion. Un refus réel demeure bloquant.

La file d’actions de l’utilisateur est restaurée après rechargement et les erreurs
transitoires du polling ne font plus perdre l’identifiant suivi. Le bouton Agir
est bloqué pendant une action non terminale. Une réponse de POST perdue conserve
UUID et contenu pour sa reprise ; la récupération du reçu retire cette soumission
locale. L’interface propose « Vérifier le tour en cours » pour les états incertains,
sans nouveau POST de tour. Les conseils du MJ humain attendent également la
récupération de la file avant une nouvelle soumission.

## État de la partie

Deux requêtes identiques étaient stockées : une action uncertain, sans identifiant
ni événement amont, et une action queued. L’empreinte sujet/texte/personnage/langue
était identique. Lecture seule de la base GM : aucun Turn, aucun BridgeTurn,
aucune consommation. Mara faisait déjà partie des pions de la démo initiale ;
sa présence sur la carte ne provenait donc pas d’un tour IA généré.

Le doublon queued a été annulé par l’API normale. Puis, pendant l’arrêt du seul
ancien conteneur Table, une preuve GM immédiate a reconfirmé0Turn/0BridgeTurn et
0jeton/0EUR. Une maintenance unique a vérifié IDs, propriétaire, campagne, liaison,
statuts, aucune action queued/running, absence d’événement amont et ancienneté
supérieure à900s, au-delà du plafond de tour240s. Elle a employé le Store existant
sans constructeur/migration pour publier un événement action.failed avec
`submission_not_received`. Le contenu original est conservé avec son empreinte.
Le serveur était arrêté pour empêcher une résolution concurrente ; aucune règle
applicative n’assimile automatiquement une simple réponse404 à un échec sûr.

La première tentative reste en historique comme failed, le doublon comme cancelled.
Aucun nouveau tour ni effet n’a été lancé. Julien peut envoyer une nouvelle action
avec les droits actuels. Le héros, ses12PV, l’équipement, la campagne et les pions
sont conservés. La présence navigateur reste soumise à son expiration normale.

## Validation et livraison

- Révision Table`7d92df0`, image construite depuis le HEAD commité.
-56tests ciblés backend PASS en96,96s, incluant vraie intégration des agents,
  tests de navigateur serveur et révocations.
-12sondes sécurité indépendantes PASS en8,38s : panne sans prolongation de grant,
  expiration/remplacement/logout, revalidation après verrou, refus Hub réel,
  absence de données livrées sur503, codes WS1013/1008.
-9tests navigateur PASS en7,75s : bundle React réel, HTTP/WS explicitement simulés.
  Pannes503 puis reprise, reconnexions1008/1013, action suivie pendant incident,
  file restaurée, réconciliation sans tour supplémentaire et retry du POST avec
  UUID/contenu identiques. Six nouvelles régressions et trois anciennes ; bundle final vérifié octet par octet
  contre le HEAD commité.
- Build TypeScript/JS et compilation Python validés ; `diff --check` PASS.

Seul Table est mis à jour sur`rpgplat` avec`.env.production` et`--no-deps`, après
annulation du doublon et contrôle d’inactivité. Maintenance one-off sans serveur,
sans migration et avec Traefik désactivé sur ce conteneur ; redémarrage Table prévu
même en cas d’échec de garde. Ancienne image conservée sous
`rpgplat-table:before-presence-20261024`. Aucun changement de grant global, clé,
modèle ou génération de médias ; aucun push.

Preuves locales :`.local/presence-fix-20261024/` : métadonnées HTTP initiales,
statuts/empreintes des actions, preuve GM en lecture seule, annulation du doublon,
maintenance auditée, tests, build, snapshots/grants/schémas/runtime/smoke et audit
indépendant final. Ces fichiers ne contiennent pas les messages privés des actions,
les tokens ou la configuration secrète ; les scripts opérateur restent hors Git.

Suivi : Table17done. Audit indépendant final22/22, verdict
PASS_WITH_DOCUMENTED_SMOKE_EXCEPTIONS. Huit conteneurs sains, septHTTPS200, huit
empreintes runtime etJS/CSS publics conformes auHEAD ; Hub/clé/grants/comptes
inchangés, schémasTable6/Codex7/Hub0003 conservés. État des deux actions, intentions
hachées et événement d’échec relus indépendamment en SQL readonly. Aucun tour amont
pour ces deux opérations ; aucun jeton, écriture ou appel LLM par la revue.
Smoke brut :71PASS/2FAIL historiques (hub-init et codex-migrate absents), maintenu
FAIL sans requalification ; suivi plateforme10. Profil gratuit/texte conservé.
