"""Recette de la mémoire de campagne (CDC « Mémoire de campagne » v1.0, lot 6, §13 et §14 critères 1 à 5).

Deux séances de « Le Phare des Brumes » avec le MJ IA, sur la vraie pile (support/stack.py) : seuls le modèle
(fournisseur factice réactif) et les octets des voix et images sont factices. Séance 1 : la joueuse traverse jusqu'au
phare sans passer par le quai, se demande qui paie Corentin, promet à Maëlle de rallumer la lanterne ; le roi Gradlon
est tué. Entre les deux séances, la mémoire se remplit seule et prépare la suite. Séance 2 : même campagne, le résumé
est lu d'office, la scène ratée est prête. Les tests se suivent : chacun reprend l'état laissé par le précédent.
"""
import json
import time
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import Stack, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, SLUG, UNIVERSE

# Rattrapage de la mémoire toutes les 10 s (minimum) ; passages en fin de scène et de séance seulement.
ENV = {"gm-agents": {"GM_AGENTS_MEMORY_SWEEP_S": "10", "GM_AGENTS_MEMORY_BATCH_CHARS": "0"}}
KING = {"id": "npc/roi-gradlon", "type": "npc", "name": {"fr": "Gradlon, roi d'Ys", "en": None},
        "body": {"fr": "Le vieux roi règne sur la baie depuis sa ville engloutie.", "en": None}}
# Ce que seul le MJ sait : le corps des PNJ (visibilité MJ) et ce que le MJ écrit dans la mémoire.
SECRETS = ("Il paie pour que le phare reste éteint", "elle cache la clé de la lanterne", "tué d'un carreau d'arbalète")
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("memoire"), DATA["sounds"], env=ENV).start()
    try:
        yield value
    finally:
        for screen in (state.get("screen"), state.get("gm_screen")):
            if screen is not None:
                screen.close()
        value.stop()


def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def codex(stack, method, path, user="admin", **kw):
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", stack.user_token(user, "codex"), **kw)


def table(stack, user, method, path, session=None, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{session or state['session']}{path}",
                     stack.user_token(user, "table"), **kw)


def gm_agents(stack, method, path, **kw):
    return stack.api("gm-agents", method, path, stack.user_token("admin", "gm-agents"), **kw)


def campaign_uuid():
    return state["campaign"].removeprefix("campaign/")


def entries(stack):
    """Mémoire complète de la campagne, vue du MJ."""
    return hub(stack, "admin", "GET", f"/api/v1/campaigns/{campaign_uuid()}/memory", params={"limit": 200}).json()["items"]


def by_key(items, key):
    return next((item for item in items if item["key"] == key), None)


def about(items, kind, subject):
    return next((item for item in items if item["kind"] == kind and item["subject_ref"] == subject), None)


def mcp(stack, user, name, arguments):
    response = httpx.post(stack.urls["hub"] + "/mcp", timeout=30, trust_env=False, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        headers={"Authorization": "Bearer " + stack.user_token(user, "hub"), "Accept": "application/json, text/event-stream"})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def progress(stack):
    return {item["owner_id"]: item for item in codex(stack, "GET", "/preparation/progress",
                                                     params={"scenario_id": SCENARIO}).json()["scenes"]}


def strings(value):
    """Chaînes décodées d'un événement (jamais comparées sur un JSON échappé)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def assert_no_leak(stack, screen):
    """Rien de la mémoire ni aucun secret du MJ n'est arrivé à l'écran de la joueuse (WebSocket de la table)."""
    seen = [text for _, event in screen.events for text in strings(event)]
    assert seen
    for item in entries(stack):  # pistes et promesses citent la joueuse elle-même : seul le reste est vérifié
        if item["kind"] not in ("lead", "promise"):
            assert not any(item["text"] in text for text in seen), item["key"] or item["title"]
    for secret in SECRETS:
        assert not any(secret in text for text in seen), secret


def prepared(stack, owner):
    return codex(stack, "GET", "/prepared", params={"owner_id": owner, "limit": 200}).json()["items"]


def act(stack, text):
    """Action de la joueuse ; rend l'action une fois le tour du MJ IA terminé."""
    action = table(stack, "alice", "POST", "/actions", json={
        "operation_id": str(uuid4()), "character_ref": state["character"], "text": text, "lang": "fr"}, expect=(202,)).json()
    end = time.monotonic() + 120
    while time.monotonic() < end:
        value = table(stack, "alice", "GET", "/actions/" + action["action_id"].removeprefix("action/")).json()
        if value["status"] in ("completed", "failed", "cancelled"):
            assert value["status"] == "completed", value
            return value
        time.sleep(0.1)
    pytest.fail("tour du MJ IA inachevé")


