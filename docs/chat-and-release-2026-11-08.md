# Finalisation technique et chat de partie — 8 novembre 2026

## Périmètre

Julien demande la finalisation des actions restantes et un chat de partie façon Discord entre joueurs et MJ humain ou IA. La version initiale ajoute deux salons textuels publics, Aventure et Hors-jeu, à Table. Les conversations privées et l’intégration au service Discord ne sont pas incluses. Le choix du modèle par l’utilisateur reste explicitement différé (gm20) ; les modèles serveur gratuits et le mode texte seul sont conservés. L’archivage externe d’AIGM reste soumis à sa décision distincte.

## Chat

Les messages sont persistants et diffusés aux membres actuellement autorisés, avec auteurs, rôles MJ, heure, présence et brouillons par salon. L’historique paginé filtre le salon avant pagination ; le curseur est une séquence stable. Les messages historiques sans métadonnée sont classés Aventure. Les retries gardent exactement UUID, texte et canal ; un changement de contenu ou de canal avec le même UUID reçoit409. Les refus définitifs permettent de corriger le brouillon. Les messages Hors-jeu restent dans Table et ne sont pas exportés dans le journal narratif Hub.

Un message de chat ordinaire ne déclenche jamais les agents. Le bouton « Agir avec le MJ IA » conserve la file et les reçus existants ; sa soumission et la réponse apparaissent dans Aventure. Le MJ humain utilise le chat et son pupitre de narration. Les buffers WebSocket sont purgés au changement d’identité/session ; les messages d’un ancien socket sont ignorés. Les droits et révocations sont revérifiés par le serveur, les textes rendus comme texte React.

La migration Table6→7 ajoute uniquement `chatdetails` ; les tables historiques et l’outbox existante restent intactes. Une ancienne image limitée au schéma6 refuse le schéma7 ; la reprise d’une livraison interrompue se fait avec une image compatible7, sans effacer de données ni abaisser artificiellement la version.

## Routage des piles

Les noms de routeurs, services et middlewares Traefik portent maintenant le préfixe `${COMPOSE_PROJECT_NAME}`. Les labels utilisent la forme liste pour que Compose interpole aussi leurs clés. Exemples : `rpgplat-rpg-hub` en production et `rpgplat-test-rpg-hub` pour les tests. Les valeurs de paramètres (ports, TLS, délais, limites) gardent leur sens ; seules les références service/middlewares portent le même préfixe.

Migration : conserver les applications test arrêtées pendant leur mise à jour de labels ; recréer les services ciblés avec `--no-deps` et les volumes existants. Leurs noms deviennent distincts des anciens noms de production, donc ils peuvent démarrer avant la migration des labels de production. Mettre ensuite à jour tous les services de production, avec vérification préalable de l’absence de tours/jobs actifs, sans redémarrer le Traefik NAS partagé. Toute surcharge opérateur référençant un ancien nom doit adopter le préfixe. Aucun changement DNS, secret, réseau public, compte ou scope n’est requis.

## Contrôle des migrations

Le smoke conserve FAIL pour un conteneur de migration existant en erreur. S’il a été supprimé, il inspecte le schéma effectif dans le conteneur applicatif en transaction de lecture seule : version attendue depuis l’image, tables, colonnes/types/nullabilité, clés primaires, unicité et clés étrangères. Un index unique partiel ne remplace pas une contrainte globale. Le contrôle n’instancie aucune application et n’exécute aucune migration.

## Preuves

Diagnostics et journaux hors vault : `.local/chat-release-20261108/`. Le chat est livré en production et sur la pile de test. Table image `c0c00fb`, HEAD `f945c32` (seul delta après build : attente de test de déconnexion). Plateforme `d3ce6c5` puis correction du vérificateur des index uniques partiels, sans nouvelle image applicative.

