# rpg-platform

Dossier racine de la plateforme de JDR issue du découpage d'AIGM. Chaque service est un dépôt git indépendant, rangé ici :

| Dossier | Rôle |
|---|---|
| `rpg-rules/` | Référentiel des règles (SRD 5.2.1 FR/EN) : web UI, API, MCP |
| `rpg-media/` | Génération et stockage d'images et de voix |
| `rpg-characters/` | Fiches de personnage validées contre les règles |
| `rpg-codex/` | Univers, lieux, PNJ, factions, scénarios |
| `rpg-gm-agents/` | MJ IA : arbitre, narrateur, directeur de scène |
| `rpg-hub/` | Comptes, campagnes, sessions, front principal |
| `rpg-table/` | Jeu en temps réel : WebSocket, battlemap, dés, tours |

Ce dépôt ne versionne que ce qui assemble les services : compose global, `.env.example`, procédures de déploiement et de sauvegarde. Le compose global arrive avec la tâche « Déploiement de la plateforme ».

Roadmap et tâches : vault Obsidian, `knowledge/memory/objectives/AIGM/00 - Roadmap refactor AIGM.md`.
