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

Diagnostics et journaux hors vault : `.local/chat-release-20261108/`. Validation et livraison en cours ; les résultats définitifs seront consignés après vérification.
