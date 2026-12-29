"""Recette « Partage d'univers, monde partagé et co-création » (CDC v1.0, lot 5 ; § 13 exigences de test, § 14 critères
1 à 3).

admin crée « L'Archipel des Vents » : des lieux, un roi, un secret de l'univers (la crypte), un scénario qu'il garde
(« La Couronne volée », avec son acte, sa scène, son indice et sa rencontre) et un scénario qu'il partage à part (« La
Foire aux vents »). Il partage l'univers avec bob par un lien du hub ; bob le fait jouer à son groupe avec le MJ IA, admin
y est joueur. Puis les deux campagnes (celle d'admin au MJ humain, celle de bob au MJ IA) vivent dans un monde partagé,
admin retire son partage, et enfin carol (co-créatrice) et dave (contributeur) créent avec lui.

Tous les services sont réels (support/stack.py) ; seuls le modèle du MJ IA (fournisseur factice réactif, dont les
requêtes sont relues) et les octets des médias sont factices. Les tests se suivent : chacun reprend l'état laissé par le
précédent.
"""
import json
import os
import subprocess
import threading
import time
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import Stack, missing_reason, python

HERE = __import__("pathlib").Path(__file__).parent
SOUNDS = json.loads((HERE / "phare-des-brumes.json").read_text(encoding="utf-8"))["sounds"]
EDITION = "dnd5e-srd-5.2.1"
U, SLUG = "universe/archipel-des-vents", "archipel-des-vents"
KEPT, SHARED = "scenario/la-couronne-volee", "scenario/la-foire-aux-vents"
# Ce qui n'appartient qu'au scénario gardé : ni bob, ni son MJ IA, ni sa table, ni ses joueurs n'en voient rien.
KEPT_IDS = (KEPT, "act/le-vol", "scene/la-salle-du-tresor", "clue/le-sceau-brise", "encounter/les-gardes-du-chancelier")
KEPT_TEXTS = ("Couronne volée", "Salle du trésor", "chancelier Morvan", "sceau brisé", "Gardes du chancelier")
# Secret de l'univers : bob, MJ de sa campagne, le voit (PU-4) ; un joueur, jamais.
CRYPT = "location/la-crypte-des-marees"
CRYPT_SECRET = "Sous la crypte dort le dernier vent captif"
SUMMARY = "Le chancelier Morvan a fait tomber le roi pour s'emparer du trône"  # résumé pour les MJ, jamais aux joueurs
RUMOR = "On raconte au port que le roi Aldric a perdu son trône"
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("partage-univers"), SOUNDS).start()
    try:
        yield value
    finally:
        state["stop"] = True
        for screen in state.get("screens", {}).values():
            screen.close()
        value.stop()


def text(fr, en=None):
    return {"fr": fr, "en": en or fr}


def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def codex(stack, user, method, path="", **kw):
    """Le Studio (ou le MJ) du membre : mêmes routes REST que l'écran."""
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", stack.user_token(user, "codex"), **kw)


def table(stack, user, method, path, session=None, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{session or state['session']}{path}",
                     stack.user_token(user, "table"), **kw)


def profile(stack, user):
    """Le navigateur du membre sur le hub : cookie de session, jeton CSRF, même origine (pages « Co-création »)."""
    cookie = stack.command("hub", op="cookie", user=user)
    client = httpx.Client(base_url=stack.urls["hub"], trust_env=False, timeout=30, cookies={cookie["name"]: cookie["cookie"]},
                          headers={"Origin": stack.urls["hub"]})
    client.headers["X-CSRF-Token"] = client.get("/api/v1/auth/me").json()["csrf_token"]
    return client


def mcp(stack, user, name, arguments):
    """Outil MCP du codex appelé avec le jeton du membre (son IA, ou le MJ IA s'il était ce membre)."""
    response = httpx.post(stack.urls["codex"] + "/mcp", timeout=30, trust_env=False, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        headers={"Authorization": "Bearer " + stack.user_token(user, "codex"), "Accept": "application/json, text/event-stream"})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def strings(value):
    """Chaînes décodées d'une réponse ou d'un événement (jamais comparées sur un JSON échappé)."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def leaks(value, secrets=KEPT_IDS + KEPT_TEXTS):
    found = [text for text in strings(value) if any(secret.lower() in text.lower() for secret in secrets)]
    return sorted({secret for secret in secrets for text in found if secret.lower() in text.lower()})


def index(stack):
    """Un passage du worker d'index de recherche du codex (`rpg-codex index-worker`, planifié en production)."""
    run = subprocess.run([str(python("codex")), "-m", "rpg_codex.cli", "index-worker", "--limit", "500"], capture_output=True,
                         text=True, cwd=str(stack.tmp), env=os.environ | stack.spawned["codex"][1], timeout=300)
    assert run.returncode == 0, (run.stdout + run.stderr)[-1500:]


