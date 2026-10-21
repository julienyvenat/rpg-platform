# Validation de la livraison texte gratuite — 21 octobre 2026

> Mise à jour : Julien a demandé une **bêta sans sauvegarde préalable**, en acceptant les limites connues. [Compte rendu de livraison](beta-2026-10-21.md). Les FAIL de recette ci-dessous restent inchangés ; ils ne sont plus un préalable imposé à cette bêta.

## Périmètre et verdict de recette

Décision utilisateur : MJ automatique texte seul, modèles gratuits configurés
côté serveur, aucune image/voix, aucun recours payant. Le choix du modèle par le
MJ est différé dans la tâche gm20. Le banc qualitatif reste complémentaire.

**Recette complète pas encore validée** : le socle technique et l’aller-retour de
sauvegarde sont vérifiés, mais les premières recettes avec modèles gratuits
échouent. Ce verdict ne décrit pas la disponibilité de la bêta autorisée ensuite. L’ancienne partie payante
10/10 ne prouve pas ce nouveau périmètre.

## Code candidat et protection gratuite

GM `711e9d6` inclut `4e3a179`, `1ca36f2` et `cec869c` : configuration gratuite stricte,
modèles `:free`/`openrouter/free`, URL canonique OpenRouter, médias désactivés,
prix explicitement nuls ; restrictions fournisseur `max_price` nulles et
vérification du coût annoncé pour chaque réponse. Aucun repli payant.
Les requêtes sont sérialisées dans le processus et espacées après chaque
fin de tentative. Un rejet HTTP transitoire peut être retenté une seule fois,
après attente bornée, nouvelle autorisation et nouvelle réservation de budget.
Aucun timeout ni appel d’outil n’est rejoué. Voir la [politique complète](../rpg-gm-agents/docs/free-text-delivery.md).

Autres services inchangés : hub `ddc8afa`, characters `0f8433e`, table
`441eef3` (inclut le correctif JWT `994e4e6`), codex `db2bb52`, media `7994add`, rules `2bce99b`, kit `a8c4d4a`.
Plateforme `8ab474f` (restauration), `fb1f3c2` (recette gratuite), `9373f9e` (configuration effective de préparation/smoke), `86ddc90` (profils bornés et sonde JWT réelle). Le correctif JWT table postérieur aux premières recettes est décrit ci-dessous.

## Recettes réelles, résultats bruts conservés

| Configuration gratuite | Résultat | Tours terminés | Coût calculé |
| --- | --- | --- | --- |
| Nemotron 3.5 Super VL, avant retry/pacing final | 68 PASS, 8 FAIL | 4/10 | 0 EUR |
| Dots 3 Note Preview, retry borné | 70 PASS, 7 FAIL | 7/10 | 0 EUR |
| Nemotron 3.5 Super VL, GM `71e5815`, avant correctif JWT Table | 70 PASS, 7 FAIL | 4/10 | 0 EUR |
| Nemotron, JWT corrigé, 60k/120s | 69 PASS, 8 FAIL | 3/10 | 0 EUR |
| Nemotron, profil expérimental 120k/240s, GM `4e3a179` | 75 PASS, 2 FAIL | 9/10 (dont deux refus) | 0 EUR calculé |

Les essais vérifient l’absence de génération média et un coût calculé nul. Dots
échoue sur les tours 8–10 avec HTTP400 et n’exécute pas de combat autoritaire.
La revue a reproduit deux fois le refus fournisseur AtlasCloud avec l’historique
de session ; sans historique, la sonde réussit à coût nul. La cause exacte du
refus n’est pas établie. Supprimer l’historique ou retenter ces HTTP400 pour
obtenir un PASS ne constituerait pas une correction démontrée.

Artefacts test hors Git :

- `e2e/results/20261021-165709/results.json` (Nemotron).
- `e2e/results/20261021-171853/results.json` (Dots).
- `e2e/results/20261021-172752/results.json` (Nemotron final, SHA256 `16939b2c7ff2bb29f5fff817fbd2519d507e8f06e39bbf9e51e39cd0c0d2c5bd`).
  Son `runtime-manifest.json` identifie les images exécutées ; Table était `4222903`.
- `e2e/results/20261021-215512/results.json` (JWT corrigé, 60k/120s, SHA256 `b02c7757e2e51206ef957b600b1cdebc003c166abc9056a67bb7f75785aad0e9`).
  Supplément de lecture seule `turn-errors.json` : quatre budgets, trois annulations120s, aucune nouvelle expiration.
