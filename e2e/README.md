# Partie complète sur la pile de test

Ce scénario reprend celui de Claude et cible exclusivement la pile isolée
`rpgplat-test`, domaines `*.jdr.test`, TLS loopback18443. Les mots de passe
jetables, la CA, les configurations et résultats restent dans le dossier
`rpg-platform-test` voisin (ou `RPG_E2E_ROOT`, dont le nom est vérifié).
Le worker d’indexation du codex de test est exécuté pour traiter les écritures normales.
Aucune commande ne déploie en production et aucun grant n'est réécrit pendant
la partie. `--all-campaigns` doit être provisionné selon le runbook.

Prérequis : pile test saine sur les HEAD locaux relus, comptes e2e déjà créés,
clients UI et machine enregistrés, secrets privés en place, modèle LLM gratuit configuré côté serveur, `GM_AGENTS_FREE_ONLY=true`,
`GM_AGENTS_MEDIA=off` et tarifs explicitement nuls. Le scénario contrôle ces
réglages dans le conteneur avant de créer la partie. Python : httpx, websockets ; UI :
Playwright et Chromium. Utiliser le modèle test existant n'adopte pas ce modèle
en production. La configuration de test actuelle borne la session à0,30EUR.

Depuis rpg-platform :

```bash
python3 e2e/run.py
npm ci --prefix e2e
node e2e/ui.mjs
```

Le scénario crée un univers, une campagne, un personnage validé, une session
hub et une table ; le MJ place les vrais pions PJ/PNJ (nom PNJ seulementEN pour
vérifier le repliFR). Dix tours sont joués par le MJIA avec WebSocket, dés et
combat démarré par le moteur. Sont aussi vérifiés : nouvelle campagne sans
réallocation manuelle, archive/restauration, absence de génération image/voix, coût nul, journal et export, logs de chaque service,
lectures du codex, appels fiche complète/métadonnées d'autorité et latences.

Un JWT machine n'embarque que les campagnes existantes à son émission. Une
création ou liaison idempotente peut donc attendre le renouvellement normal
(maximum310secondes), avec le même operation_id. Aucun redémarrage ni ajout
explicite de campagne ne masque ce délai.

Par défaut, la recette cible la livraison **texte seul, modèles gratuits**.
Elle exige dix tours au statut `completed`, le combat autoritaire, les recherches du codex,
les droits, la reprise de liaison et la présence, sans appel image/voix ni coût
calculé. Le client LLM impose également les prix fournisseur nuls et vérifie le
coût annoncé dans chaque réponse ; les paramètres du scénario ne remplacent
pas cette protection serveur.

Le mode historique `RPG_E2E_WITH_MEDIA=1` active explicitement les essais média,
réels et fixtures. Il est hors périmètre de cette livraison. Dans ce mode, une
image ou voix refusée par la politique gratuite reste un blocage visible ; les
fixtures prouvent uniquement la chaîne technique.

Les résultats sont écrits hors dépôt ; `progress.json` conserve les contrôles
réalisés même si une erreur interrompt le scénario. Une campagne créée après
l’émission du JWT garde son heartbeat pendant l’attente du renouvellement.

Codes de sortie : 0 tous contrôles PASS ; 1 échec technique ; 2 exigences produit
bloquées dans le mode média optionnel. Ne jamais convertir un résultat brut en
PASS sur la base d’une preuve complémentaire.

## Répétition sauvegarde/restauration isolée

Après la partie, copier les scripts `backup.sh`, `restore.sh` et `env-value.py`
actuels dans le dossier test, puis exécuter :

```bash
python3 e2e/backup_rehearsal.py
```

Ce scénario arrête seulement les applications `rpgplat-test`, garde Postgres
démarré, crée une identité age jetable hors dépôt, sauvegarde et restaure les
six bases et six volumes. Il compare les lignes triées par table, les états de
séquences et les octets/modes/UID/GID/mtime des volumes. Un hash de dump SQL
global ne convient pas : l’ordre physique des tables peut changer à restauration.
Les résultats ne contiennent que comptes et empreintes. Il redémarre les mêmes
conteneurs test et vérifie que les conteneurs production n’ont pas redémarré.
Après succès, clé et sauvegarde de fixture sont supprimées ; en cas d’échec,
leurs chemins privés restent indiqués dans le rapport pour récupération. Ce
n’est jamais une sauvegarde production.

## Durée de vie du jeton machine

```bash
python3 e2e/token_lifetime_probe.py
```

Cette sonde vise exclusivement le conteneur Table de test et son vrai Hub :
elle simule l’âge d’une entrée de cache, vérifie son renouvellement avant
un long tour et la réutilisation du jeton frais. Aucun tour ni appel LLM
n’est démarré. Les résultats ne contiennent aucun JWT ni secret.

## Comparaison de profils serveur

Le résultat contient les modèles, plafonds de jetons et le timeout Table lus
dans les conteneurs. L’attente du client vaut timeoutTable+30s pour laisser
la borne serveur et sa réconciliation produire un résultat terminal.

Le défaut reste60kjetons/tour et120s. L’essai gratuit120k/240s est un profil
**expérimental distinct**, avec session1500k et coût nul strict. Ses résultats
ne remplacent pas les essais précédents ; l’adopter demande une recette
réussie et des latences acceptables. Le nombre de tours d’outils reste borné.

Les erreurs du flux MJ et les refus mécaniques sont enregistrés séparément
dans les artefacts privés. Un statut `completed` peut contenir un refus
explicite ; il prouve la fin du traitement et ne mesure pas la justesse du
modèle ni la résolution effective de toutes les actions demandées.

Après livraison du chat sur la pile de test, `node e2e/chat.mjs` vérifie les deux
salons avec deux vrais navigateurs authentifiés Hub : échanges joueur/MJ, reprise
WebSocket, texte échappé, historique après rechargement et absence de POST de tour
IA pour une conversation ordinaire. Les secrets et captures restent dans le
répertoire isolé voisin. Le script utilise la partie indiquée dans son
`.local/world.json` ; il ne cible jamais la production.
