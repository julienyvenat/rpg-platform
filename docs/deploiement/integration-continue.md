# Intégration continue et protection de `main`

CDC « Intégration continue » v1.0 (CI-4, CI-9), lot 3. À chaque envoi sur GitHub et à chaque demande de fusion, chaque
dépôt `rpg-*` lance deux workflows GitHub Actions, avec le faux fournisseur et sans aucun secret :

- `tests` (`.github/workflows/tests.yml`) : la suite pytest du service (lot 0) ;
- `verifications` (`.github/workflows/verifications.yml`) : son job `rapides` vérifie le style, les types, l'absence
  de secret (lot 2) et les failles connues des dépendances et de l'image Docker (CI-11, voir
  [Failles connues](#failles-connues-ci-11)). Il repasse aussi chaque lundi matin sur `main`.

La **protection de la branche `main`** rend ces vérifications **obligatoires** : une demande de fusion dont un test échoue
ne peut pas être fusionnée, et personne ne peut contourner la règle, ni Julien ni un agent. Julien l'active lui-même dans
les réglages GitHub de chaque dépôt (CI-9), en suivant les étapes ci-dessous.

## Vérifications obligatoires par dépôt

GitHub demande le **nom du job**, pas celui du workflow. Les dépôts dont la suite est coupée en deux moitiés
(`matrix.moitie`) ont deux jobs `pytest (0)` et `pytest (1)` ; `rpg-hub` a en plus le parcours en largeur 390 px.

| Dépôt | Vérifications à cocher (workflow `tests`) | Vérification rapide (workflow `verifications`) |
|---|---|---|
| `rpg-characters` | `pytest (0)`, `pytest (1)` | `rapides` |
| `rpg-codex` | `pytest` | `rapides` |
| `rpg-gm-agents` | `pytest` | `rapides` |
| `rpg-hub` | `pytest`, `parcours-390` | `rapides` |
| `rpg-media` | `pytest` | `rapides` |
| `rpg-platform` | `pytest` | `rapides` |
| `rpg-rules` | `pytest` | `rapides` |
| `rpg-table` | `pytest (0)`, `pytest (1)` | `rapides` |

Une tâche qui ajoute, renomme ou coupe un job de ces deux workflows met ce tableau à jour **et** demande à Julien de
refaire l'étape 5 sur le dépôt concerné : sinon GitHub attend pour toujours un job qui n'existe plus, et plus rien ne se
fusionne.

## Activer la protection (Julien, une fois par dépôt)

Durée : environ 2 minutes par dépôt. Les dépôts doivent être **publics** (c'est le cas depuis le 14/12/2026) : sur un
compte GitHub gratuit, un dépôt privé n'a pas de protection de branche.

1. Ouvrir `https://github.com/julienyvenat/<dépôt>/settings/branches` (onglet **Settings**, puis **Branches** dans la
   colonne de gauche).
2. Cliquer sur **Add classic branch protection rule** (ou **Add rule**). Ne pas choisir « Add branch ruleset ».
3. **Branch name pattern** : `main`.
4. Cocher **Require status checks to pass before merging**. Laisser **Require branches to be up to date before merging**
   **décoché** : coché, il obligerait à remettre chaque PR à jour et à relancer sa CI après chaque fusion, ce qui
   bloquerait les fusions en série des PR d'un même lot.
5. Dans le champ de recherche **Search for status checks in the last week for this repository**, taper puis sélectionner
   une à une les vérifications du tableau ci-dessus pour ce dépôt (chacune apparaît avec l'icône GitHub Actions). Elles
   s'affichent ensuite sous « Status checks that are required ».
6. Tout en bas, cocher **Do not allow bypassing the above settings** : sans cette case, un administrateur (donc le compte
   `julienyvenat`, celui qu'utilisent aussi les agents) pourrait fusionner malgré un test rouge.
7. Laisser décochés **Allow force pushes** et **Allow deletions**. Ne rien cocher d'autre (en particulier pas
   **Require a pull request before merging** avec relecture obligatoire : seul Julien relit, et GitHub refuse qu'un
   compte approuve sa propre PR).
8. Cliquer sur **Create**. La règle `main` apparaît dans la liste « Branch protection rules ».

Refaire les étapes 1 à 8 pour les huit dépôts, puis répondre à la question posée sur la tâche Paperclip : l'agent vérifie.

## Vérifier (agent ou Julien)

Lecture seule, avec n'importe quel jeton qui lit les réglages du dépôt :

```bash
for r in characters codex gm-agents hub media platform rules table; do
  gh api repos/julienyvenat/rpg-$r/branches/main/protection \
    --jq "\"rpg-$r \(.required_status_checks.contexts | sort | join(\",\")) strict=\(.required_status_checks.strict) admins=\(.enforce_admins.enabled) force=\(.allow_force_pushes.enabled)\""
done
```

Résultat attendu, une ligne par dépôt, par exemple
`rpg-hub parcours-390,pytest,rapides strict=false admins=true force=false` : les vérifications du tableau, `admins=true`
(étape 6) et `force=false`. `Branch not protected (HTTP 404)` : la règle manque sur ce dépôt.

Sur une demande de fusion dont un test échoue, la page de la PR affiche « Merging is blocked » et
`gh pr view <n> -R julienyvenat/<dépôt> --json mergeStateStatus` renvoie `BLOCKED` ; une fusion par l'API est refusée.

Un envoi direct sur `main` est refusé de la même façon tant que le commit n'a pas ses vérifications vertes.

Constaté le 15/12/2026 (YVE-352) sur la PR d'essai rpg-media#25, dont un test échouait exprès : `BLOCKED`, et la fusion
par l'API avec l'identité administrateur des agents a été refusée (HTTP 405, « 2 of 2 required status checks are in
progress », puis « Required status check "pytest" is failing »). La PR a été fermée sans fusion.

## Failles connues (CI-11)

Le job `rapides` analyse avec Trivy les dépendances du dépôt et son image Docker, construite pour l'occasion :

- faille **critique ou haute qui a un correctif** : échec ; toutes les autres : signalées dans le journal ;
- mauvaise configuration critique : échec ; haute : signalée ;
- analyse impossible (base des failles injoignable, image qui ne se construit pas) : échec, jamais un vert par défaut.

**Corriger** : monter la version de la dépendance ou de l'image de base. **Exception** : une ligne dans `.trivyignore`,
avec sa raison et une date de fin (`exp:AAAA-MM-JJ`) ; à cette date, la faille bloque de nouveau.

**`main` devient rouge un lundi sans modification** : une faille vient d'être publiée. La préprod refuse alors ce commit.
Corriger par une PR et déployer le nouveau commit. Si la cause était une panne passagère, relancer l'exécution
(`gh run rerun <numéro> -R julienyvenat/<dépôt> --failed`) : la relance remplace l'échec. Un passage vert le lundi suivant
ne suffit pas : la page santé redevient verte (elle lit la dernière exécution), mais la préprod compte encore l'ancien échec
et refuse le commit tant que l'exécution rouge n'est pas relancée ou qu'un nouveau commit n'est pas déployé.

**Ce que l'analyse ne voit pas** :

- les autres images : seule l'image principale de chaque dépôt est analysée, pas la base de données (image tierce), ni Piper,
  ni le serveur du PC de calcul (`rpg-media/docker/`) ;
- la bibliothèque de sons de `rpg-media`, remplacée par un dossier vide pour gagner du temps : un téléchargement cassé ne se
  voit qu'à la construction sur le NAS ;
- l'image réellement en service : l'analyse porte sur une image fraîche, l'image en service peut être plus ancienne ;
- GitHub arrête les passages programmés d'un dépôt public après 60 jours sans activité : les réactiver dans **Actions**.

## Préprod et page santé (lot 4)

- **Préprod (CI-10, AGD-12b)** : la commande des agents sur le NAS ne déploie qu'un commit dont la CI est finie et
  verte. `deployer <dépôt>=<commit>` lit les check-runs du commit par l'API publique de GitHub, sans jeton, et refuse
  avant toute action, avec le lien de la CI : `CI rouge pour <commit> : <jobs>`, `CI en cours …`, `aucune CI …`
  (pas de job `pytest` réussi, par exemple un commit d'avant le 14/12/2026), `limite d'appels GitHub atteinte …`
  (60 appels par heure sans jeton, partagés avec la page santé ; l'heure de relance est donnée) ou
  `état de la CI … illisible`. La chaîne
  s'arrête sur un rapport d'échec ([consigne de l'agent de préprod](agents/consignes/preprod.md)). Production : Julien
  vérifie lui-même la case 2 de la [checklist](06-checklist-production.md).
- **Page santé (CI-8, SA-10c)** : le collecteur `rpg-sante` relève toutes les 30 minutes la CI du dernier commit de
  `main` des huit dépôts ([sante/README.md](../../sante/README.md)) ; la page admin du hub (`/admin/sante`, section
  « Intégration continue ») montre pour chacun vert, rouge, en cours ou absente, le commit, et pour une CI rouge le job
  en échec, son lien et le premier échec précis que GitHub en donne. Les badges des README restent la vue publique.

## Ce que les agents ne font jamais

- Modifier, désactiver ou supprimer une règle de protection ou un ruleset (`…/branches/main/protection`, `…/rulesets`,
  page Settings), même pour « débloquer » une fusion.
- Fusionner une PR rouge ou en attente, relancer un job pour masquer un test instable sans le signaler (un test instable
  est corrigé dans une tâche dédiée, CDC § 7).
- Renommer ou supprimer un job obligatoire sans la mise à jour du tableau et la demande à Julien décrites plus haut.

**Limite connue** : l'identité GitHub gérée par Paperclip, celle des agents de développement, agit au nom du compte
`julienyvenat` à travers l'application « Paperclip for GitHub », qui a la permission `administration: write`. Elle
**pourrait** donc techniquement modifier la règle. La case « Do not allow bypassing » empêche toute fusion qui
contourne les vérifications tant que la règle existe ; sa modification reste interdite par consigne et se contrôle par la
commande de vérification ci-dessus. Les jetons des agents de déploiement ([agents/acces.md](agents/acces.md#droits-git))
n'ont pas ce droit : pour eux le refus est technique.
