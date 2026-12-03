"""Recette du lot 0 de la page santé (CDC « Page santé de la plateforme » v1.0, §13 et critère 2 du §14).

Une action de la joueuse envoyée sur le WebSocket de la table est retrouvée de bout en bout par son identifiant de
requête : commande WebSocket de la table, appels REST de la table au hub, tour du MJ IA (REST) puis outils MCP des
services appelés pendant ce tour. Aucun journal ne contient le mot de passe des comptes, un jeton ni le texte de la
joueuse. Tous les services sont réels (support/stack.py) ; seul le modèle de langue est factice.
"""
import json
import re
import time
from uuid import uuid4

import pytest

from support.screen import Listener
from support.stack import SERVICES, Stack, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, UNIVERSE, codex, creator, hub, prepare_until_ready, state, table

PASSWORD = "A-private-long-password"  # mot de passe des comptes du hub de recette (support/hub.py)
SECRET_TEXT = "SENTINELLE-texte-de-la-joueuse"


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("sante"), DATA["sounds"]).start()
    try:
        yield value
    finally:
        value.stop()


def lines(stack, name):
    """Lignes JSON du journal d'un service (les lignes texte d'outils hors service sont ignorées)."""
    rows = []
    for raw in stack.logs[name].read_text(errors="replace").splitlines():
        try:
            rows.append(json.loads(raw))
        except ValueError:
            continue
    return rows


def test_une_action_de_la_table_est_retrouvee_de_bout_en_bout_par_son_identifiant(stack):
    stack.api("codex", "POST", "/api/v1/universes", creator(stack), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", "data": {}, **entity})
    prepare_until_ready(stack)
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    session = lobby["session_id"].removeprefix("session/")
    state.update(session=session)
    stack.refresh_membership_tokens()
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    character = hub(stack, "alice", "PUT", f"/api/v1/games/{session}/seat", json={"pregen": "magicien-humain"}).json()["character_ref"]
    assert hub(stack, "admin", "POST", f"/api/v1/games/{session}/start").json()["state"] == "running"

    screen = Listener(stack, "alice", session)
    try:
        time.sleep(0.5)
        mark, rid = screen.mark(), str(uuid4())
        screen.ws.send(json.dumps({"v": 1, "type": "action.submit", "request_id": rid, "payload": {
            "operation_id": str(uuid4()), "character_ref": character, "text": "Je salue Yann. " + SECRET_TEXT, "lang": "fr"}}))
        ack = screen.wait(mark, "ack", where=lambda event: event["request_id"] == rid)[1]["payload"]
        screen.wait(mark, "agent.narration", timeout=120)
    finally:
        screen.close()
    end = time.monotonic() + 60
    while (action := table(stack, "alice", "GET", "/actions/" + ack["action_id"].removeprefix("action/")).json())["status"] \
            not in ("completed", "failed", "cancelled") and time.monotonic() < end:
        time.sleep(0.2)
    assert action["status"] == "completed", action
    time.sleep(1)  # dernières lignes écrites

    traced = {name: [row for row in lines(stack, name) if row.get("request_id") == rid] for name in SERVICES}
    print("\nrecette santé : lignes portant l'identifiant", {name: len(rows) for name, rows in traced.items()})
    # 1. WebSocket : la commande de la joueuse, avec la partie et la joueuse.
    command = next(row for row in traced["table"] if row["event"] == "ws.command")
    assert command["type"] == "action.submit" and command["status"] == "ok"
    assert command["session_id"] == session and command["user_id"] == stack.hub["alice"]
    # 2. REST : la table interroge le hub sous le même identifiant.
    assert any(row["event"] == "http_request" for row in traced["hub"])
    # 3. Le tour du MJ IA (REST de la table vers gm-agents) et ses appels d'outils MCP.
    assert any(row["event"] == "http.request" for row in traced["gm-agents"])
    assert all(row.get("session_id") for row in traced["gm-agents"])  # le tour garde sa partie jusque dans ses outils
    called = {name for name in ("rules", "characters", "codex", "media", "table", "hub")
              if any(row["event"] in ("mcp_tool", "mcp.tool") or row.get("route") == "/mcp" for row in traced[name])}
    assert called, "aucun appel MCP du tour ne porte l'identifiant de l'action"
    # Toutes les lignes des services sont structurées (champs communs) ; aucun secret ni texte de la joueuse.
    for name in SERVICES:
        for row in traced[name]:
            assert {"timestamp", "level", "service", "event", "message"} <= set(row), (name, row)
        text = stack.logs[name].read_text(errors="replace")
        assert PASSWORD not in text and SECRET_TEXT not in text, name
        assert not re.search(r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.", text), name  # aucun jeton JWT