- `e2e/results/20261021-221305/results.json` (profil expérimental, configuration effective enregistrée ; SHA256 `cda202e69d0065b87b811834ce52923cd2dbdebace6414f5a72c9f6cddda967f` ; supplément `review-audit.json` distinct).
- `e2e/results/ui-1792596474172/results.json` (SSO navigateur final).

Ces chemins sont relatifs à `/home/julieny/rpg-platform-test`. Les données et
secrets de test ne sont pas publiés. L’essai pré-JWT `172752` a quatre tours terminés, médiane61,86s,265045jetons,
coût0EUR, aucun heartbeat perdu et au plus une lecture de fiche complète par
tour. Combat autoritaire, dés, journal et seconde campagne passent. Les six
tours non terminés expliquent aussi l’échec du contrôle lore à chaque tour.

Causes distinguées par la revue indépendante : tour2 fournisseur indisponible ;
tour5 annulé à120s sans effet appliqué ; tours6et10 JWT de service expiré ;
tours8et9 réservations refusées au plafond60000jetons/tour. Aucun relèvement des
plafonds ou du délai n’a été utilisé pour obtenir un PASS. Une sonde XING valide
le routeur à coût nul, mais l’essai d’outils répond429 : aucune configuration
gratuite complète n’est adoptée sur cette base.

### Correctif JWT après cette recette

Table `994e4e6` exige que le JWT machine couvre tout le tour avant le POST SSE.
Un jeton cache trop proche de l’expiration est renouvelé ; un nouveau jeton trop
court est refusé avant le POST. Expiration, révocation, audience/scopes et borne
120s restent appliqués. Aucun tour n’est rejoué. Revue indépendante :49testsTable,
26testsGM et10sondesTTL/révocation PASS ; [rapport](../rpg-table/docs/review-14.md).
Le correctif est construit sur la pile test, sans déploiement production. La sonde
réelle `e2e/results/token-lifetime-20261021-215339/report.json` confirme deux
émissions par le vrai Hub, renouvellement du cache vieilli, réutilisation du
jeton frais, audience et durée restante correctes. L’âge du cache est simulé
dans un processus isolé ; ni l’expiration du JWT ni les contrôles GM ne sont
modifiés. Aucun POST de tour ni appel LLM dans cette sonde. Smoke après
recréation de Table : tous les contrôles PASS.
Cette preuve distincte ne transforme pas la partie pré-correctif en réussite.

### Dimensionnement expérimental distinct

Les limites60kjetons/120s ont été dimensionnées avec l’ancien modèle payant.
Les appels distincts et les corrections d’arguments des essais gratuits ont
atteint ces bornes ; cela ne suffit pas à conclure à une boucle identique.
Un essai distinct utilise120kjetons/tour,240s et1500k/session, prix et coût
strictement nuls. Les défauts60k/120s ne changent pas ; les anciens FAIL sont
conservés. Le profil reste expérimental : la recette complète mesurée reste en échec.

Table `441eef3` valide un entier30..240s, partagé entre client et worker.
Le JWT machine doit couvrir la durée configurée avec les mêmes marges de
fraîcheur. La borne de l’utilisateur, les huit tours d’outils, les budgets et
les vérifications de droits restent appliqués. La sonde réelle à240s
`token-lifetime-20261021-221251/report.json` passe6/6, sans appel LLM.
Les57tests ciblés et sondes des bornes sont revus indépendamment PASS.

GM `4e3a179` réutilise une réponse finale déjà conforme plutôt que de demander
un second JSON. Les mêmes validations de preuves et d’effets restent requises ;
un contenu invalide conserve le chemin structuré. Aucun gain live n’est
attribué à cette optimisation sans mesure séparée.

### Résultat du profil gratuit120k/240s

Partie `221305` :75PASS/2FAIL,9tours terminés sur10, médiane69,8s,
maximum159,88s,583953jetons comptabilisés et0EUR calculé. Aucun heartbeat perdu,
aucun média, combat autoritaire/dés/effet/journal, seconde campagne et
archivage/restauration passent. Aucun échec JWT, budget ou annulation de délai.
Les tours1et10 terminés contiennent un refus `tool_arguments_invalid` : il reste
sept tours terminés sans refus ; ce statut ne prouve pas à lui seul une action mécanique réussie. Le tour4 échoue sur `invalid_model_output` ; son absence
de lecture lore explique le second FAIL. Les métriques brutes restent inchangées.