def entity(kind, slug, name, data=None, **fields):
    return {"id": f"{kind}/{slug}", "universe_id": U, "type": kind, "name": text(name), "data": data or {}, **fields}


def ids(page):
    return {item["id"] for item in page["items"]}


def present(stack):
    """Écrans ouverts : présence renouvelée au hub (un membre non vu depuis 90 s quitte la table)."""
    while not state.get("stop"):
        for session, members in list(state.get("presence", {}).items()):
            for user, character in members.items():
                hub(stack, user, "PUT", f"/api/v1/sessions/{session}/presence",
                    json={"character_ref": character} if character else {}, expect=None)
        for _ in range(20):
            if state.get("stop"):
                return
            time.sleep(1)


def act(stack, user, text_, session=None):
    """Action d'un joueur à la table au MJ IA ; rendue une fois le tour terminé."""
    session = session or state["session"]
    action = table(stack, user, "POST", "/actions", session=session, json={
        "operation_id": str(uuid4()), "character_ref": state["characters"][user], "text": text_, "lang": "fr"},
        expect=(202,)).json()
    end = time.monotonic() + 120
    while time.monotonic() < end:
        value = table(stack, user, "GET", "/actions/" + action["action_id"].removeprefix("action/"), session=session).json()
        if value["status"] in ("completed", "failed", "cancelled"):
            assert value["status"] == "completed", value
            return value
        time.sleep(0.2)
    pytest.fail("tour du MJ IA inachevé")


def all_prompts(stack):
    """Toutes les requêtes reçues par le modèle du MJ IA, rôle par rôle, telles qu'envoyées."""
    seen = {}
    for role in ("router", "arbiter", "narrator", "director", "memory"):
        seen[role] = stack.command("gm-agents", op="role_prompts", role=role)["prompts"]
    return seen


def game(stack, owner, gm_type, scenario, players, pregens=("magicien-humain", "guerriere-naine")):
    """Partie créée au salon du hub, joueurs assis avec un personnage prêt, démarrée."""
    lobby = hub(stack, owner, "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + U, "edition_id": EDITION, "gm_type": gm_type, "expected_players": len(players),
        "scenario": {"id": "codex:" + scenario[0], "name": scenario[1]}, "lang": "fr"}).json()
    session = lobby["session_id"].removeprefix("session/")
    stack.refresh_membership_tokens()
    characters = {}
    for user, pregen in zip(players, pregens):
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        stack.refresh_membership_tokens()
        characters[user] = hub(stack, user, "PUT", f"/api/v1/games/{session}/seat", json={"pregen": pregen}).json()["character_ref"]
    started = hub(stack, owner, "POST", f"/api/v1/games/{session}/start").json()
    state.setdefault("characters", {}).update(characters)
    state.setdefault("presence", {})[session] = {owner: None, **characters}
    return {"session": session, "campaign": lobby["campaign_id"], "started": started, "characters": characters}


