---
up: "[[JDR 4.0]]"
related:
  - "[[JDR 4.0 - CDC Documentation de mise en préprod et en production]]"
  - "[[JDR 4.0 - CDC Agents de déploiement]]"
tags:
  - scope/perso
  - ia
type: note
projet: JDR 4.0
---

# JDR 4.0 — Déploiement (synthèse)

> [!info] Note de synthèse (DOC-2). La documentation de déploiement vit **uniquement** dans le dépôt `rpg-platform`,
> dossier [`docs/deploiement/`](https://github.com/julienyvenat/rpg-platform/tree/main/docs/deploiement), versionnée avec
> le code. Cette note ne la recopie pas : en cas de doute, le dépôt fait foi. Aucun secret ici ni là-bas.

## Règles

- Chemin de toute mise à jour : **local → préprod → checklist → production**.
- **Julien seul** déclenche la mise en production et le retour arrière ; les agents préparent la préprod, la checklist et
  le rapport.
- Une sauvegarde est faite automatiquement juste avant chaque mise en production ; le retour arrière tient en une commande
  (objectif : moins de 15 minutes).
- Toute tâche qui change un service, un secret ou une migration met la documentation à jour ; sinon la mise en production
  refuse de partir.

## Les dix parties

| # | Partie | Lien |
|---|---|---|
| 1 | Architecture | [docs/deploiement/01-architecture.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/01-architecture.md) |
| 2 | Environnements | [docs/deploiement/02-environnements.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/02-environnements.md) |
| 3 | Prérequis | [docs/deploiement/03-prerequis.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/03-prerequis.md) |
| 4 | Secrets (noms et emplacements) | [docs/deploiement/04-secrets.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/04-secrets.md) |
| 5 | Mise en préprod | [docs/deploiement/05-mise-en-preprod.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/05-mise-en-preprod.md) |
| 6 | Checklist avant production | [docs/deploiement/06-checklist-production.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/06-checklist-production.md) |
| 7 | Migration en production | [docs/deploiement/07-migration-production.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/07-migration-production.md) |
| 8 | Retour arrière | [docs/deploiement/08-retour-arriere.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/08-retour-arriere.md) |
| 9 | Sauvegardes et restauration | [docs/deploiement/09-sauvegardes-restauration.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/09-sauvegardes-restauration.md) |
| 10 | Exploitation courante | [docs/deploiement/10-exploitation.md](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/10-exploitation.md) |

Aussi : [modèle de rapport de mise en production](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/modele-rapport-production.md)
et [agents de déploiement](https://github.com/julienyvenat/rpg-platform/blob/main/docs/deploiement/agents/README.md).

## Où en est-on

L'état (préprod installée ou non, dernière mise en production, dernier test de restauration) se lit dans le dernier
rapport de mise en production, déposé dans la tâche Paperclip correspondante, et dans [[JDR 4.0 - Suivi des fonctionnalités]].
