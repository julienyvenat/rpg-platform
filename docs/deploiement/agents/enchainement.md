# Enchaînement : de la tâche livrée au rapport

Un **passage** est une tâche Paperclip qui porte une mise à jour de la préprod jusqu'au rapport. Elle passe de main en main
(préprod, puis recette, puis rapport, puis Julien) : son fil de commentaires est le journal du passage, son document
`rapport` est le rapport daté et conservé (AGD-11 à AGD-14).

> **État au 04/12/2026** : en service. Le déclencheur ci-dessous figure dans les consignes du Développeur JDR et de
> l'Ingénieur JDR depuis le 04/12/2026. Le modèle de rapport et la checklist viennent du lot 3 du CDC « Documentation de
> mise en préprod et en production » ([6. Checklist](../06-checklist-production.md)).

```
tâche de développement livrée (PR fusionnée, docs/deploiement/ à jour : DOC-23)
  └─> passage créé, assigné à l'agent de préprod
        ├─ échec ─> préprod remise dans son dernier état connu ─┐
        └─ OK ─> assigné à l'agent de recette                    │
              ├─ échec ──────────────────────────────────────────┤
              └─ OK ─> assigné à l'agent de rapport              │
                    rapport de mise en production   <────────────┘ rapport d'échec
                      └─> notification à Julien, qui décide seul de la mise en production
```

## Déclenchement

Le passage est créé par l'agent de développement (ou l'Ingénieur JDR) qui clôt une tâche **livrée** : PR fusionnée sur
`main`, CI verte, `docs/deploiement/` à jour. Texte à ajouter aux consignes des agents de développement :

> Quand tu clos une tâche JDR 4.0 dont la PR est fusionnée sur `main`, cherche un passage en préprod ouvert et encore en
> `todo` (titre « Passage en préprod »). S'il existe, ajoute-lui ta tâche et les commits, en commentaire. Sinon, crée-le
> dans le projet JDR 4.0 avec le modèle de `rpg-platform/docs/deploiement/agents/enchainement.md`, assigné à l'Agent de
> préprod JDR. Ne lance jamais toi-même un déploiement.

Modèle de passage (titre : `Passage en préprod — <AAAA-MM-JJ> — <résumé>`) :

```markdown
## Tâches livrées
- YVE-NN : <titre> (PR <lien>)

## Commits à déployer (sur origin/main)
- rpg-<service>=<sha complet>

## Recette Claude API
non            <!-- ou : haiku, plafond 2 $ ; sonnet, plafond 10 $ -->

## À blanc
non            <!-- oui : test de bon fonctionnement, aucun commit nouveau -->
```

## Étapes

Chaque agent commente chaque étape dans le passage : commande, résultat attendu, résultat obtenu, horodatage UTC.

1. **Agent de préprod** ([consigne](consignes/preprod.md)) : vérifie qu'aucun autre passage n'est ouvert (sinon il
   bloque celui-ci sur l'autre et s'arrête), sauvegarde la préprod, déploie les commits, applique les migrations, recharge
   les données de test et la partie de démo, contrôle la santé, puis lance le test de restauration (case 7 de la checklist). Puis il assigne le passage à l'Agent de recette JDR.
2. **Agent de recette** ([consigne](consignes/recette.md)) : vérifie la documentation (`check-deploiement-doc.py` sur
   `origin/main`), passe la [checklist](../06-checklist-production.md), lance la recette Claude API si le passage la
   demande, signale un écart de documentation par une PR sur une branche `docs/deploiement-ecart/…`. Puis il assigne le
   passage à l'Agent de rapport JDR.
3. **Agent de rapport** ([consigne](consignes/rapport.md)) : rédige le document `rapport` du passage, puis notifie Julien.

## Échec d'une étape (AGD-13)

- L'agent qui constate l'échec **s'arrête** : il ne corrige pas, ne relance pas autrement, ne passe pas à l'étape
  suivante.
- Si l'échec survient pendant le déploiement, l'agent de préprod **remet la préprod dans son dernier état connu**
  (`remettre <sauvegarde>` faite au début du passage), puis vérifie la santé.
- Il commente l'étape en cause et la sortie utile (lignes en erreur seulement, jamais de secret), puis assigne le passage
  à l'Agent de rapport JDR, qui rédige un **rapport d'échec**.

## Remise du rapport (AGD-14)

L'agent de rapport remet le rapport par une **notification dans Paperclip** : une demande de confirmation sur le passage
(`request_confirmation` avec `resolverPolicy: human_only`, pour qu'aucun agent ne puisse y répondre), adressée à Julien (« Rapport prêt : décider de la mise en production »), le passage passant en `in_review`. Julien lit le
rapport ; s'il met en production, il le fait lui-même en suivant [7. Migration en production](../07-migration-production.md),
puis clôt le passage. Une acceptation de la demande n'autorise aucun agent à agir sur la production.

## Un seul passage à la fois

La préprod est unique. Un passage qui arrive pendant qu'un autre est ouvert est bloqué par celui-ci dans Paperclip ; il
reprend automatiquement quand Julien **clôt** le premier (Paperclip réveille un bloqué quand son bloquant passe à `done`).
Julien clôt donc chaque passage dès sa décision prise, mise en production faite ou non.