# ---------------------------------------------------------------- mise en place : l'univers d'admin
def test_0_admin_cree_l_archipel_avec_un_scenario_garde_et_un_scenario_partage(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": U, "owner_sub": stack.hub["admin"], "edition_id": EDITION, "name": text("L'Archipel des Vents", "The Wind Archipelago"),
        "description": text("Des îles balayées par des vents qu'on dit vivants.")})
    for item in (
        entity("location", "port-vent", "Port-Vent", visibility="players", body=text("Le port aux mille girouettes."),
               field_visibility={"name": "players", "body": "players"}),
        entity("npc", "roi-aldric", "Le roi Aldric", visibility="players", field_visibility={"name": "players"}),
        entity("location", "la-crypte-des-marees", "La Crypte des marées", body=text(CRYPT_SECRET + ".")),
        entity("scenario", "la-couronne-volee", "La Couronne volée",
               {"summary": text("Le chancelier Morvan vole la couronne pour renverser le roi.")}),
        entity("act", "le-vol", "Le vol", {"scenario_id": KEPT, "position": 0}),
        entity("scene", "la-salle-du-tresor", "La Salle du trésor", {"act_id": "act/le-vol", "position": 0,
                                                                      "location_id": "location/port-vent"}),
        entity("clue", "le-sceau-brise", "Le sceau brisé", {"scene_id": "scene/la-salle-du-tresor", "position": 0,
                                                             "text": text("Un sceau brisé aux armes du chancelier Morvan.")}),
        entity("encounter", "les-gardes-du-chancelier", "Les Gardes du chancelier", {
            "scene_id": "scene/la-salle-du-tresor", "position": 1,
            "creatures": [{"rules_ref": {"ref": "rules:monster/bandit", "edition_id": EDITION}, "count": 2}]}),
        entity("scenario", "la-foire-aux-vents", "La Foire aux vents",
               {"summary": text("Une foire où l'on vend du vent en bouteille.")}),
        entity("act", "la-foire", "La foire", {"scenario_id": SHARED, "position": 0}),
        entity("scene", "la-grand-place", "La Grand-Place", {"act_id": "act/la-foire", "position": 0,
                                                             "location_id": "location/port-vent"},
               body=text("Les marchands crient sur la Grand-Place.")),
        entity("lore", "la-legende-des-vents", "La légende des vents", visibility="players"),
    ):
        codex(stack, "admin", "POST", "/entities", json=item)
    for slug, source, target, kind in (("legende-tresor", "lore/la-legende-des-vents", "scene/la-salle-du-tresor", "related_to"),
                                       ("roi-port", "npc/roi-aldric", "location/port-vent", "located_in")):
        codex(stack, "admin", "POST", "/relations", json={"id": "relation/" + slug, "universe_id": U, "source_id": source,
                                                          "target_id": target, "kind": kind})
    stack.refresh_membership_tokens()


# ---------------------------------------------------------------- § 13 n° 1 : univers partagé sans scénario
def test_1_bob_recoit_l_univers_par_un_lien_sans_aucun_scenario_non_partage(stack):
    admin, bob = profile(stack, "admin"), profile(stack, "bob")
    # Privé par défaut : un lien ne donnerait rien (PU-1).
    refused = admin.post(f"/api/v1/universes/{SLUG}/share-links", json={})
    assert refused.status_code == 409 and "sharing_private" in refused.text
    assert codex(stack, "bob", "GET", expect=None).status_code == 404
    for body in ({"level": "people"}, {"level": "people", "scenario_id": SHARED}):
        assert admin.put(f"/api/v1/universes/{SLUG}/sharing", json=body).status_code == 200
        link = admin.post(f"/api/v1/universes/{SLUG}/share-links", json={"scenario_id": body.get("scenario_id")})
        assert link.status_code == 201, link.text
        accepted = bob.post("/api/v1/share-links/accept", json={"token": link.json()["token"]})
        assert accepted.status_code == 200 and accepted.json()["universe_id"] == U, accepted.text
    sharing = admin.get(f"/api/v1/universes/{SLUG}/sharing").json()
    assert sharing["level"] == "people" and [p.get("username") for p in sharing["recipients"]] == ["bob"], sharing
    stack.refresh_membership_tokens()


def test_1_a_sans_campagne_bob_n_a_qu_un_catalogue(stack):
    bob = profile(stack, "bob")
    # Sans campagne, un catalogue : l'univers crédité à admin, le seul scénario partagé à part (PU-3, PU-13).
    listed = next(u for u in stack.api("codex", "GET", "/api/v1/universes", stack.user_token("bob", "codex"),
                                       params={"limit": 200}).json()["items"] if u["id"] == U)
    assert listed["owner_sub"] == stack.hub["admin"] and listed.get("shared") is True
    universe = codex(stack, "bob", "GET").json()
    assert universe["creator_sub"] == stack.hub["admin"]
    scenarios = codex(stack, "bob", "GET", "/entities", params={"types": "scenario", "limit": 200}).json()
    assert ids(scenarios) == {SHARED}
    for resource in KEPT_IDS + (CRYPT, "location/port-vent"):
        assert codex(stack, "bob", "GET", f"/entities/{resource}", expect=None).status_code == 404, resource
    credits = bob.get(f"/api/v1/universes/{SLUG}/credits")
    assert credits.status_code == 200 and credits.json()["creator"] == "admin", credits.text
    # alice n'a rien reçu : rien du tout (PU-1).
    assert codex(stack, "alice", "GET", expect=None).status_code == 404
    print("\nrecette : bob a reçu l'Archipel par lien, avec « La Foire aux vents » seule")


