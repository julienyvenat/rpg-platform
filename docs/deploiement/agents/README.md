# Agents de déploiement

Trois agents de l'équipe Paperclip de Julien amènent chaque mise à jour **jusqu'au rapport de mise en production**, en
suivant [la documentation de déploiement](../README.md), sans jamais pouvoir atteindre la production (CDC « Agents de
déploiement » v1.0, validé le 01/12/2026, AGD-1 à AGD-15). Ce dossier permet de **recréer l'équipe de zéro**.

> **État au 03/12/2026** : lots 0 (cette documentation) et 1 (commande restreinte, liste d'autorisations et installation
> des accès, [Accès et révocation](acces.md)). Les agents n'existent pas encore dans Paperclip : leur création
> passe par une demande d'embauche soumise par le Chief of Staff et **approuvée par Julien**. Le compte de préprod et les
> accès (lot 1), les agents (lots 2 à 4), l'enchaînement et le journal (lot 5) et la mise en préprod à blanc (lot 6)
> complètent ces pages : toute différence constatée en les suivant est corrigée ici dans la même tâche.

## Les trois agents

| Agent | A le droit de | N'a pas le droit de |
|---|---|---|
| **Agent de préprod** | Mettre la préprod (`rpgplat-preprod`) à la version demandée : sauvegarde, code, migrations, démarrage, données de test et partie de démo ; remettre la préprod dans son dernier état connu si une étape échoue | Toucher à la production ; lancer la checklist ou la recette Claude API ; lire la clé Claude API ; écrire dans un dépôt Git ; corriger du code ou la documentation |
| **Agent de recette** | Passer la [checklist](../06-checklist-production.md) sur la préprod (CI, santé, sécurité par rôle) ; lancer la recette Claude API **si le passage la demande**, dans les plafonds ; vérifier que `docs/deploiement/` est à jour et proposer une correction sur une branche `docs/deploiement-ecart/…` | Toucher à la production ; déployer ou modifier la préprod ; dépasser un plafond ; pousser sur `main` ou modifier un fichier hors de `docs/deploiement/` ; corriger du code |
| **Agent de rapport** | Lire le passage (journal, résultats, coût) et rédiger le rapport de mise en production, ou le rapport d'échec, puis le remettre à Julien par une notification Paperclip | Se connecter au NAS ; lire la clé Claude API ; écrire dans un dépôt Git ; décider ou déclencher la mise en production |

Interdits communs, sans exception (AGD-6 à AGD-10) :

1. **Aucun agent ne touche à la production** : ni `scripts/platform.sh` sur le projet `rpgplat`, ni le dossier de
   production, ni sa base, ni ses conteneurs, ni le retour arrière. Julien seul met en production et revient en arrière.
2. **Aucun secret de production** dans l'environnement des agents (conteneur Paperclip, secrets Paperclip, compte de
   préprod).
3. La **clé Claude API** n'est accessible qu'à l'agent de recette.
4. **Git en lecture** ; seul l'agent de recette écrit, sur une branche, jamais sur `main`, et seulement dans
   `docs/deploiement/`. Faute d'offre GitHub payante, `main` n'est pas protégée techniquement : pour l'agent de recette,
   l'interdiction est formelle ([Droits Git](acces.md#droits-git)).
5. Une étape qui ne donne pas le résultat attendu **arrête la chaîne** : on ne contourne pas, on ne corrige pas, on
   rapporte (AGD-13).

## Recréer l'équipe de zéro

À suivre dans l'ordre ; chaque page dit le résultat attendu de chaque étape.

| # | Étape | Page | Qui |
|---|---|---|---|
| 1 | Créer le réseau Traefik de la préprod, puis le compte de préprod sur le NAS et ses deux clés SSH (`deploy/preprod/agent/install.sh`), puis les jetons GitHub | [Réseau](acces.md#réseau-traefik-de-la-préprod), [Installer](acces.md#installer) | Julien |
| 2 | Enregistrer les secrets dans Paperclip Secrets | [Accès et révocation](acces.md#secrets-paperclip) | Julien |
| 3 | Soumettre les trois embauches, puis les approuver | [Création dans Paperclip](creation-paperclip.md) | Chief of Staff, puis Julien |
| 4 | Lier les secrets à chaque agent | [Création dans Paperclip](creation-paperclip.md#lier-les-secrets) | Julien |
| 5 | Ajouter le déclenchement aux consignes des agents de développement | [Enchaînement](enchainement.md#déclenchement) | Julien ou Chief of Staff |
| 6 | Passer les tests d'accès et la mise en préprod à blanc | [Test de bon fonctionnement](test-de-bon-fonctionnement.md) | Julien lance, les agents exécutent |

Tant que l'étape 6 n'est pas passée, aucune vraie mise à jour ne passe par les agents.

## Pages

- [Création dans Paperclip](creation-paperclip.md) : demande d'embauche, modèle, skills, réglages ; fichiers prêts à
  soumettre dans [`embauche/`](embauche/).
- [Consignes](consignes/) : le texte `AGENTS.md` de chaque agent ([préprod](consignes/preprod.md),
  [recette](consignes/recette.md), [rapport](consignes/rapport.md)).
- [Accès et révocation](acces.md) : compte de préprod, secrets, droits Git, journal ; comment tout couper.
- [Enchaînement](enchainement.md) : de la fin d'une tâche de développement au rapport remis à Julien.
- [Test de bon fonctionnement](test-de-bon-fonctionnement.md) : tests d'accès (§13 du CDC) et mise en préprod à blanc.

Vérification : `python -m pytest -q tests/test_agents_deploiement_doc.py` contrôle que ces pages, les consignes et les
fichiers d'embauche restent cohérents avec les interdits ci-dessus.
Test d'accès A8 du 03/12/2026
