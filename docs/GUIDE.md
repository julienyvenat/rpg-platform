# Guide d'utilisation de la plateforme JDR

Parcours : **monde → campagne → session → MJ IA → ambiance**.
Rédigé le 2026-11-21 à partir du code réel des dépôts `rpg-*` (branche `main` de chacun) ; chaque commande
ci-dessous a été **exécutée** (Python 3.10.12, sans Docker, sans clé LLM, sans réseau applicatif) et sa sortie
est résumée. Ce qui n'a pas été exécuté est dit comme tel. Complète `docs/guide-utilisation.md` (démo gm-agents seule).

## 0. Vue d'ensemble
| Étape | Service | Rôle |
|---|---|---|
| Monde | `rpg-codex` | univers, lieux, PNJ, scénarios (REST, MCP, `migrate`, `serve`) |
| Campagne | `rpg-hub` | comptes, campagne (MJ humain ou `ai`), invitations, sessions `planned → open → running → closed` |
| Session | `rpg-table` | salles temps réel, dés, tours, journal, pont vers le MJ IA |
| MJ IA | `rpg-gm-agents` | arbitre, narrateur, directeur de scène (`serve`, `mcp`, `play`, `bench`) |
| Ambiance | `rpg-media` | scènes, narration d'ouverture (voix), visuel, préréglages de sons par URL |
| Autres | `rpg-rules`, `rpg-characters` | règles SRD 5.2.1 ; fiches de personnage |

## 1. Préparer
```sh
export GH_TOKEN=...   # jamais écrit ici ; gh repo clone julienyvenat/rpg-<service>
for r in platform hub table characters codex gm-agents media rules; do gh repo clone julienyvenat/rpg-$r; done
```
Résultat : 8 dépôts clonés, remote HTTPS sans identifiants.

## 2. MJ IA : jouer une partie scriptée (LLM factice)
```sh
cd rpg-gm-agents && python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
echo "1cba45d1…835b1  vendor/rpg_kit-0.1.1-py3-none-any.whl" | sha256sum -c -     # → OK
.venv/bin/pip install --no-index --no-deps --force-reinstall vendor/rpg_kit-0.1.1-py3-none-any.whl
.venv/bin/rpg-gm-agents play --fake docs/scenarios/demo-fake.json 2>/dev/null
```
Sortie (code 0) : 3 tours ; tour 2 : `dé 1d20+5 = 25`, `dé 1d8+3 = 5`, règle `rules:equipment/longbow`,
`effect.proposed … "applicable": false`, narration du MJ ; tour 3 : « Il vous reste 20 PV sur 20. »
Les réponses du MJ sont lues dans le scénario : ce n'est pas un vrai LLM.

Garde production :
```sh
GM_AGENTS_ENV=production .venv/bin/rpg-gm-agents play --fake docs/scenarios/demo-fake.json
```
Sortie : `rpg-gm-agents: The fake provider is forbidden in production (fake_in_production)` (refus).

Tests du service : `.venv/bin/python -m pytest -q` → **396 passed, 6 skipped** (95 s).

## 3. Monde : démarrer le codex
```sh
export CODEX_DEVELOPMENT=true CODEX_DATABASE_URL=sqlite:///./cx/codex.db
rpg-codex migrate ; rpg-codex db-status       # → « codex schema version: 6 »
rpg-codex serve --port 8765 &  curl localhost:8765/healthz
```
Sortie : `{"status":"ok","service":"rpg-codex"}`. Création de monde : testée via `Repository.create_universe`
dans le e2e (§4) ; je n'ai pas appelé l'API REST authentifiée à la main.

## 4. Parcours complet monde → campagne → session → ambiance (e2e, LLM fake)
Branche `aios/e2e-parcours` de ce dépôt (**PR platform#2, non fusionnée** : sans elle, `scripts/e2e.sh` n'existe pas sur `main`).
```sh
git worktree add ../plat-e2e origin/aios/e2e-parcours && cd ../plat-e2e
RPG_WORKSPACE=<dossier des clones rpg-*> scripts/e2e.sh
```
Sortie (≈ 90 s avec installation) : **4 passed, 2 skipped, 3 xfailed** :
1. `etape1_creation_de_monde` PASSED (codex réel) ;
2. `etape2_creation_de_campagne_et_session` PASSED (hub réel : comptes, campagne MJ `ai`, invitations, session planifiée→ouverte→en cours) ;
3. `etape3_session_deux_joueurs_humains_et_mj_ia_fake` PASSED (table + gm-agents, 2 joueurs simulés) ;
4. `etape4_narration_d_ambiance_media_fake` PASSED (media : scène → job de voix → asset WAV).

Utilisé avec les `main` des dépôts ; les xfail/skip sont les lacunes de la section « Limites ».

## 5. Ambiance
`rpg_media/core/ambiance.py` : scènes (`AmbianceBoard.add_scene`), narration d'ouverture (`open_scene`, voix `fake`),
visuel (`select_visual`), sons = `MEDIA_AMBIANCE_SOUND_BASE_URL` + préréglages `MEDIA_AMBIANCE_SOUND_PRESETS`
(`taverne=tavern.ogg`). Sur `main`, c'est une **bibliothèque** : seul le test e2e (§4, étape 4) l'a exécutée.
Aucun audio n'est embarqué (décision : pas de son sous licence) ; l'URL de son n'est jamais appelée.

## 6. Lancer les services à la main
`rpg-hub --help` : `serve, bootstrap-admin, create-user, identity-rotate, mcp, register-ui-client, register-service-client, db-upgrade`.
`rpg-table`, `rpg-media` : `serve`, `mcp`. `rpg-codex` : `serve, mcp, migrate, db-status, reindex, index-worker`.
(Aide affichée, vérifiée ; seul codex a été réellement démarré.) Production hub/Docker : README de `rpg-hub` et
`docs/deployment.md` — **non exécuté** (Docker absent).

## Limites connues
- **PR non fusionnées** : platform#2 (e2e + `scripts/e2e.sh`), table#4 (lancement de session) et #5 (pause/reprise/fin), media#3 (extra `dev`) et #4 (ambiance en REST/MCP), gm-agents#2 (campagne `campaign/<uuid>` du hub) et #3 (démo MJ IA + 2 joueurs en HTTP, ambiance). Tout ce qu'elles apportent est **non vérifié ici**.
- **LLM** : fournisseur `fake` uniquement ; aucun vrai MJ IA joué. La clé serveur renvoie 401 d'après la mission (le code gm-agents a une erreur guidée `llm_rejected` sur 401) : non reproduit par moi, pas de clé utilisée.
- Lacunes du e2e (xfail) : ambiance media non exposée en REST/MCP sur `main` ; gm-agents ne déclenche pas l'ambiance ; gm-agents refuse en 404 la campagne réelle du hub (la session est jouée sous `campaign/demo`).
- Skips : lien hub↔codex réel (double en processus), table↔hub réel / WebSocket / Docker.
- Non exécutés : front React, WebSocket, battlemap navigateur, rpg-characters, rpg-rules (PDF SRD non téléchargés), pause/fin de session, persistance après redémarrage, sons/musique.
- Pas d'ambiance en direct dans la table (`/sessions/{id}/media`) vérifiée.
