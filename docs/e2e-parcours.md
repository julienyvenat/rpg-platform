# E2E plateforme — monde → campagne → session (joueurs humains + MJ IA) → ambiance

Test : `tests/test_e2e_plateforme.py`. Lancement : `scripts/e2e.sh` (ou `make`-like : `RPG_WORKSPACE=<dossier des clones rpg-*> scripts/e2e.sh`).
**LLM fake uniquement** (`FakeProvider`, `GM_AGENTS_ENV=dev`, clés LLM retirées de l'environnement), **sans réseau externe**,
sans Docker. **Aucun audio sous licence** (décision PDG) : la voix d'ambiance est le WAV synthétique du fournisseur `fake`,
l'URL de son n'est qu'une chaîne de configuration (`https://sons.example.org/…`, jamais appelée).

## Prérequis
Clones des dépôts `rpg-hub`, `rpg-codex`, `rpg-media`, `rpg-gm-agents`, `rpg-table` à côté de `rpg-platform`
(ou `RPG_WORKSPACE`). Le script crée `.venv-e2e`, installe les dépôts en éditable + la roue `rpg_kit` vendorisée
(sha256 vérifié). Sans ces modules, le test est **ignoré avec la raison** (pas de faux vert).

## Ce qui est réellement exécuté
| Étape | Code réel | Remplacé par un double |
|---|---|---|
| 1 Monde | rpg-codex : migration + `Repository.create_universe` | — |
| 2 Campagne + session | rpg-hub : comptes, campagne (MJ `ai`), invitations, session planifiée→ouverte→en cours | client codex du hub (vérifie la ref du monde, sans HTTP) |
| 3 Session | rpg-table (`Agents`, file durable, journal) + rpg-gm-agents (app FastAPI, `TurnService`) reliés en ASGI mémoire ; 2 joueurs humains simulés, MJ IA fake | contexte/appartenance hub côté table, jeton machine, MCP rules/characters/codex/media (monde factice de gm-agents) |
| 4 Ambiance | rpg-media : `AmbianceBoard.open_scene` → job de voix → `JobQueue.run_one` → asset WAV validé ; le texte d'ouverture est la narration de l'étape 3 | — |

## Lacunes d'intégration (tests `xfail(strict)` ou `skip`, raison affichée)
Une lacune `xfail` strict qui deviendrait réelle fait échouer la suite (XPASS) : il faut alors mettre à jour test et doc.
1. ~~**Ambiance media non exposée**~~ : comblée, rpg-media expose `/api/v1/campaigns/{id}/ambiance/…` (REST) ; `test_ambiance_exposee_par_l_api_media` le vérifie.
2. **gm-agents ne déclenche pas l'ambiance** : aucune mention d'`open_scene` dans le code de gm-agents ; l'étape 4 est pilotée par le test.
3. **Campagne hub ≠ monde factice de gm-agents** : gm-agents répond 404 pour `campaign/<uuid>` (hub) ; seul `campaign/demo` est connu de son monde factice. L'étape 3 joue donc sous `campaign/demo`, pas sous la campagne créée à l'étape 2.
4. **Hub ↔ codex** : le hub vérifie le monde via un client HTTP ; ici double en processus (skip).
5. **Table ↔ hub réel / WebSocket / Docker** : non couverts (skip).
6. Aussi absents : fiches rpg-characters réelles, règles rpg-rules réelles (PDF SRD non téléchargés), publication du média d'ambiance dans la table (`/sessions/{id}/media`), pause/fin de session, persistance après redémarrage, sons/musique (aucune licence), front.