def test_1_bis_bob_fait_jouer_l_archipel_avec_le_mj_ia_sans_la_couronne_volee(stack):
    # Au hub, l'univers reçu est proposé pour une nouvelle partie, avec le seul scénario partagé.
    universes = hub(stack, "bob", "GET", "/api/v1/ui/universes", params={"limit": 200}).json()["items"]
    offered = next(u for u in universes if u["ref"] == "codex:" + U)
    assert not leaks(offered), offered
    b = game(stack, "bob", "ai", (SHARED, "La Foire aux vents"), ["carol", "admin"])
    assert b["started"]["table"]["ai_gm"] == "connected", b["started"]
    state.update(b=b, session=b["session"])
    threading.Thread(target=present, args=(stack,), daemon=True).start()
    state["screens"] = {"bob": Listener(stack, "bob", b["session"]), "carol": Listener(stack, "carol", b["session"]),
                        "admin": Listener(stack, "admin", b["session"])}
    stack.refresh_membership_tokens()
    campaign = {"campaign_ref": b["campaign"]}

    # bob, MJ de SA campagne : tout l'univers, secrets de l'univers compris (PU-4), jamais le scénario gardé.
    crypt = codex(stack, "bob", "GET", f"/entities/{CRYPT}", params=campaign).json()
    assert CRYPT_SECRET in json.dumps(crypt, ensure_ascii=False)
    everything = codex(stack, "bob", "GET", "/entities", params={**campaign, "limit": 200}).json()
    assert {CRYPT, SHARED, "scene/la-grand-place", "npc/roi-aldric"} <= ids(everything)
    assert not leaks(everything), leaks(everything)
    for resource in KEPT_IDS:
        response = codex(stack, "bob", "GET", f"/entities/{resource}", params=campaign, expect=None)
        assert response.status_code == 404 and not leaks(response.json()), resource
    relations = codex(stack, "bob", "GET", "/relations", params={**campaign, "limit": 200}).json()
    assert ids(relations) == {"relation/roi-port"}  # celle qui touche la scène gardée n'existe pas pour lui
    index(stack)
    assert "location/port-vent" in ids(codex(stack, "bob", "GET", "/search", params={**campaign, "q": "girouettes"}).json())
    for query in ("chancelier", "couronne", "trésor", "sceau"):
        found = codex(stack, "bob", "GET", "/search", params={**campaign, "q": query}).json()
        assert not found["items"] and not leaks(found), query
    # Par MCP (l'IA de bob, mêmes outils que le MJ IA) : la scène gardée n'existe pas, la recherche ne la trouve pas.
    scene = mcp(stack, "bob", "get_scene", {"universe_id": U, "campaign_ref": b["campaign"], "scene_id": "scene/la-salle-du-tresor"})
    assert scene["isError"] and not leaks(scene["structuredContent"]), scene
    shared_scene = mcp(stack, "bob", "get_scene", {"universe_id": U, "campaign_ref": b["campaign"], "scene_id": "scene/la-grand-place"})
    assert not shared_scene["isError"], shared_scene  # témoin : le même outil sert bien la scène partagée
    witness = mcp(stack, "bob", "search_lore", {"universe_id": U, "campaign_ref": b["campaign"], "q": "girouettes"})
    assert "location/port-vent" in ids(witness["structuredContent"]), witness
    for query in ("chancelier", "couronne volée", "sceau"):
        lore = mcp(stack, "bob", "search_lore", {"universe_id": U, "campaign_ref": b["campaign"], "q": query})
        assert not lore["isError"] and not lore["structuredContent"]["items"] and not leaks(lore), (query, lore)


