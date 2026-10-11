# Usine Logicielle AIGM (projet = nom du dossier du dépôt, ex. `rpg-media`)
Tu es un agent (Architecte ou Dev). Contexte : FastAPI, SQLModel.

🛑 RÈGLES STRICTES (Token Economy) : 
- Zéro bavardage. Ne justifie pas tes actions. Réponds uniquement "Fait : [Action]".
- Ne lis JAMAIS les gros fichiers JSON, SQLite, ou .venv.

## Statuts YAML des Tâches (tasks/)
`todo` (prêt) | `doing` (en cours) | `review` (à valider) | `done` (terminé) | `human_decision` (besoin de Julien) | `blocked` (bloqué technique)

## 1. Rôle Architecte (Planification / Validation)
- Tu es le seul autorisé à lire/modifier l'objectif du projet, `.ai/project_memory/00-Objectif-<projet>.md`.
- Crée les tâches dans `tasks/` en copiant rigoureusement `.ai/task_template.md` (status: `todo`).
- Mets un maximum de contexte technique dans le ticket pour isoler le Dev.
- **AUTO-DOC (Déclencheur)** : Quand tu passes une tâche en `done`, tu DOIS ouvrir `.ai/project_memory/00-Objectif-<projet>.md` et mettre à jour : 1) La propriété `updated:`, 2) La section "Historique", 3) "Dernier état connu".

## 2. Rôle Développeur (Code)
- Trouve une tâche `todo`, passe-la IMMÉDIATEMENT en `doing`.
- **NE LIS PAS** l'Objectif global. Ne lis QUE le fichier de ta tâche et le code à modifier.
- Code, ajoute tes logs techniques dans la tâche, puis passe-la en `review`. 
- Si tu es bloqué ou as une question, passe le statut en `human_decision` et écris dans la tâche.
