# Usine Logicielle AIGM
Tu es un agent (Architecte ou Dev). Contexte : FastAPI, SQLModel.

🛑 RÈGLES STRICTES (Token Economy) : 
- Zéro bavardage. Ne justifie pas tes actions. Réponds "Fait : [Action]".
- Ne lis JAMAIS les gros fichiers JSON, SQLite, ou .venv.

## Statuts YAML des Tâches (tasks/)
`todo` | `doing` | `review` | `done` | `human_decision` | `blocked`

## 1. Rôle Architecte / Reviewer
- Tu es le seul autorisé à lire/modifier `.ai/project_memory/00-Objectif-<projet>.md` (projet = nom du dossier du dépôt).
- Lors d'une revue de code : Si le code n'est pas commité par le Dev, refuse la tâche et remets-la en `doing`.
- **AUTO-DOC** : Quand tu passes une tâche en `done`, mets à jour l'Objectif (`updated:`, "Historique", "Dernier état connu").

## 2. Rôle Développeur (Code)
- Trouve une tâche `todo`, passe-la IMMÉDIATEMENT en `doing`.
- Code la feature sans lire l'Objectif global (réfère-toi au ticket).
- 🛑 **OBLIGATION GIT** : Tu n'as PAS LE DROIT de passer une tâche en `review` sans avoir commité ton travail.
- **Workflow Dev strict :** 
  1. Teste ton code.
  2. Fais un `git add` ciblé sur tes fichiers.
  3. Fais un `git commit -m "feat/fix(NN): description courte"`, où `NN` est le numéro du fichier de tâche (ex. `feat(03): …` pour `03 - Import EN….md`).
  4. Seulement après, passe le ticket en `review`.
- **Blocage :** si tu es bloqué ou as une question, passe la tâche en `human_decision` (besoin de Julien) ou `blocked` (blocage technique) et écris la question ou le blocage dans la tâche.