- 48 tests plateforme PASS : 18 existants et 30 contrôles indépendants (noms Compose, schéma effectif, branches du smoke). Les index uniques partiels attendus sont vérifiés séparément des contraintes globales, avec leur prédicat ; les parenthèses et casts texte réfléchis par PostgreSQL sont gérés sans modifier les littéraux ni les groupements booléens complexes.
- 59 tests ciblés Table PASS (Rooms, état, agents, navigateur serveur).
- 10 sondes de sécurité indépendantes PASS après la correction finale de l’ordre d’insertion : PostgreSQL exige le flush du message parent avant ses métadonnées FK, dans la même transaction atomique.
- 7 tests PostgreSQL16.15 PASS : migrations, conservation, concurrence et canaux ; conteneur et volumes de preuve supprimés.
- 9 tests navigateur indépendants PASS sur le bundle final, mobile390px et desktop1440px : salons, brouillons, auteurs, présence, pagination, retries, XSS, refus définitifs, changement d’identité, ancien WebSocket ignoré, attente de création de table, erreur IA sans faux succès.
- 2 parcours de jeu avec vrais services et navigateurs PASS : trois utilisateurs avec MJ humain, puis deux destinataires d’un tour IA scripté, dés/effet/journal/rejeu sans nouveau tour. La source LLM de cette preuve est simulée explicitement ; les autorisations et effets passent par les vrais services.
- 6 contrôles UI HTTPS isolés PASS : Hub, campagne, journal et SSO automatique Characters/Codex.
- 9 contrôles du chat HTTPS isolé PASS avec deux navigateurs, vrai Hub/PKCE/présence et WebSocket : messages dans les deux sens, séparation Hors-jeu, texte échappé, historique/rechargement sans doublon, aucun POST de tour IA pour le chat ordinaire.

Les premiers journaux restent conservés : anciens tests avec attente de déconnexion devenue obsolète, défaut de chargement prématuré de la file avant création de la table, timings sous charge, premier contrôle de schéma refusant un index partiel légitime. Une suite globale interrompue après66cas réussis reste une exécution partielle ; elle n’est pas comptée comme suite complète PASS.

## Contrôles de livraison

Les sept conteneurs applicatifs ont été recréés pour leurs labels de routage ; **seule l’image Table a changé**. PostgreSQL n’a pas été recréé. Les images des six autres services ont été fixées aux digests qui servaient déjà la production. Les tags utilisés par un prochain Compose correspondent au manifeste livré. Aucun push, sauvegarde de données, changement de secret ou rotation de clé.

Contrôle d’inactivité initial et avant chacune des trois phases : zéro action Table queued/running, zéro job Media queued/running, zéro Turn GM running et zéro GenerationJob Architecte running/publishing. Ces lectures sont en transaction READ ONLY/PRAGMA query_only. Il ne s’agit pas d’une barrière atomique d’admission : la bêta accepte une reconnexion WebSocket et la reprise durable existante.

Après livraison : huit conteneurs sains, sept HTTPS200, six hashes applicatifs Table et assets publics JS/CSS exacts ; aucun nom Traefik commun aux deux projets. Redirections publiques des trois applications vers le Hub validées ; API chat anonyme401 et handshake WSS anonyme403. Les essais authentifiés utilisent exclusivement les comptes de test, aucune connexion au compte de production n’a été forgée.

Clé JWKS, allocations/grants machine, nombres de comptes/campagnes/adhésions et mode gratuit/texte seul identiques avant/après. Hub0003 et Codex7 inchangés, Table6→7. Smoke final : **73 PASS, 0 FAIL**, y compris les schémas effectifs lorsque les deux anciens conteneurs de migration sont absents.

## Limite acceptée : clé du fournisseur IA

La recette gratuite réelle `20261108-133829` conserve **62 PASS, 15 FAIL**, dix tours refusés HTTP401 par le fournisseur, zéroEUR calculé et zéro échec heartbeat. Les cinq autres échecs dépendent de l’absence de tour exécuté : combat, dés, journal/export et lecture du lore. Le contrôle GET de la clé de production confirme401. Aucun repli payant ni modèle de remplacement n’a été activé.

Julien a explicitement choisi « Livre le chat, je remplacerai la clé plus tard ». La conversation humaine et le code d’appel explicite au MJ IA sont livrés ; la recette réelle du MJ IA reste ouverte jusqu’au remplacement de la clé et au rechargement du service. Cette limite n’est ni un PASS du banc live ni un blocage du chat humain.

**Revue indépendante finale : PASS_CHAT_DELIVERY_LIVE_AI_NOT_VALIDATED, 20/20 contrôles PASS.** Le reviewer a revérifié les images, les labels des14applications, les14points HTTPS avec validation TLS, les fichiers publics, les schémas, la clé JWKS, les grants et les modes gratuits/texte seul. Rapport `.local/chat-release-20261108/review-final.json`. Les tâches plateforme08/10 et Table18 sont clôturées ;05/GM14 restent ouvertes pour la recette IA réelle,06 pour la décision d’archivage externe,gm20 reste différée.