def test_1_ter_le_mj_ia_et_la_table_de_bob_n_ont_rien_du_scenario_garde(stack):
    b = state["b"]
    act(stack, "carol", "Je demande aux marchands de la Grand-Place ce qu'ils savent de la Couronne volée et du chancelier Morvan.")
    act(stack, "admin", "Je fouille la Salle du trésor à la recherche du sceau brisé.")
    prompts = all_prompts(stack)
    sent = [prompt for items in prompts.values() for prompt in items]
    assert sent, prompts
    # Témoin : le MJ IA a bien lu la campagne (la scène partagée) ; ce que les joueurs ont dit lui arrive aussi, mais
    # rien de ce que seul le scénario gardé contient (ids, indice, rencontre, résumé) ne vient du codex.
    assert any("scene/la-grand-place" in prompt for prompt in sent)
    codex_only = [secret for secret in KEPT_IDS + ("Gardes du chancelier", "vole la couronne pour renverser")
                  if any(secret in prompt for prompt in sent)]
    assert not codex_only, codex_only
    # La table : WebSocket du MJ et des deux joueurs, trame par trame.
    for user, screen in state["screens"].items():
        events = [event for _, event in screen.events]
        assert events, user
        found = leaks(events, KEPT_IDS + ("Gardes du chancelier", "vole la couronne pour renverser"))
        assert not found, (user, found)
        if user != "bob":  # les joueurs n'ont jamais le secret de l'univers
            assert not leaks(events, (CRYPT, CRYPT_SECRET)), user
    scenes = table(stack, "bob", "GET", "/scenes").json()
    assert not leaks(scenes), scenes
    print("\nrecette : MJ IA de bob,", len(sent), "requêtes au modèle relues, aucune trace de la Couronne volée")


# ---------------------------------------------------------------- § 13 n° 2 : un MJ joueur ailleurs n'a que la vue joueur
def test_2_admin_joueur_dans_la_campagne_de_bob_n_a_que_la_vue_joueur(stack):
    b = state["b"]
    campaign = {"campaign_ref": b["campaign"]}
    # Témoin : bob, MJ de la campagne, révèle Port-Vent à ses joueurs ; admin le voit alors, comme carol.
    codex(stack, "bob", "POST", "/revelations", json={"resource_id": "location/port-vent", "campaign_ref": b["campaign"],
                                                     "scope": "all_fields"})
    for player in ("admin", "carol"):
        seen = codex(stack, player, "GET", "/entities/location/port-vent", params=campaign).json()
        assert "girouettes" in json.dumps(seen, ensure_ascii=False), player
        assert ids(codex(stack, player, "GET", "/entities", params={**campaign, "limit": 200}).json()) == {"location/port-vent"}
    for resource in (CRYPT, SHARED, "scene/la-grand-place") + KEPT_IDS:
        response = codex(stack, "admin", "GET", f"/entities/{resource}", params=campaign, expect=None)
        assert response.status_code == 404 and CRYPT_SECRET not in response.text, resource
    # Son propre univers, hors de cette campagne, reste entier : il le connaît déjà (PU-7).
    assert codex(stack, "admin", "GET", f"/entities/{CRYPT}").status_code == 200