def close_session(stack, session):
    """L'hôte termine la séance dans le hub ; rien d'autre (la mémoire suit seule, MC-4)."""
    gm_id = gm_agents(stack, "GET", f"/api/v1/table-sessions/{session}").json()["id"]  # lu tant qu'elle tourne
    state.setdefault("gm_ids", {})[session] = gm_id.removeprefix("session/")
    current = hub(stack, "admin", "GET", f"/api/v1/sessions/{session}/context").json()["session"]
    hub(stack, "admin", "PATCH", f"/api/v1/sessions/{session}", json={
        "expected_version": current["version"], "state": "closed"})


def wait_final_pass(stack, session, timeout=150):
    """Attend la fin du passage de fin de séance (résumés, suggestions, préparation d'avance) relevé par gm-agents."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        status = gm_agents(stack, "GET", f"/api/v1/sessions/{state['gm_ids'][session]}/memory").json()
        prep = status.get("next_session_preparation") or {}
        if status.get("final_done") and prep and prep["done"]:
            return status
        time.sleep(1)
    pytest.fail("passage de fin de séance inachevé : " + json.dumps(status, ensure_ascii=False)[:1500]
                + "\n" + stack.log_tail("gm-agents"))


# ---------------------------------------------------------------- séance 1
def test_seance_1_jouee_avec_le_mj_ia(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"] + [KING]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", "data": {}, **entity})
    # Aucun passage de l'agent de préparation : seule la mémoire déclenchera la préparation de la séance 2 (MC-18).
    assert {owner: item["state"] for owner, item in progress(stack).items()} == {
        "scene/le-quai": "todo", "scene/le-phare": "todo"}
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    state.update(session=lobby["session_id"].removeprefix("session/"), campaign=lobby["campaign_id"])
    state["first"] = state["session"]
    stack.refresh_membership_tokens()
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    seat = hub(stack, "alice", "PUT", f"/api/v1/games/{state['session']}/seat", json={"pregen": "magicien-humain"}).json()
    state["character"] = seat["character_ref"]
    started = hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/start").json()
    assert started["table"]["ai_gm"] == "connected", started["table"]
    state["screen"] = Listener(stack, "alice", state["session"])
    # Le groupe traverse droit vers le phare : le quai, prévu avant, est dépassé sans y être allé.
    act(stack, "Merci Yann le passeur, mon ami, de nous faire traverser jusqu'au Phare des Brumes.")
    act(stack, "Je me demande qui paie Corentin le contrebandier pour garder la lanterne éteinte.")
    act(stack, "Je promets à Maëlle, gardienne du phare, de rallumer la lanterne avant l'aube.")
    # Le roi est tué en jeu : le MJ l'inscrit dans la version de l'univers de SA campagne (Studio, MC-13).
    king = codex(stack, "GET", "/entities/npc/roi-gradlon", params={"campaign_ref": state["campaign"]}).json()
    codex(stack, "PATCH", "/entities/npc/roi-gradlon", params={"campaign_ref": state["campaign"]}, json={
        "expected_revision": king["revision"], "tags": ["dead"],
        "body": {"fr": "Le roi Gradlon a été tué d'un carreau d'arbalète sur la jetée.", "en": None}})
    hub(stack, "admin", "POST", f"/api/v1/campaigns/{campaign_uuid()}/memory", json={
        "kind": "fact", "title": "Mort du roi Gradlon", "text": "Le roi Gradlon a été tué d'un carreau d'arbalète sur la jetée.",
        "subject_ref": "codex:npc/roi-gradlon", "lang": "fr"})
    close_session(stack, state["session"])


# ---------------------------------------------------------------- critère 1
def test_1_apres_la_seance_la_memoire_est_remplie_sans_action_du_mj(stack):
    status = wait_final_pass(stack, state["first"])
    items = entries(stack)
    first = "session/" + state["first"]
    ai = [item for item in items if item["source"] == "ai"]
    assert ai and all(item["session_ref"] == first for item in ai)  # séance d'origine de chaque entrée (MC-2)
    npcs = {item["subject_ref"]: item for item in ai if item["kind"] == "npc"}
    assert {"codex:npc/yann-le-passeur", "codex:npc/maelle-la-gardienne"} <= set(npcs)  # PNJ prévus par les scènes
    assert npcs["codex:npc/yann-le-passeur"]["attitude"] == "friendly"
    visited = {item["subject_ref"] for item in ai if item["kind"] == "place_visited"}
    assert "codex:location/phare-des-brumes" in visited and "codex:location/quai-des-brumes" not in visited
    missed = about(ai, "place_missed", "codex:location/quai-des-brumes")
    assert missed and missed["status"] == "open"  # prévu avant le phare, jamais visité
    leads = [item for item in ai if item["kind"] == "lead" and item["status"] == "open"]
    assert any("Corentin" in item["text"] for item in leads)
    assert any(item["kind"] == "promise" and "Maëlle" in item["text"] for item in ai)
    assert by_key(items, f"ai/summary/session-{state['first']}")["kind"] == "summary"  # résumé MJ de la séance
    print("\nrecette : mémoire après la séance 1 :", sorted({item["kind"] for item in ai}), "; relevé", status.get("counts"))
    state["yann"] = npcs["codex:npc/yann-le-passeur"]


# ---------------------------------------------------------------- critère 5
def test_5_entre_deux_seances_le_mj_recoit_pistes_et_lieux_rates_et_la_suite_est_preparee(stack):
    items = entries(stack)
    ideas = by_key(items, f"ai/summary/next-session-{state['first']}")
    assert ideas and ideas["kind"] == "summary" and ideas["source"] == "ai"
    assert "Quai des Brumes" in ideas["text"] and "Corentin" in ideas["text"]  # le lieu raté et la piste ouverte
    assert "Un PNJ ramène" in ideas["text"]  # chacun avec une proposition de l'IA pour le remettre en jeu (MC-17)
    # La préparation d'avance a pris la scène du lieu raté, et elle seule (MC-18) : rien du phare, déjà joué.
    quai, phare = prepared(stack, "scene/le-quai"), prepared(stack, "scene/le-phare")
    assert {item["kind"] for item in quai} >= {"narration", "image", "music", "npc_line"} and not phare
    # Le contenu préparé reste celui de l'univers de base : rien de la campagne n'y entre (mémoire = quoi préparer).
    text = json.dumps(quai, ensure_ascii=False)
    assert "Gradlon" not in text and "Corentin" not in text and "Pistes pour la prochaine séance" not in text
    # Ses voix et images en cours sont rattachées par la file de préparation, comme `prepare --watch` en production.
    for _ in range(12):
        stack.prepare()
        scene = progress(stack)["scene/le-quai"]
        if scene["state"] == "ready" and not scene["pending"]:
            break
        time.sleep(1)
    assert scene["state"] == "ready", scene
    state["ideas"] = ideas


# ---------------------------------------------------------------- §13 par rôle
def test_la_memoire_complete_n_est_jamais_exposee_a_la_joueuse(stack):
    cid, entry = campaign_uuid(), state["ideas"]["id"].removeprefix("memory/")
    for path in (f"/api/v1/campaigns/{cid}/memory", f"/api/v1/campaigns/{cid}/memory/overview", f"/api/v1/memory/{entry}"):
        assert "Corentin" in hub(stack, "admin", "GET", path).text, path  # le MJ, lui, lit bien cette route
        response = hub(stack, "alice", "GET", path, expect=None)
        assert response.status_code == 404 and "Corentin" not in response.text, path
    for name, args in (("search_memory", {"ident": cid}), ("get_memory_overview", {"ident": cid}),
                       ("get_memory_entry", {"ident": entry})):
        assert not mcp(stack, "admin", name, args)["isError"], name  # même outil, même argument : servi au MJ
        result = mcp(stack, "alice", name, args)
        assert result["isError"] and result["structuredContent"]["error"]["code"] == "not_found", name
    assert_no_leak(stack, state["screen"])  # séance 1 ; la séance 2 est vérifiée à sa fin


# ---------------------------------------------------------------- critère 4
def test_4_le_roi_n_est_mort_que_dans_la_version_de_la_campagne(stack):
    def tags(campaign=None):
        params = {"campaign_ref": campaign} if campaign else {}
        return codex(stack, "GET", "/entities/npc/roi-gradlon", params=params).json()["tags"]

    assert tags(state["campaign"]) == ["dead"]
    assert "dead" not in tags()  # l'univers de base n'a pas bougé (MC-14)
    # Nouvelles campagnes (§13) : depuis la base, rien de la campagne précédente ; depuis sa version, tout.
    fresh = {}
    for version in ("base", state["campaign"]):
        game = hub(stack, "admin", "POST", "/api/v1/games", json={
            "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
            "universe_version": version, "lang": "fr"}).json()
        fresh[version] = game["campaign_id"]
    stack.refresh_membership_tokens()
    assert "dead" not in tags(fresh["base"])
    assert tags(fresh[state["campaign"]]) == ["dead"]
    # La créatrice remonte la mort dans la base : alors seulement, la base change.
    changes = codex(stack, "GET", "/version/changes", params={"campaign_ref": state["campaign"]}).json()["items"]
    assert ("npc/roi-gradlon", "modified") in {(item["resource_id"], item["change"]) for item in changes}
    promoted = codex(stack, "POST", "/version/promote", params={"campaign_ref": state["campaign"]},
                     json={"resource_ids": ["npc/roi-gradlon"]}).json()
    assert promoted["promoted"] == ["npc/roi-gradlon"] and tags() == ["dead"]


# ---------------------------------------------------------------- critère 3 (correction du MJ)
def test_3_le_mj_corrige_une_entree(stack):
    yann = state["yann"]
    fixed = hub(stack, "admin", "PATCH", f"/api/v1/memory/{yann['id'].removeprefix('memory/')}", json={
        "expected_version": yann["version"], "attitude": "hostile", "text": "Yann se méfie du groupe depuis la traversée."}).json()
    assert fixed["gm_corrected"] and fixed["attitude"] == "hostile"
    state["yann"] = fixed


# ---------------------------------------------------------------- séance 2
def test_seance_2_de_la_meme_campagne(stack):
    planned = hub(stack, "admin", "POST", f"/api/v1/campaigns/{campaign_uuid()}/sessions", json={
        "names": {"fr": "Le Phare des Brumes, séance 2", "en": None}, "scheduled_at": "2026-12-08T19:00:00+01:00"}).json()
    session = planned["id"].removeprefix("session/")
    version = planned["version"]
    for step in ("open", "running"):
        version = hub(stack, "admin", "PATCH", f"/api/v1/sessions/{session}", json={
            "expected_version": version, "state": step}).json()["version"]
    state["session"] = session
    hub(stack, "alice", "PUT", f"/api/v1/sessions/{session}/presence", json={"character_ref": state["character"]})
    hub(stack, "admin", "PUT", f"/api/v1/sessions/{session}/presence", json={})
    before = stack.command("gm-agents", op="prompted", text="PREVIOUSLY IN THE CAMPAIGN")["count"]
    assert before == 0  # la séance 1 n'avait aucun résumé à reprendre
    ready = table(stack, "admin", "POST", "/prepare", json={"operation_id": str(uuid4()), "lang": "fr"}).json()
    assert ready["ai_gm"] == "connected", ready
    state["screen"].close()
    state["screen"] = Listener(stack, "alice", session)


# ---------------------------------------------------------------- critère 2
def test_2_le_resume_joueurs_est_lu_d_office_sans_secret_puis_consultable(stack):
    screen = state["screen"]
    _, event = screen.wait(0, "recap.published", timeout=30)
    recap = event["payload"]
    text = recap["text"]
    assert recap["lang"] == "fr" and 0 < len(text) <= 600  # court (§14, critère 2)
    for secret in SECRETS:  # sans secret du MJ (MC-8)
        assert secret not in text
    gm_only = [item["text"] for item in entries(stack) if item["kind"] == "summary"]
    assert gm_only and all(item not in text for item in gm_only)
    # Ce que le modèle a reçu pour l'écrire : la séance 1 vue des joueurs, sans rien de ce que seul le MJ sait (MC-8).
    gm_view = stack.command("gm-agents", op="prompts", schema="MemoryObservations")["prompts"]
    assert any("Mort du roi Gradlon" in prompt for prompt in gm_view)  # le secret était bien à portée du service
    prompts = stack.command("gm-agents", op="prompts", schema="PlayerRecap")["prompts"]
    assert len(prompts) == 1 and "Phare des Brumes" in prompts[0]
    for secret in SECRETS + ("Mort du roi Gradlon", "Pistes pour la prochaine séance", "Résumé de la séance"):
        assert secret not in prompts[0], secret
    again = table(stack, "alice", "GET", "/recap").json()  # consultable ensuite par la joueuse
    assert again["text"] == text
    # Le MJ IA le reçoit aussi, comme ce que les joueurs ont entendu, dès le premier tour de la séance.
    act(stack, "Je regarde la brume qui monte sur la baie.")
    assert stack.command("gm-agents", op="prompted", text="PREVIOUSLY IN THE CAMPAIGN")["count"] >= 1
    assert stack.command("gm-agents", op="prompted", text=text[:80])["count"] >= 1  # ce résumé-là, celui entendu
    print("\nrecette : résumé lu en début de séance 2 :", text)


# ---------------------------------------------------------------- critère 5 (suite) et critère 3
def test_la_scene_preparee_d_avance_se_joue_et_la_correction_du_mj_survit(stack):
    # La table garde une minute le catalogue de la campagne, lu par la séance 1 : entre deux vraies séances, il a expiré.
    end = time.monotonic() + 75
    while True:
        scenes = table(stack, "admin", "GET", "/scenes").json()
        assert scenes["scenario_id"] == SCENARIO  # la séance 2 garde le scénario de la partie
        if dict((scene["id"], scene["state"]) for scene in scenes["scenes"])["scene/le-quai"] == "ready":
            break
        assert time.monotonic() < end, scenes
        time.sleep(2)
    screen, calls = state["screen"], stack.command("gm-agents", op="calls")["llm"]
    mark = screen.mark()
    table(stack, "admin", "POST", "/scenes/le-quai/launch", json={"operation_id": str(uuid4()), "lang": "fr"})
    screen.wait(mark, "narration.published")
    assert stack.command("gm-agents", op="calls")["llm"] == calls  # préparée d'avance : aucun appel au modèle
    act(stack, "Merci Yann le passeur, sur le Quai des Brumes nous voilà enfin.")
    close_session(stack, state["session"])
    wait_final_pass(stack, state["session"])
    items = entries(stack)
    yann = by_key(items, state["yann"]["key"])
    assert yann["gm_corrected"] and yann["attitude"] == "hostile"  # jamais réécrite par l'IA (MC-6)
    assert yann["text"] == "Yann se méfie du groupe depuis la traversée."
    assert (yann["ai_pending"] or {}).get("attitude") == "friendly"  # ce que l'IA aurait écrit, laissé au MJ
    quai = about(items, "place_missed", "codex:location/quai-des-brumes")
    assert quai["status"] == "closed"  # le lieu raté a été remis en jeu
    assert by_key(items, f"ai/summary/next-session-{state['session']}")  # et de nouvelles pistes pour la séance 3
    assert_no_leak(stack, state["screen"])  # la séance 2 entière : résumé lu, scène préparée, mémoire chargée