Ce résultat utilisait GM4e3a179, avant le correctif de comptage711e9d6 :
une réponse HTTP200 illisible pouvait ne pas compter sa consommation. Les583953
jetons sont donc ceux enregistrés par ce runtime, sans garantie d’exhaustivité.
Aucune facture fournisseur n’est déduite de ce compteur. La garde gratuite imposait
les prix fournisseur nuls ; le nouveau code vérifie le coût avant les arguments.

### Comptage des réponses inutilisables corrigé

GM `711e9d6` impute l’usage valide avant de rejeter une réponse HTTP200 invalide,
ou toute sa réservation si l’usage manque ou est invalide. Aucun compteur négatif,
booléen, non entier ou démesuré n’entre dans les calculs. Les rejets HTTP explicites
et les validations d’effets restent inchangés ; aucune relance automatique nouvelle.
Suite530PASS/9SKIP, revue indépendante118tests ciblésPASS ;
[rapport de revue](../rpg-gm-agents/docs/review-21.md).
La recette221305 n’est pas requalifiée après cette correction.
Le correctif711e9d6 est construit et exécuté sur `rpgplat-test` seul :
quatre empreintes de modules concordent avec le commit, état healthy et
smokeHTTPS tous contrôlesPASS après recréation de GM uniquement.
Preuves `e2e/results/accounting-20261021-223352/runtime.json` et `smoke.log`,
sans nouvel appelLLM. Les autres services n’ont pas été recréés lors de ce contrôle.

## Résilience et vérifications techniques

Exécutions distinctes, sans addition artificielle :

- GM, arbitre/garde gratuite/client LLM : **104 PASS**, également exécutés par le reviewer.
- Suite GM finale hors services réels : **530 PASS, 9 SKIP** déclarés (81,41s, `711e9d6`).
- Pannes/reprises GM : **71 PASS** ; Table : **75 PASS**, revue indépendante.
- Intégration réelle du pont machine, réconciliation, consultation privée et
  annulation : **1 PASS** en 172 s ; seul le LLM est scripté, sans achat.
- Scripts plateforme : **18 PASS**, dont 16 contrôles env/archives ; UID/GID
  personnalisés, ordre COMPOSE_ENV_FILES, refus root/liens/traversée/bits spéciaux.
- Smoke HTTPS après restauration : **tous les contrôles PASS**, y compris TLS,
  en-têtes, JWT réellement signé accepté et isolation des services.
- SSO navigateur authentifié réexécuté : **6/6 PASS**, preuve indépendante
  401 anonyme → consentement/callback → `/auth/me` 200 au nom du MJ.

## Sauvegarde/restauration isolée validée

Les premiers essais ont révélé deux problèmes : UID/GID fixes dans le script,
et comparaison trompeuse d’un dump SQL global. Les scripts lisent désormais
l’environnement effectif et les propriétaires configurés. La comparaison logique
trie les lignes par table et conserve l’état des séquences. La revue a démontré
que la restauration déplace `user` dans l’ordre des tables du dump.

Dernière répétition : `e2e/results/backup-20261021-172430/report.json`, **PASS** :

- six bases identiques (lignes, nombres de lignes, séquences) ;
- six volumes identiques (octets, chemins, types, modes, UID/GID et mtime) ;
- seuls fichiers de données chiffrés dans la sauvegarde ;
- sept applications test redémarrées saines, production non redémarrée.

Identité privée age jetable et archives de fixture supprimées après vérification.
Les anciens rapports restent inchangés, avec un supplément de nettoyage. Le
scénario reproductible est [backup_rehearsal.py](../e2e/backup_rehearsal.py).
Cette preuve utilise les configurations et secrets déjà présents. Elle ne valide pas une reconstruction complète d’un NAS perdu et ne remplace pas une sauvegarde de production.

## Conditions du plan initial (avant décision bêta)

1. Valider une partie technique complète avec une configuration gratuite réelle.
2. Fournir la clé **publique** age pour sauvegarder la production avant ses
   migrations ; l’identité privée reste hors NAS. Cette condition a été levée par Julien pour la bêta ; aucune clé n’est demandée pour cette livraison.
3. Exécuter le [plan de livraison](deployment-plan-2026-10-21.md) avec manifeste
   Git/images, sauvegarde production et contrôles après migration. Aucun push
   n’est inclus sans destination et instruction explicites.

Plateforme05 et gm14 restent `doing` ; gm20 est `todo`, hors périmètre.
L’archivage AIGM reste une décision distincte, sans action effectuée.