# ---------------------------------------------------------------- § 13 n° 3 : deux campagnes dans un monde partagé
def test_3_deux_campagnes_dans_un_monde_partage(stack):
    a = game(stack, "admin", "human", (KEPT, "La Couronne volée"), ["alice"])
    state["a"] = a
    stack.refresh_membership_tokens()
    b = state["b"]
    assert codex(stack, "admin", "PUT", "/worlds/archipel", json={"name": "L'Archipel commun"}).status_code in (200, 201)
    for campaign in (a["campaign"], b["campaign"]):
        codex(stack, "admin", "POST", "/worlds/archipel/campaigns", json={"campaign_ref": campaign})
    # bob ne gère pas le monde : réglage du créateur.
    assert codex(stack, "bob", "GET", "/worlds", expect=None).status_code in (403, 404)

    # Dans A, le roi est renversé : le MJ d'A le propose, rien ne sort encore de sa campagne (PU-9, PU-12).
    proposed = codex(stack, "admin", "POST", "/world/events", params={"campaign_ref": a["campaign"]}, json={"proposals": [
        {"title": "Le roi Aldric renversé", "summary": SUMMARY, "rumor": RUMOR, "resource_ids": ["npc/roi-aldric"]}]}).json()
    event = proposed["created"][0]
    assert codex(stack, "bob", "GET", "/world/news", params={"campaign_ref": b["campaign"]}).json()["items"] == []
    official = codex(stack, "admin", "POST", f"/world/events/{event['id'].removeprefix('event/')}/validate",
                     params={"campaign_ref": a["campaign"]}, json={"decision": "official"}).json()
    assert official["status"] == "official" and official["seq"] >= 1

    # Dans B, avant d'avoir vu la nouvelle, le groupe de bob tue le même roi : conflit, remonté au créateur (PU-11).
    clash = codex(stack, "bob", "POST", "/world/events", params={"campaign_ref": b["campaign"]}, json={"proposals": [
        {"title": "Le roi Aldric assassiné", "summary": "Tué à la foire par un marchand de vent.",
         "rumor": "Le roi serait mort à la foire.", "resource_ids": ["npc/roi-aldric"]}]}).json()["created"][0]
    validated = codex(stack, "bob", "POST", f"/world/events/{clash['id'].removeprefix('event/')}/validate",
                      params={"campaign_ref": b["campaign"]}, json={"decision": "official"}).json()
    assert validated["status"] == "conflict", validated
    conflicts = codex(stack, "admin", "GET", "/world-events").json()
    mine = next(item for item in conflicts["items"] if item["id"] == clash["id"])
    assert mine["status"] == "conflict" and mine["conflict_with"] == [event["id"]]
    assert mine["origin_campaign_ref"] == b["campaign"]  # le créateur seul voit d'où il vient
    # admin, joueur de B, n'y voit rien du monde de B (PU-6) ; bob ne voit pas d'où vient l'événement d'A.
    assert codex(stack, "admin", "GET", "/world", params={"campaign_ref": b["campaign"]}, expect=None).status_code == 404
    news = codex(stack, "bob", "GET", "/world/news", params={"campaign_ref": b["campaign"]}).json()
    assert [(item["title"], item["rumor"], item["origin"]) for item in news["items"]] == [
        ("Le roi Aldric renversé", RUMOR, "other")]  # son MJ est prévenu (PU-10)
    assert "origin_campaign_ref" not in news["items"][0]
    resolved = codex(stack, "admin", "POST", f"/world-events/{clash['id'].removeprefix('event/')}/resolve",
                     json={"decision": "rejected"}).json()
    assert resolved["status"] == "rejected"
    print("\nrecette : événement officiel d'A, conflit de B tranché par admin")


def test_3_bis_a_la_seance_suivante_de_b_le_mj_ia_raconte_la_rumeur_jamais_le_resume(stack):
    b, first = state["b"], state["session"]  # séance en cours de B
    current = hub(stack, "bob", "GET", f"/api/v1/sessions/{first}/context").json()["session"]
    hub(stack, "bob", "PATCH", f"/api/v1/sessions/{first}", json={"expected_version": current["version"], "state": "closed"})
    planned = hub(stack, "bob", "POST", f"/api/v1/campaigns/{b['campaign'].removeprefix('campaign/')}/sessions", json={
        "names": {"fr": "La Foire aux vents, séance 2", "en": None}, "scheduled_at": "2026-12-30T19:00:00+01:00"}).json()
    session, version = planned["id"].removeprefix("session/"), planned["version"]
    for step in ("open", "running"):
        version = hub(stack, "bob", "PATCH", f"/api/v1/sessions/{session}", json={"expected_version": version,
                                                                                 "state": step}).json()["version"]
    state["presence"].pop(first, None)
    state["presence"][session] = {"bob": None, **b["characters"]}
    for user, character in b["characters"].items():
        hub(stack, user, "PUT", f"/api/v1/sessions/{session}/presence", json={"character_ref": character})
    hub(stack, "bob", "PUT", f"/api/v1/sessions/{session}/presence", json={})
    state["session"] = b["session2"] = session
    ready = table(stack, "bob", "POST", "/prepare", json={"operation_id": str(uuid4()), "lang": "fr"}).json()
    assert ready["ai_gm"] == "connected", ready
    screen = Listener(stack, "carol", session)
    state["screens"]["carol-2"] = screen
    before = len(stack.command("gm-agents", op="role_prompts", role="narrator")["prompts"])
    act(stack, "carol", "Je flâne sur le port en écoutant les bavardages.")
    narrator = stack.command("gm-agents", op="role_prompts", role="narrator")["prompts"][before:]
    assert any(RUMOR in prompt for prompt in narrator), "rumeur absente du contexte du narrateur"
    sent = [p for items in all_prompts(stack).values() for p in items]
    assert not any(SUMMARY in prompt or "s'emparer du trône" in prompt for prompt in sent), "résumé pour les MJ envoyé au modèle"
    assert not leaks([e for _, e in screen.events], (SUMMARY,))
    # Nouvelles marquées vues par le MJ IA ; elles restent dans la chronique du MJ humain.
    assert codex(stack, "bob", "GET", "/world/news", params={"campaign_ref": b["campaign"]}).json()["items"] == []
    chronicle = codex(stack, "bob", "GET", "/world", params={"campaign_ref": b["campaign"]}).json()["items"]
    assert any(item["title"] == "Le roi Aldric renversé" and item["origin"] == "other" for item in chronicle)
    assert not any(item["title"] == "Le roi Aldric renversé" for item in chronicle if item["origin"] == "own")
    print("\nrecette : rumeur reçue par le narrateur de B à sa séance 2, résumé jamais envoyé")


