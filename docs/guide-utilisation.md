# Guide d'utilisation — parcours monde → campagne → session (LLM factice)

Ce guide décrit le seul parcours **vérifié de bout en bout** aujourd'hui : la démo scriptée de
rpg-gm-agents, pilotée et contrôlée par un test e2e de rpg-platform. Il ne couvre **pas** la pile
Docker, le hub, le codex ni la table en réseau (voir « Limites »). Les sorties ci-dessous sont des
sorties réelles (Python 3.10.12, 2026-11-18). Aucune clé API, aucun Docker, aucun réseau applicatif.

## Ce que le parcours représente
| Étape | Dans la démo |
|---|---|
| Monde | `universe_ref: codex:universe/aria`, `edition_id: dnd5e-srd-5.2.1` (dans `docs/scenarios/demo-fake.json`) ; le monde est un **faux** en mémoire (`testing/world.py`) |
| Campagne | `campaign_ref` (le test impose `campaign/e2e-parcours`) portée par la `GameSession` de gm-agents ; pas de campagne hub |
| Session | 3 tours joués par un PJ (Elarion) : dialogue, attaque (2 jets + effet de dégâts proposé), question |
| MJ | LLM **factice** : réponses lues dans le champ `llm` du scénario |

## 1. Préparer les dépôts
```sh
git clone https://github.com/julienyvenat/rpg-gm-agents.git
git clone https://github.com/julienyvenat/rpg-platform.git
cd rpg-gm-agents
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
echo "1cba45d139ae7a4abb571dd66b20755260de1303f5260f0f0e3c799684e835b1  vendor/rpg_kit-0.1.1-py3-none-any.whl" | sha256sum -c -
.venv/bin/pip install --no-index --no-deps --force-reinstall vendor/rpg_kit-0.1.1-py3-none-any.whl
```
Sortie réelle du contrôle : `vendor/rpg_kit-0.1.1-py3-none-any.whl: OK`.

## 2. Jouer la démo à la main
```sh
.venv/bin/rpg-gm-agents play --fake docs/scenarios/demo-fake.json 2>/dev/null
```
(les journaux JSON du service vont sur stderr ; `2>/dev/null` les masque). Sortie réelle :
```
== Tour 1 : Je salue le tavernier et commande une bière.
  MJ : Le tavernier hoche la tête et pose une chope mousseuse devant Elarion.
== Tour 2 : Je tire à l'arc long sur le gobelin.
  dé  1d20+5 (attaque à l'arc) = 25
  dé  1d8+3 (dégâts de l'arc) = 5
  règle rules:equipment/longbow
  effect.proposed {"effect_id": "a0.e0", "kind": "damage", "target_kind": "npc", "target": "Gobelin", "params": {"amount": 5}, ... "applicable": false, ...}
  MJ : La flèche file et se plante dans l'épaule du gobelin, qui hurle.
== Tour 3 : Combien de PV me reste-t-il ?
  MJ : Il vous reste 20 PV sur 20.
```
`--json` donne la transcription structurée (événements `turn.started`, `intent`, `narration`, `roll`,
`rule.cited`, `effect.proposed`, `turn.completed`). L'effet est `applicable: false` : la démo ne
l'applique à aucune fiche.

## 3. Lancer le parcours automatisé (e2e)
```sh
cd ../rpg-platform
python3 scripts/e2e-parcours-jdr.py --gm-agents-dir ../rpg-gm-agents --python ../rpg-gm-agents/.venv/bin/python
```
Sortie réelle (code retour 0) :
```
OK parcours monde -> campagne -> session (LLM factice) : {"tours": 3, "sessions": 1, "jets": 2, "effets": 1}
```
Le script vérifie : 3 tours complets, une seule session, 2 jets et 1 effet de dégâts au tour 2.

## 4. Garde « pas de LLM factice en production »
```sh
GM_AGENTS_ENV=production python3 scripts/e2e-parcours-jdr.py --gm-agents-dir ../rpg-gm-agents --python ../rpg-gm-agents/.venv/bin/python
```
Sortie réelle (code retour 1) :
```
ECHEC refus : le LLM factice est interdit quand GM_AGENTS_ENV=production (GM_AGENTS_ENV='production')
```
La garde est *fail-closed* : toute valeur autre que `dev`/`test` (absente = `dev`) est refusée.
Côté service, `Settings.from_env()` avec `GM_AGENTS_ENV=production LLM_PROVIDER=fake` lève bien
`ConfigError: The fake provider is forbidden in production` (vérifié). **Attention** : la commande
`rpg-gm-agents play --fake` seule, elle, **ne refuse pas** la production (constaté : elle joue les 3
tours avec `GM_AGENTS_ENV=production`) ; c'est pourquoi la garde est dupliquée dans le script.

## 5. Tests
```sh
cd rpg-platform
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pip install --no-index --no-deps ../rpg-gm-agents/vendor/rpg_kit-0.1.1-py3-none-any.whl   # requis par tests/test_identity.py
RPG_GM_AGENTS_DIR=$PWD/../rpg-gm-agents RPG_GM_AGENTS_PYTHON=$PWD/../rpg-gm-agents/.venv/bin/python \
  .venv/bin/python -m pytest tests -v
```
Résultat réel : `15 passed in 5.12s` (13 tests e2e/garde + 2 tests d'identité existants).
Sans `RPG_GM_AGENTS_DIR`/`RPG_GM_AGENTS_PYTHON`, 3 tests sont ignorés (raison affichée) : `10 passed, 3 skipped`.
Sans `rpg_kit`, `tests/test_identity.py` échoue à la collecte (`ModuleNotFoundError: No module named 'rpg_kit'`) :
problème préexistant, `requirements-dev.txt` ne le déclare pas.

## Limites
- LLM factice : les réponses sont scriptées, la qualité d'un vrai MJ n'est pas évaluée ; aucun MJ réel avec clé.
- Monde, règles et personnages sont des faux en mémoire : ni hub, ni codex, ni rules, ni characters, ni table, ni HTTP/SSE/WebSocket.
- « Campagne » = champ `campaign_ref` d'une session gm-agents, pas une campagne hub.
- Docker absent de l'atelier : pile compose non lancée.
- Le jet de dés (25, 5) n'est pas asserté en valeur par le test.
