# Réserves restantes des projets RPG — 8 novembre 2026

L’inventaire de tous les tickets trouve quatre points ouverts : la recette réelle plateforme05 et GM14 (clé fournisseur refusée401, remplacement différé par Julien), l’archivage externe AIGM06 (décision distincte) et le choix du modèle GM20 (précédemment différé, clarification demandée avant réouverture). Les autres services n’ont pas de ticket de développement actif.

La revue des réserves historiques a néanmoins retrouvé trois écarts concrets, traités dans GM23 :

- Le nettoyage MCP pouvait recevoir une seconde annulation et s’arrêter avant libération du transport. Une seule tâche de nettoyage est maintenant conservée et attendue sous shield ; l’appelant reçoit toujours son CancelledError initial.
- GameSession gardait un budget par défaut de5EUR alors que Limits vaut1EUR ; le harnais CLI ne copiait pas ses limites configurées, contrairement à l’API. Les nouveaux objets utilisent Limits et les nouvelles sessions du harnais reprennent ses plafonds. Aucune session existante n’est réécrite.
- Le narrateur recevait toujours un contexte de scène vide. Les tours MJ IA action/roleplay utilisent désormais une projection bornée : seuls noms publics et round de combat validé. Les actions relisent après effets/démarrage du combat. Les snapshots malformés et les indisponibilités donnent un contexte vide ; aucune donnée brute, nom caché ou identifiant privé n’est transmis. Les tours système/humain n’ajoutent pas de lecture. Le bloc de scène est explicitement présenté comme donnée, jamais instruction.

Les documents Rules décrivent maintenant la progression publiée1.2.0 puis1.3.1 et le réseau de plateforme dédié. Les rapports GM datés sont préservés comme historiques, précédés de l’état courant. La borne d’attente d’effet du test inter-services est configurable via GM_AGENTS_TEST_EFFECT_WAIT_S (1..240s, défaut60), avec diagnostic explicite ; aucune augmentation implicite du timeout métier.

## Validation

- 559 tests GM PASS,23 SKIP explicitement exclus de la suite hors services réels.
- Chaîne séparée vrais Hub/Rules/Characters/Codex/Media/Table :1PASS en152,17s, LLM scripté uniquement ; réconciliation, consultations privées, annulation et effets déjà appliqués conservés.
- Revue indépendante runtime :5échecs reproduits avant,5PASS après (double annulation et budgets API/CLI).
- Revue indépendante contexte :14nouveaux cas et21combats PASS, incluant fraîcheur, visibilité, snapshots malformés et révocation.
- Revue documentation et configuration :3tests indépendants PASS ; cases de clôture historiques GM10/11 et Rules03/08/11 confirmées par leurs preuves existantes. Rules09 reste une annulation explicitement conservée.
- Image GM52daa01 construite depuis HEAD et banc fake-gold sans réseau exécuté dans le conteneur. Canary test sain ; aucun appel réel au fournisseur IA dans ce lot.

Sources : GM52daa01 ; Rules3009c78, documentation uniquement, aucune nouvelle image Rules. Preuves brutes hors Git/vault : `.local/maintenance-20261108/`.

Livraison effectuée : seul GM a été recréé. Les six autres applications et PostgreSQL gardent leurs images et dates de démarrage. Six hashes applicatifs exacts, huit conteneurs sains et sept HTTPS200 ; JWKS, comptes, grants et configuration gratuite/texte seul identiques avant/après. Smoke73PASS/0FAIL. Le banc de l’image isolée sans réseau a validé19situations fake-gold et180/180vérifications, ce qui ne constitue pas une évaluation de modèle réel.

Audit indépendant final : **PASS_MAINTENANCE_DELIVERY_LIVE_AI_DEFERRED,17/17contrôles PASS**, preuve `.local/maintenance-20261108/review-final.json`. Le suivi GM23 est clôturé ; le remplacement de clé et la validation live ne sont pas déclarés terminés. Le choix du modèle reste différé tant que Julien n’a pas répondu à la clarification de périmètre.