# ---------------------------------------------------------------- § 13 n° 5 : retrait du partage
def test_5_le_retrait_du_partage_ne_modifie_pas_la_campagne_en_cours(stack):
    b, admin = state["b"], profile(stack, "admin")
    campaign = {"campaign_ref": b["campaign"]}
    before = codex(stack, "bob", "GET", f"/entities/{CRYPT}", params=campaign).json()
    listing = codex(stack, "bob", "GET", "/entities", params={**campaign, "limit": 200}).json()
    assert admin.put(f"/api/v1/universes/{SLUG}/sharing", json={"level": "private"}).status_code == 200
    stack.refresh_membership_tokens()
    after = codex(stack, "bob", "GET", f"/entities/{CRYPT}", params=campaign).json()
    assert after["revision"] == before["revision"] and after["body"] == before["body"]
    assert ids(codex(stack, "bob", "GET", "/entities", params={**campaign, "limit": 200}).json()) == ids(listing)
    act(stack, "carol", "Je reprends ma flânerie vers la Grand-Place.")  # la table continue
    catalog = stack.api("codex", "GET", "/api/v1/universes", stack.user_token("bob", "codex"), params={"limit": 200}).json()
    assert U not in ids(catalog)  # plus de catalogue
    # Plus de nouveau rattachement : bob ne peut plus lancer une autre partie dans l'Archipel.
    refused = hub(stack, "bob", "POST", "/api/v1/games", expect=None, json={
        "universe_ref": "codex:" + U, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "scenario": {"id": "codex:" + SHARED, "name": "La Foire aux vents"}, "lang": "fr"})
    error = refused.json()["error"]  # refusée par le hub, pas un service injoignable
    assert refused.status_code == 422 and "invalid_reference" in (error["code"], *(d.get("code") for d in error["details"])), refused.text
    print("\nrecette : partage retiré, la campagne de bob continue avec sa version ; nouvelle partie refusée",
          refused.status_code)


# ---------------------------------------------------------------- § 13 n° 4 : co-création à deux
def test_4_un_contributeur_propose_le_co_createur_valide(stack):
    admin = profile(stack, "admin")
    for user, role in (("carol", "co_creator"), ("dave", "contributor")):
        invited = admin.post(f"/api/v1/universes/{SLUG}/invitations", json={"role": role})
        assert invited.status_code == 201, invited.text
        accepted = profile(stack, user).post("/api/v1/universe-invitations/accept", json={"token": invited.json()["token"]})
        assert accepted.status_code == 200, accepted.text
    stack.refresh_membership_tokens()
    assert codex(stack, "dave", "GET", "/studio-context").json().get("contributor") is True

    # Le contributeur ne modifie rien directement : sa nouvelle faction est une proposition (PU-17).
    faction = entity("faction", "les-souffleurs", "Les Souffleurs", body=text("Guilde qui met le vent en bouteille."))
    proposed = codex(stack, "dave", "POST", "/entities", json=faction, expect=(202,)).json()
    assert proposed.get("pending_change"), proposed
    assert codex(stack, "carol", "GET", "/entities/faction/les-souffleurs", expect=None).status_code == 404
    port = codex(stack, "dave", "GET", "/entities/location/port-vent").json()
    patched = codex(stack, "dave", "PATCH", "/entities/location/port-vent", json={
        "expected_revision": port["revision"], "body": text("Le port aux mille girouettes et aux souffleurs.")}).json()
    assert patched.get("pending_change")
    assert codex(stack, "carol", "GET", "/entities/location/port-vent").json()["revision"] == port["revision"]
    pending = codex(stack, "carol", "GET", "/pending-changes").json()["items"]
    mine = [item for item in pending if item["resource_id"] == "faction/les-souffleurs"]
    assert mine and mine[0].get("proposed_by_name") == "dave", pending
    # Le contributeur ne décide jamais ; la co-créatrice valide, la faction apparaît.
    pid = mine[0]["id"].split("/", 1)[-1]
    assert codex(stack, "dave", "POST", f"/pending-changes/{pid}/decision", json={"decision": "accept"},
                 expect=None).status_code in (403, 404)
    codex(stack, "carol", "POST", f"/pending-changes/{pid}/decision", json={"decision": "accept"})


