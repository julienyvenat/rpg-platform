# 6. Checklist avant production

> **État au 01/12/2026** : squelette. Le lot 3 du CDC complète cette checklist et ajoute le modèle de rapport de mise en
> production remis à Julien (résultats des tests, coût de la recette Claude API, changements, risques, commande de retour
> arrière).

La checklist se passe **sur la préprod** à jour ([5. Mise en préprod](05-mise-en-preprod.md)). Une case non cochée = pas de
proposition de mise en production.

1. **Documentation à jour** : `python3 scripts/check-deploiement-doc.py` → `documentation de déploiement à jour`, code 0.
   Les tâches livrées depuis la dernière production ont mis à jour `docs/deploiement/` (DOC-23).
2. **Tests automatiques** : la CI (ou la suite complète) de chaque dépôt modifié est verte sur le commit déployé.
   Attendu : lien du run vert par dépôt dans le rapport.
3. **Santé** : `scripts/platform.sh -p rpgplat-preprod smoke` → que des `PASS`.
4. **Recette Claude API** (si demandée) : à décrire par le CDC « Claude API pour les tests et la préprod » ; noter son coût.
5. **Tests de sécurité par rôle** (MJ, hôte, joueur, anonyme) : à décrire au lot 3.
6. **Migrations** : la liste des migrations à appliquer (hub, codex, table…) est connue et a été jouée en préprod sans erreur
   ([7. Migration](07-migration-production.md)).
7. **Retour arrière prêt** : une sauvegarde de préprod a été restaurée avec succès récemment
   ([9. Sauvegardes](09-sauvegardes-restauration.md#test-de-restauration-régulier)) ; la commande de retour arrière est
   écrite dans le rapport ([8. Retour arrière](08-retour-arriere.md)).
8. **Rapport** remis à Julien. Julien seul décide et déclenche la production.
