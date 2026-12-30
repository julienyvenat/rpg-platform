# Documentation de déploiement JDR 4.0

Source unique pour passer une mise à jour du **local** à la **préprod**, puis, après la checklist, à la **production**, et
pour revenir en arrière (CDC « Documentation de mise en préprod et en production » v1.0 validée le 01/12/2026, v1.1 du 03/12/2026 : démo de recette dans la checklist).

Deux lecteurs : **Julien**, qui décide et déclenche seul la mise en production, et les **agents**, qui suivent les étapes à la
lettre et signalent tout écart. Chaque procédure est écrite en étapes numérotées, avec la commande exacte et le résultat
attendu. Si le résultat obtenu diffère, on s'arrête et on le signale : on ne contourne pas une étape.

## Règles

1. **Aucun secret dans ce dossier** : seulement des noms de variables, leur emplacement et leur fournisseur. Une valeur de
   secret dans `docs/` fait échouer la vérification ci-dessous.
2. Chemin de toute mise à jour : **local → préprod → checklist → production** (DOC-18). Pas de raccourci.
3. **Julien seul déclenche la production** et le retour arrière. Aucun agent ne lance `scripts/platform.sh up` ou `run` sur le
   projet de production `rpgplat`.
4. Toute tâche qui ajoute ou change un service, un secret ou une migration met ce dossier à jour **dans la même tâche**
   (DOC-23). Sinon elle n'est pas terminée.

## Les dix parties

| # | Partie | Contenu |
|---|---|---|
| 1 | [Architecture](01-architecture.md) | Les huit dépôts, les services du compose, comment ils se parlent, inventaire (migrations, santé, données) |
| 2 | [Environnements](02-environnements.md) | Local, préprod, production : ce qui change entre eux |
| 3 | [Prérequis](03-prerequis.md) | Machines, domaines, Traefik, certificats, outils |
| 4 | [Secrets](04-secrets.md) | Liste par service : nom, emplacement, fournisseur. Jamais les valeurs |
| 5 | [Mise en préprod](05-mise-en-preprod.md) | Déployer la préprod pas à pas |
| 6 | [Checklist avant production](06-checklist-production.md) | Ce qui doit être vert avant de proposer une mise en production |
| 7 | [Migration en production](07-migration-production.md) | Ordre des services, migrations de base, transfert des données |
| 8 | [Retour arrière](08-retour-arriere.md) | Revenir à la version et aux données d'avant |
| 9 | [Sauvegardes et restauration](09-sauvegardes-restauration.md) | Sauvegardes chiffrées, restauration, test régulier |
| 10 | [Exploitation courante](10-exploitation.md) | Surveillance, journaux, mises à jour |

Les trois **agents de déploiement** (préprod, recette, rapport), leurs interdits, leurs accès et la façon de les recréer de
zéro sont décrits dans [agents/](agents/README.md).

Le [modèle de rapport de mise en production](modele-rapport-production.md) accompagne la checklist (partie 6). La
[répétition complète à blanc](repetition.md) joue toute la chaîne sur la préprod : sauvegarde, mise en production et retour
arrière, et le refus d'une documentation en retard (`preprod doc-en-retard`).

L'[intégration continue et la protection de `main`](integration-continue.md) : les vérifications GitHub Actions de
chaque dépôt, rendues obligatoires avant toute fusion, et les étapes que Julien suit pour activer la protection.

La note de synthèse du Vault (DOC-2), qui renvoie ici sans recopier : [NOTE-VAULT.md](NOTE-VAULT.md) (texte à déposer dans
le Vault, « My Work/Projects/JDR 4.0/rpg-platform/ »).

Commandes de la préprod (`scripts/platform.sh -p rpgplat-preprod preprod …`, refusées hors d'une préprod) : `seed` crée
les comptes de test et la partie de démo, `verify` contrôle qu'il n'y a que ces données, `roles` passe les tests de
sécurité par rôle ([5. Mise en préprod](05-mise-en-preprod.md)).

Mise en production et retour arrière, chacun en une commande lancée par Julien seul : `scripts/platform.sh deploy
<dépôt>=<commit>…` (sauvegarde automatique juste avant, services mis à jour dans l'ordre, puis `smoke`) et
`scripts/platform.sh rollback <sauvegarde> --identity <identité age>` (données et code d'avant). En préprod, les mêmes
commandes avec `-p rpgplat-preprod`, plus `preprod restore-test` pour le test de restauration régulier
([7](07-migration-production.md), [8](08-retour-arriere.md), [9](09-sauvegardes-restauration.md)).

Le runbook technique détaillé de la production actuelle (clients machine du hub, bascule de `compose.override.yaml`, réseau
Traefik, choix de sécurité) reste dans [`../deployment.md`](../deployment.md) ; les parties ci-dessus y renvoient par section.

## Vérification automatique (DOC-24, DOC-25)

```bash
python3 scripts/check-deploiement-doc.py
```

Résultat attendu : `documentation de déploiement à jour`, code de sortie 0. Sinon, une ligne par écart, puis code 1 :

- `service absent de docs/deploiement/01-architecture.md : <service>` : un service de `compose.yaml` n'est pas inventorié ;
- `secret absent de docs/deploiement/04-secrets.md : <VARIABLE>` : une variable secrète lue par `compose.yaml`,
  `.env.example` ou `scripts/*.sh` n'est pas listée ;
- `valeur de secret dans docs/<fichier>:<ligne>: <type>` : une valeur ressemblant à un secret est écrite dans `docs/`
  (la valeur n'est jamais affichée).

Une variable est considérée comme secrète si son nom contient `PASSWORD`, `PASSWD`, `PASS`, `SECRET`, `TOKEN` (pas
`TOKENS`), le mot `KEY` (`API_KEY`, `SIGNING_KEY`, `KEY_FILE`…), `CREDENTIAL`, `AGE_IDENTITY` ou `AGE_RECIPIENT`. Un service ou un secret compte comme documenté quand son nom apparaît entre
accents graves dans la partie concernée.

**Blocage de la mise en production** : `scripts/platform.sh up` et `scripts/platform.sh run` sans `--local` lancent cette
vérification avant toute action. En cas d'écart, ils s'arrêtent avec le code **3** et le message
`documentation de déploiement en retard sur le code : mise en production refusée`, sans construire ni démarrer aucun
conteneur. `deploy` fait le même contrôle sur la documentation **de la version visée**, avant sa sauvegarde (code 3).
`backup`, `restore` et `rollback` (retour arrière) ne sont jamais bloqués ; le mode `--local` non plus. Il n'existe pas de
contournement : en urgence, on corrige la documentation (ou on revient en arrière par `restore`).

Tests : `python -m pytest -q tests/test_deploiement_doc.py tests/test_preprod.py tests/test_mise_en_production.py`.
