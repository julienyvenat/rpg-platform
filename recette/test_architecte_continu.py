"""Recette « architecte et préparation en continu » (YVE-523, CDC Identité visuelle et sonore des PNJ ID-9, CDC Direction
artistique par univers DAU-9) : sans aucune commande manuelle, les deux processus de production (`rpg-gm-agents identities
--watch`, `rpg-gm-agents prepare --watch`, ceux de compose.yaml) vident la file des tâches du codex.

Tous les services sont réels (support/stack.py) ; le modèle de langue et les fichiers générés sont factices.
"""
import json
import time
from pathlib import Path

import pytest

from support.stack import Stack, missing_reason

HERE = Path(__file__).parent
SOUNDS = json.loads((HERE / "phare-des-brumes.json").read_text(encoding="utf-8"))["sounds"]
EDITION = "dnd5e-srd-5.2.1"
SLUG = "relais-du-sel"
U = "universe/" + SLUG
NPC = "npc/maitre-ondine"


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("architecte-continu"), SOUNDS).start()
    try:
        yield value
    finally:
        value.stop()


def codex(stack, method, path, **kw):
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", stack.user_token("admin", "codex"), **kw)


def test_la_file_se_vide_sans_commande_manuelle(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": U, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        "name": {"fr": "Le relais du sel", "en": "The Salt Relay"}, "description": {"fr": "Fantasy maritime.", "en": "Maritime fantasy."}})
    for entity in (
        {"id": "location/quai", "type": "location", "name": {"fr": "Le quai", "en": None}, "data": {}},
        {"id": NPC, "type": "npc", "name": {"fr": "Maîtresse Ondine", "en": None}, "data": {},
         "body": {"fr": "Capitaine du port, méfiante.", "en": None}},
        {"id": "scenario/le-sel-vole", "type": "scenario", "name": {"fr": "Le sel volé", "en": None}, "data": {}},
        {"id": "act/l-enquete", "type": "act", "name": {"fr": "L'enquête", "en": None},
         "data": {"scenario_id": "scenario/le-sel-vole", "position": 0}},
        {"id": "scene/le-quai", "type": "scene", "name": {"fr": "Le quai", "en": None},
         "data": {"act_id": "act/l-enquete", "position": 0, "location_id": "location/quai", "npc_ids": [NPC]}}):
        codex(stack, "POST", "/entities", json={"universe_id": U, "visibility": "gm", **entity})
    before = codex(stack, "GET", "/tasks").json()["items"]
    assert before and not all(task["state"] == "ready" for task in before), before  # rien n'a encore tourné
    stack.start_watchers()
    tasks = before
    for _ in range(120):  # aucune autre commande : seuls les deux processus --watch travaillent
        tasks = codex(stack, "GET", "/tasks").json()["items"]
        if all(task["state"] == "ready" for task in tasks):
            break
        time.sleep(2)
    states = {(task["kind"], task.get("target_id")): task["state"] for task in tasks}
    assert all(value == "ready" for value in states.values()), (states, stack.log_tail("identities-watch"))
    kinds = {kind for kind, _ in states}
    assert {"npc_portrait", "npc_voice", "scene_preparation"} <= kinds, kinds
    for name in ("identities-watch", "prepare-watch"):
        assert stack.procs[name].poll() is None, stack.log_tail(name)  # toujours en vie : redémarrés par compose sinon
    identity = codex(stack, "GET", "/identities/npc/maitre-ondine").json()
    assert identity["portrait"]["candidates"], identity  # portraits candidats proposés
    if "art_direction" in kinds:  # lot 2 du CDC Direction artistique (YVE-252)
        assert codex(stack, "GET", "/art-direction").json()["state"] == "proposed"
