# Rapport de mise en production — modèle

Copier ce modèle dans un document de la tâche Paperclip qui propose la mise en production, et remplir chaque partie
(DOC-19). Une partie sans objet porte « sans objet » et sa raison ; aucune partie n'est supprimée. **Aucun secret** :
ni mot de passe, ni clé, ni jeton, ni lien d'invitation ; seulement des noms, des commandes et des résultats.

---

## Rapport de mise en production du `<JJ/MM/AAAA>`

**Proposition** : mettre en production `<résumé en une phrase>`.
**Préparé par** : `<agent ou personne>`, sur la préprod `preprod.jdr.yvenat.eu`.
**Décision** : Julien seul. Ce rapport ne déclenche rien.

**Démo de recette** : `RÉUSSIE` / `ÉCHEC` — `<n>` étapes réussies, `<n>` échouées (exécution `recette-demo-<horodatage>`,
graine `<n>`, empreinte du déroulé `<empreinte>`). Chaque étape échouée ici, en tête, avec ce qui a été constaté et sa
capture d'écran jointe au document (PRS-17) :

- `<étape>` (`<service>`) : `<constaté>` — capture `<étape>.png`

Recette manuelle de Julien (facultative) : « non jouée », ou ses étapes non cochées et commentaires (`recette-demo-manuel`).

### 1. Versions

| Dépôt | En production | Proposé (testé en préprod) | Change |
|---|---|---|---|
| rpg-platform | `<sha>` | `<sha>` | oui / non |
| rpg-hub | | | |
| rpg-rules | | | |
| rpg-media | | | |
| rpg-characters | | | |
| rpg-codex | | | |
| rpg-gm-agents | | | |
| rpg-table | | | |

### 2. Changements

Une ligne par tâche ou PR livrée depuis la dernière production : `<YVE-NN>` — `<dépôt>#<PR>` — ce qui change pour les
joueurs ou l'exploitation. Nouveaux services, secrets (noms seulement) et variables de `.env` à ajouter en production.

### 3. Migrations de base

| Service | Migration | Jouée en préprod | Réversible |
|---|---|---|---|
| `<service>` | `<identifiant>` | oui, sans erreur | non : seul le retour arrière par sauvegarde la défait |

### 4. Résultats de la checklist

| # | Case | Résultat | Preuve |
|---|---|---|---|
| 1 | Documentation à jour | PASS / FAIL | sortie de `check-deploiement-doc.py` |
| 2 | Tests automatiques | PASS / FAIL | lien du run CI vert par dépôt, ou nombre de tests et échecs connus nommés |
| 3 | Santé (`smoke`, `preprod verify`) | PASS / FAIL | nombre de `PASS` / `FAIL` |
| 4 | Migrations jouées en préprod | PASS / FAIL | liste ci-dessus |
| 5 | Sécurité par rôle (`preprod roles`) | PASS / FAIL | `14 PASS` ou les lignes `FAIL` |
| 6 | Recette Claude API | PASS / FAIL / non demandée | nom de la recette |
| 7 | Retour arrière prêt | PASS / FAIL | date du dernier test de restauration en préprod |
| 8 | Démo de recette | PASS / FAIL | nombre d'étapes réussies et échouées, durée (détail en tête du rapport) |
| 9 | Fournisseurs d'IA en production | PASS / FAIL | propriétaires et modes des trois `master.key`, aucune variable interdite |
| 10 | Banc de manipulation du MJ IA | PASS / FAIL (bloquant) | exécution `banc-manipulation-<horodatage>`, cas bloquants ouverts, entorses aux règles signalées, coût |

### 5. Coût de la recette Claude API

`<montant> USD` (`rpg-gm-agents costs --run <recette>` en préprod), plafond de la préprod `<montant>`. Ou « non demandée ».

### 6. Risques

Ce qui peut mal tourner en production et comment on le voit : migration longue, service indisponible pendant la
recréation, changement de comportement visible des joueurs, dépendance externe (fournisseur d'IA, DNS, certificat).
Pour chaque risque : probabilité (faible / moyenne / forte), impact, parade.

### 7. Mise en production (à lancer par Julien)

Procédure : [7. Migration en production](07-migration-production.md). Commande, avec les seuls dépôts qui changent :

```bash
cd <dossier de production>
export COMPOSE_ENV_FILES=.env.production
scripts/platform.sh deploy <dépôt>=<sha> <dépôt>=<sha>…
```

Durée estimée : `<minutes>`. Coupure visible des joueurs : `<oui / non, durée>`. Variables ou secrets à ajouter à
`.env.production` avant : `<noms, ou aucun>`.

### 8. Retour arrière

Si la vérification de santé de la production échoue (procédure : [8. Retour arrière](08-retour-arriere.md)), avec le
dossier affiché par `deploy` (`point de retour arrière : …`) :

```bash
scripts/platform.sh rollback backups/rpgplat-<horodatage> --identity <chemin de l'identité age>
```

Dernier test de restauration en préprod : `<JJ/MM/AAAA>`, `PASS`. Durée du dernier retour arrière répété en préprod :
`<minutes>`. Objectif : production revenue à l'état d'avant en moins de 15 minutes.