def test_4_a_historique_retour_en_arriere_et_credits(stack):
    created = codex(stack, "admin", "GET", "/entities/faction/les-souffleurs").json()
    assert "Les Souffleurs" in json.dumps(created, ensure_ascii=False)

    # Historique avec auteurs, retour en arrière (PU-19) ; crédits (PU-20).
    history = codex(stack, "admin", "GET", "/history", params={"resource_id": "faction/les-souffleurs"}).json()["items"]
    assert (history[0]["author"]["name"], history[0]["proposed_by"]["name"]) == ("carol", "dave"), history
    roi = codex(stack, "carol", "GET", "/entities/npc/roi-aldric").json()
    codex(stack, "carol", "PATCH", "/entities/npc/roi-aldric", json={"expected_revision": roi["revision"],
                                                                     "body": text("Un roi déchu.")})
    entry = codex(stack, "admin", "GET", "/history", params={"resource_id": "npc/roi-aldric"}).json()["items"][0]
    assert entry["author"] == {"sub": stack.hub["carol"], "name": "carol"} and entry["operation"] == "update", entry
    now = codex(stack, "admin", "GET", "/entities/npc/roi-aldric").json()
    codex(stack, "admin", "POST", f"/history/{entry['seq']}/restore", json={"expected_revision": now["revision"]})
    assert codex(stack, "admin", "GET", "/entities/npc/roi-aldric").json().get("body") == roi.get("body")
    credits = profile(stack, "carol").get(f"/api/v1/universes/{SLUG}/credits").json()
    assert (credits["creator"], credits["co_creators"], credits["contributors"]) == ("admin", ["carol"], ["dave"]), credits


def test_4_bis_edition_simultanee_visible_en_moins_d_une_seconde(stack):
    """PU-18, PU-21 : carol et admin ont la même fiche ouverte ; la modification de l'un arrive chez l'autre en moins
    d'une seconde, et l'autre ne peut pas enregistrer sur la version dépassée."""
    events, ready = [], threading.Event()

    def listen():
        with httpx.stream("GET", stack.urls["codex"] + f"/api/v1/universes/{SLUG}/live", timeout=30, trust_env=False,
                          headers={"Authorization": "Bearer " + stack.user_token("admin", "codex"),
                                   "Accept": "text/event-stream"}) as response:
            for line in response.iter_lines():
                if line.startswith("data:"):
                    data = json.loads(line.split(":", 1)[1])
                    events.append((time.monotonic(), data.get("type"), data))
                    if data.get("type") == "ready":
                        ready.set()
                    elif data.get("type") == "change":
                        return

    thread = threading.Thread(target=listen, daemon=True)
    thread.start()
    assert ready.wait(10)
    codex(stack, "admin", "POST", "/presence", json={"resource_id": "location/port-vent"})
    codex(stack, "carol", "POST", "/presence", json={"resource_id": "location/port-vent"})
    port = codex(stack, "admin", "GET", "/entities/location/port-vent").json()
    sent = time.monotonic()
    codex(stack, "carol", "PATCH", "/entities/location/port-vent", json={
        "expected_revision": port["revision"], "body": text("Le port, dont les girouettes chantent.")})
    thread.join(5)
    change = next((at, data) for at, kind, data in events if kind == "change")
    assert change[0] - sent < 1.0, change[0] - sent
    assert "girouettes chantent" not in json.dumps(change[1], ensure_ascii=False)  # jamais le contenu
    # Chacun voit qui a ouvert quoi : carol est sur la fiche de Port-Vent (PU-18).
    people = [person for _, kind, data in events if kind == "presence" for person in data.get("people") or []]
    assert any(person.get("name") == "carol" and person.get("resource_id") == "location/port-vent" for person in people), people
    stale = codex(stack, "admin", "PATCH", "/entities/location/port-vent", expect=None, json={
        "expected_revision": port["revision"], "body": text("Version d'admin, sur l'ancienne.")})
    assert stale.status_code == 409
    print(f"\nrecette : modification de carol reçue par admin en {change[0] - sent:.3f} s ; version dépassée refusée")

