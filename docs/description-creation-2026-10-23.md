# Créer un personnage depuis une description

Demande Julien : intégrer dans Characters la création d’un personnage en le décrivant.
Le nouveau parcours prépare une proposition de niveau1 compatible avec le catalogue SRD
adopté. Le joueur relit et modifie la fiche guidée, puis confirme sa création.

Characters transmet seulement la description et le catalogue public de noms/références
à GM Agents. GM réutilise son LLM partagé et le modèle gratuit du rôle architect,
sans outils ni mutation, budget20kjetons/0EUR, admission2générations, délai105s.
Les droits du service et du propriétaire sont vérifiés à chaque frontière d’attente,
sur cache et après génération. Propositions privées en mémoire,15min/128entrées ;
une demande par30s et par propriétaire, admission des compteurs bornée256.

Le résultat contient nom, biographie, classe/espèce/historique, ordre de caractéristiques,
explication et limites. Characters assigne le tableau standard, choisit des options
légales par défaut puis valide le catalogue existant avant de proposer la fiche.
La description privée est enregistrée dans la transaction de création et son receipt.
Le hash des anciens appels sans description reste inchangé. Rien n’est publié
aux autres joueurs automatiquement.

Suivi : Characters17 et GM22. Revue et déploiement en cours.

## Livraison et recette

Livré sur la bêta `rpgplat` : Characters `213de44` (implémentation `3099f4c`),
GM Agents `c0c08be`. Compose sélectionne `.env.production` et l’origine GM dédiée.
Seuls ces deux services ont été recréés avec `--no-deps`, après contrôle qu’aucun
tour ni génération GM n’était en cours. Aucun changement de schéma ni rotation.
Grant Characters étendu uniquement de `rpg-gm-agents: gm-agents:run`, secret et
allocations préservés. Aucun compte ni personnage de test ajouté, aucun push.

- Characters :103tests ciblés PASS ; un lot de régressions existantes90PASS
  (recouvrement entre lots). Les432combinaisons classe/espèce/historique adoptées
  ont été validées. Les jetons destinés à la génération sont renouvelés avec
  au moins110s de marge utile ; les lectures ordinaires gardent leur ancien TTL.
- GM :72tests ciblés PASS,16tests propositions/conventions PASS,15tests de
  sécurité indépendants avec véritable issuer Hub/JWT/JWKS PASS. Le dernier
  contrôle couvre le refus413 avec corrélation et Cache-Control.
- Characters sécurité :6probes indépendantes sur logout/expiration pendant
  génération et dernières attentes PASS. Les sessions sont relues après toutes
  les attentes avant de rendre la proposition.
- Chromium390px :2parcours indépendants PASS. Saisie conservée après erreur,
  HTML échappé, aucun réseau externe ni débordement, zéro personnage avant
  confirmation, biographie privée préservée lors de l’actualisation. Le bouton
  du résumé et celui du formulaire ont été éprouvés séparément.
- Essai fournisseur réel : vraie chaîne Characters→Hub→GM→modèle gratuit,
  proposition rôdeuse/elfe/soldat, règles validées, biographie présente ; aucun
  personnage créé. Ce contrôle utilise une consigne générique, pas la biographie
  d’un joueur. Garde gratuite/prix0/médiasoff conservés.

Vérification production :7services HTTPS200,15fichiers exécutés identiques aux
sources, JavaScript public identique, visiteur anonyme redirigé vers connexion
Characters et refusé401 sur l’endpoint GM. Comptages Hub, clés et allocations
conservés ; applicationsTEST toujours arrêtées. Images antérieures conservées
sous `before-description-20261023`, pas de sauvegarde selon décision bêta existante.

Audit de livraison indépendant : **PASS_WITH_DOCUMENTED_SMOKE_EXCEPTIONS**,
16contrôles validés. Preuves `.local/releases/description-20261023/` : manifestes,
`runtime.json`, `tests.json`, `live-proposal.json`, `review.json`, `schemas.json`.

Réserve opérationnelle explicite : le smoke général a2FAIL car les conteneurs
historiques `rpg-hub-init` et `rpg-codex-migrate` sont absents. Tous les contrôles
des services actifs passent. Les schémas réels ont été vérifiés en lecture seule :
Hub0003, Codex7. Aucun job de migration n’a été relancé pour recréer ces conteneurs.
La cause de leur disparition n’est pas établie ; suivi plateforme10 pour adapter
le contrôle aux versions de schéma effectives.

Limite de recette : les mutations authentifiées du navigateur sont vérifiées
sur la pile loopback isolée ; aucun accès au compte personnel du joueur n’a été
fait dans un navigateur production. Le test live a validé une proposition via
les identités machine réelles, sans enregistrement de fiche.
