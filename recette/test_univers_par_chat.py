"""Recette « Créer un univers par chat » (CDC v1.0, lot 9, §14 critères 1 à 7) : un univers complet créé avec Claude,
enrichi, puis joué.

bob crée « Les Îles de Sel » en discutant avec son Claude, sans aucun formulaire (profil « créateur d'univers » de la
passerelle MCP unique) ; le Studio montre le même bilan que le chat ; la liste de tâches lance portraits, voix, images
et préparation des scènes ; une correction à la main de bob passe par un avant / après ; carol, co-créatrice invitée,
enrichit l'univers depuis son Claude puis depuis l'IA intégrée au Studio avec SA clé ; alice, non invitée, n'écrit
rien ; une carte est importée (PNG et Foundry VTT), les lieux y sont placés ; un univers Starfinder est créé
en texte seul et la table renvoie au MJ faute de règles ; enfin l'univers est joué avec le MJ IA.

Tous les services sont réels (support/stack.py) et les jetons des Claude sont de vrais jetons personnels émis par le
hub. Seuls les Claude (clients MCP de test qui appellent les mêmes outils qu'un vrai Claude, CDC §13), l'IA du Studio
(script) et les modèles du MJ IA et des médias sont simulés. La recette avec un vrai Claude suit
docs/recette-univers-par-chat.md. Les tests se suivent : chacun reprend l'état laissé par le précédent.
"""
import base64
import json
import struct
import time
import zlib
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import Stack, missing_reason

HERE = Path(__file__).parent
SOUNDS = json.loads((HERE / "phare-des-brumes.json").read_text(encoding="utf-8"))["sounds"]
EDITION = "dnd5e-srd-5.2.1"
U, SLUG = "universe/iles-de-sel", "iles-de-sel"
STAR = "universe/etoiles-mortes"
GUIDE = "rpg://guide/createur-univers"
ENV = {"gm-agents": {"GM_AGENTS_CLAUDE_INTROSPECTION_TTL_S": "0"}}
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("univers-par-chat"), SOUNDS, env=ENV).start()
    try:
        yield value
    finally:
        if state.get("screen"):
            state["screen"].close()
        value.stop()


class Claude:
    """Le Claude d'un membre, simulé : un client MCP de la passerelle avec le jeton personnel du membre."""

    def __init__(self, stack, token, conversation):
        self.url, self.token, self.conversation, self.n = stack.urls["gm-agents"] + "/claude/mcp", token, conversation, 0

    def post(self, method, params):
        self.n += 1
        response = httpx.post(self.url, timeout=120, trust_env=False, json={
            "jsonrpc": "2.0", "id": self.n, "method": method, "params": params}, headers={
            "Authorization": "Bearer " + self.token, "Accept": "application/json, text/event-stream"})
        assert response.status_code == 200, response.text[:500]
        return response.json()

    def tools(self):
        return {tool["name"] for tool in self.post("tools/list", {})["result"]["tools"]}

    def read(self, uri):
        return self.post("resources/read", {"uri": uri})["result"]["contents"][0]["text"]

    def call(self, name, /, **arguments):
        result = self.post("tools/call", {"name": name, "arguments": arguments})["result"]
        return result["isError"], result["structuredContent"]

    def ok(self, name, /, **arguments):
        failed, body = self.call(name, **arguments)
        assert not failed, (name, body)
        return body

    def write(self, name, /, **arguments):
        """Une écriture de la conversation : même conversation_id pour la provenance et l'annulation."""
        return self.ok(name, universe_id=U, conversation_id=self.conversation, **arguments)

    def refused(self, name, code, /, **arguments):
        failed, body = self.call(name, **arguments)
        assert failed and body["error"]["code"] == code, (name, body)
        return body["error"]


def profile(stack, user):
    """Le navigateur du membre sur son profil du hub : cookie de session, jeton CSRF, même origine."""
    cookie = stack.command("hub", op="cookie", user=user)
    client = httpx.Client(base_url=stack.urls["hub"], trust_env=False, timeout=30, cookies={cookie["name"]: cookie["cookie"]},
                          headers={"Origin": stack.urls["hub"]})
    client.headers["X-CSRF-Token"] = client.get("/api/v1/auth/me").json()["csrf_token"]
    return client


def connect_claude(stack, user, conversation):
    """Le membre active l'option sur son profil et colle le jeton dans le connecteur de son Claude (une seule fois)."""
    browser = profile(stack, user)
    assert browser.put("/api/v1/me/claude", json={"enabled": True}).status_code == 200
    made = browser.post("/api/v1/me/claude/tokens", json={"label": "Mon Claude", "days": 1})
    assert made.status_code == 201, made.text
    return Claude(stack, made.json()["token"], conversation)


def codex(stack, user, method, path, **kw):
    """Le Studio du membre (mêmes routes REST que l'écran)."""
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", stack.user_token(user, "codex"), **kw)


def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def text(fr, en=None):
    return {"fr": fr, "en": en or fr}


def entity(kind, slug, name, data=None, **fields):
    return {"id": f"{kind}/{slug}", "universe_id": U, "type": kind, "name": text(*name) if isinstance(name, tuple) else text(name),
            "data": data or {}, **fields}


def png(width=64, height=48):
    """PNG minimal valide (aplat gris)."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    raw = b"".join(b"\x00" + b"\x80" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def progress(claude):
    return claude.ok("creator_get_guide", universe_id=U)["progress"]


def board(claude):
    return claude.ok("creator_get_universe_dashboard", universe_id=U)


# Le guide, étape par étape (UC-11) : ce que bob répond à son Claude devient ces écritures, dans cet ordre.
STEPS = [
    ("histoire", [entity("lore", "la-grande-maree", ("La grande marée", "The Great Tide"),
                         {"summary": text("La mer a englouti les terres basses ; le sel est devenu monnaie.")})]),
    ("geographie", [entity("location", "port-sel", "Port-Sel", {"population": 4000}),
                    entity("location", "marais-gris", ("Marais gris", "Grey Marsh")),
                    entity("location", "tour-du-guet", ("Tour du Guet", "Watchtower"))]),
    ("races", [entity("race", "sauniers", ("Sauniers", "Salters"), {"homeland_id": "location/port-sel"})]),
    ("factions", [entity("faction", "compagnie-du-sel", ("Compagnie du Sel", "Salt Company"),
                         {"purpose": text("Tenir le commerce du sel")})]),
    ("pnj", [entity("npc", "maitre-ondine", ("Maîtresse Ondine", "Mistress Ondine"), {"race_id": "race/sauniers"},
                    body=text("Capitaine du port, méfiante envers la Compagnie."))]),
    ("scenarios", [entity("scenario", "le-sel-vole", ("Le sel volé", "The Stolen Salt"),
                          {"summary": text("Une cargaison de sel disparaît entre le port et la tour.")}),
                   entity("act", "l-enquete", ("L'enquête", "The Investigation"), {"scenario_id": "scenario/le-sel-vole", "position": 0}),
                   entity("scene", "le-quai-du-sel", ("Le quai du sel", "The Salt Quay"),
                          {"act_id": "act/l-enquete", "position": 0, "location_id": "location/port-sel",
                           "npc_ids": ["npc/maitre-ondine"]}),
                   entity("scene", "la-tour", ("La tour du guet", "The Watchtower"),
                          {"act_id": "act/l-enquete", "position": 1, "location_id": "location/tour-du-guet"})]),
]


# ---------------------------------------------------------------- critère 1
def test_1_bob_cree_un_univers_complet_en_discutant_avec_son_claude(stack):
    bob = state["bob"] = connect_claude(stack, "bob", "claude-bob-creation")
    assert {"creator_get_guide", "creator_create_universe", "creator_create_entity",
            "creator_get_universe_dashboard"} <= bob.tools()
    # « Je veux créer un univers » : Claude charge le guide de la passerelle, le même pour tous (UC-11).
    guide = bob.read(GUIDE + "/fr")
    assert guide.index("Système de règles") < guide.index("Histoire")  # le système dès le début (UC-22)
    assert EDITION in json.dumps(bob.ok("creator_list_rule_editions"))
    created = bob.write("creator_create_universe", name=text("Les Îles de Sel", "The Salt Isles"), edition_id=EDITION,
                        description=text("Fantasy maritime et sombre, âge de la voile, ton mystérieux."))
    assert created["owner_sub"] == stack.hub["bob"]
    assert progress(bob)["next_step"] == "histoire"

    # Chaque étape écrite directement dans le codex (UC-6), puis le bilan et les manques donnés au créateur (UC-13, UC-14).
    seen = []
    for step, values in STEPS:
        for value in values:
            assert bob.write("creator_create_entity", entity=value)["revision"] == 1
        done = {s["id"]: s["done"] for s in progress(bob)["steps"]}
        assert done[step], (step, done)
        seen.append(board(bob))
    bob.write("creator_create_relation", relation={"id": "relation/ondine-au-port", "universe_id": U, "kind": "located_in",
                                                    "source_id": "npc/maitre-ondine", "target_id": "location/port-sel"})
    assert progress(bob)["next_step"] is None  # toutes les étapes du guide sont faites (la carte reste facultative)
    # Les manques suivent la création : Port-Sel sans PNJ avant l'étape des PNJ, plus après.
    assert any(gap.get("entity_id") == "location/port-sel" and gap["code"] == "location.no_npc" for gap in seen[2]["gaps"]), seen[2]["gaps"]
    final = state["board"] = board(bob)
    assert not any(gap.get("entity_id") == "location/port-sel" and gap["code"] == "location.no_npc" for gap in final["gaps"])
    assert final["duration"]["minutes"] > 0 and final["complexity"]["label"]["fr"]
    # Provenance « ai » de la conversation (UC-9) : rien n'a été écrit par un formulaire.
    made = bob.ok("creator_get_provenance", universe_id=U, resource_id="npc/maitre-ondine")["provenance"]
    assert made["created"]["by"] == stack.hub["bob"] and made["created"]["origin"] == "ai"
    assert made["created"]["conversation_id"] == "claude-bob-creation"


# ---------------------------------------------------------------- critère 2
def test_2_le_studio_affiche_le_bilan_et_les_manques_identiques_a_ceux_du_chat(stack):
    studio = codex(stack, "bob", "GET", "/dashboard").json()
    chat = board(state["bob"])
    assert studio["fingerprint"] == chat["fingerprint"] == state["board"]["fingerprint"]  # même calcul, sans IA (UC-16)
    for key in ("summary", "duration", "complexity", "level", "gaps", "rules"):
        assert studio[key] == chat[key], key
    print("\nrecette : bilan —", studio["summary"]["fr"])


# ---------------------------------------------------------------- critère 3
def test_3_la_liste_de_taches_lance_portraits_voix_images_et_scenes(stack):
    bob = state["bob"]
    kinds = {task["kind"] for task in bob.ok("creator_get_universe_tasks", universe_id=U)["items"]}
    assert {"npc_portrait", "npc_voice", "location_image", "scene_preparation"} <= kinds, kinds
    bob.ok("creator_launch_universe_tasks", universe_id=U)
    for _ in range(12):  # les agents repassent comme `--watch` jusqu'à ce que les médias soient rattachés
        stack.identities(U)
        stack.prepare()
        tasks = codex(stack, "bob", "GET", "/tasks").json()["items"]
        if all(task["state"] == "ready" for task in tasks):
            break
        time.sleep(1)
    states = {(task["kind"], task.get("target_id")): task["state"] for task in tasks}
    assert all(value == "ready" for value in states.values()), states
    print("recette : tâches prêtes —", sorted({kind for kind, _ in states}))


# ---------------------------------------------------------------- critère 4
def test_4_une_correction_a_la_main_passe_par_un_avant_apres(stack):
    bob = state["bob"]
    current = codex(stack, "bob", "GET", "/entities/npc/maitre-ondine", params={"view": "bilingual"}).json()
    corrected = codex(stack, "bob", "PATCH", "/entities/npc/maitre-ondine", json={
        "expected_revision": current["revision"], "body": text("Capitaine du port, alliée secrète de la Compagnie.")}).json()
    # L'IA réécrit l'élément corrigé à la main : rien ne change tant que bob n'a pas choisi (UC-8).
    waiting = bob.write("creator_update_entity", entity_id="npc/maitre-ondine", patch={
        "expected_revision": corrected["revision"], "body": text("Capitaine du port, ruinée par la Compagnie.")})
    assert waiting["pending_change"]["status"] == "pending", waiting
    still = codex(stack, "bob", "GET", "/entities/npc/maitre-ondine", params={"view": "bilingual"}).json()
    assert still["body"]["fr"] == "Capitaine du port, alliée secrète de la Compagnie."
    pending = codex(stack, "bob", "GET", "/pending-changes").json()["items"]
    assert [p["resource_id"] for p in pending] == ["npc/maitre-ondine"]
    assert "alliée secrète" in json.dumps(pending[0]["before"], ensure_ascii=False)
    assert "ruinée" in json.dumps(pending[0]["after"], ensure_ascii=False)
    codex(stack, "bob", "POST", f"/pending-changes/{pending[0]['id'].split('/', 1)[1]}/decision", json={"decision": "accept"})
    after = codex(stack, "bob", "GET", "/entities/npc/maitre-ondine", params={"view": "bilingual"}).json()
    assert after["body"]["fr"] == "Capitaine du port, ruinée par la Compagnie."


# ---------------------------------------------------------------- critère 5
def test_5_carol_invitee_enrichit_l_univers_alice_non_invitee_n_ecrit_rien(stack):
    invited = profile(stack, "bob").post(f"/api/v1/universes/{SLUG}/invitations")
    assert invited.status_code == 201, invited.text
    accepted = profile(stack, "carol").post("/api/v1/universe-invitations/accept", json={"token": invited.json()["token"]})
    assert accepted.status_code == 200, accepted.text
    # « Ajoute une guilde de voleurs dans la capitale. » (parcours d'enrichissement, UC-7)
    carol = connect_claude(stack, "carol", "claude-carol-guilde")
    carol.write("creator_create_entity", entity=entity("faction", "guilde-des-ombres", ("Guilde des Ombres", "Shadow Guild"),
                                                       {"purpose": text("Voler le sel de la Compagnie")}))
    carol.write("creator_create_entity", entity=entity("npc", "la-pie", ("La Pie", "The Magpie"), {"race_id": "race/sauniers"}))
    for slug, kind, source, target in (("pie-guilde", "member_of", "npc/la-pie", "faction/guilde-des-ombres"),
                                       ("guilde-port", "located_in", "faction/guilde-des-ombres", "location/port-sel")):
        carol.write("creator_create_relation", relation={"id": "relation/" + slug, "universe_id": U, "kind": kind,
                                                          "source_id": source, "target_id": target})
    made = carol.ok("creator_get_provenance", universe_id=U, resource_id="faction/guilde-des-ombres")["provenance"]
    assert made["created"]["by"] == stack.hub["carol"]

    # L'IA intégrée au Studio, avec la clé de carol (UC-1, lot 7) : même guide, mêmes outils, même univers.
    stack.command("gm-agents", op="studio_script", items=[
        {"tool_calls": [{"tool": "creator_create_entity", "arguments": {"entity": entity(
            "item", "sceau-de-la-guilde", ("Sceau de la Guilde", "Guild Seal"))}}]},
        {"tool_calls": [{"tool": "creator_get_universe_dashboard", "arguments": {}}]},
        "Le sceau de la guilde est créé."])
    studio = codex(stack, "carol", "POST", "/assistant", json={
        "conversation_id": "studio-carol", "lang": "fr", "provider": "openrouter", "model": "openrouter/auto",
        "api_key": "sk-or-v1-cle-de-carol", "messages": [{"role": "user", "content": "Ajoute le sceau de la guilde."}]}).json()
    assert studio["reply"] == "Le sceau de la guilde est créé."
    assert studio["writes"] == [{"tool": "creator_create_entity", "ok": True}]
    assert stack.command("gm-agents", op="studio_keys")["keys"] == [["openrouter", "sk-or-v1-cle-de-carol"]]
    by = codex(stack, "carol", "GET", "/conversations", params={"conversation_id": "studio-carol"}).json()["items"]
    assert by[0]["groups"][0]["writes"][0]["resource_id"] == "item/sceau-de-la-guilde"

    # alice n'est pas invitée : ni son Claude, ni l'IA du Studio n'écrivent quoi que ce soit (UC-4).
    alice = connect_claude(stack, "alice", "claude-alice")
    alice.refused("creator_create_entity", "not_found", universe_id=U, conversation_id="claude-alice",
                  entity=entity("faction", "intrus", "Intrus"))
    refused = stack.api("codex", "POST", f"/api/v1/universes/{SLUG}/assistant", stack.user_token("alice", "codex"), expect=None,
                        json={"conversation_id": "studio-alice", "provider": "openrouter", "model": "openrouter/auto",
                              "api_key": "sk-or-v1-cle-d-alice", "messages": [{"role": "user", "content": "x"}]})
    assert refused.status_code in (403, 404)
    # Même en appelant gm-agents directement avec son jeton du codex, l'IA d'alice ne peut rien écrire : le codex refuse.
    stack.command("gm-agents", op="studio_script", items=[
        {"tool_calls": [{"tool": "creator_create_entity", "arguments": {"entity": entity("faction", "intrus", "Intrus")}}]},
        "Impossible."])
    direct = stack.api("gm-agents", "POST", "/api/v1/studio/assistant", stack.user_token("alice", "codex"), json={
        "universe_id": U, "conversation_id": "studio-alice", "provider": "openrouter", "model": "openrouter/auto",
        "api_key": "sk-or-v1-cle-d-alice", "messages": [{"role": "user", "content": "Ajoute une faction."}]}).json()
    assert direct["writes"] == [{"tool": "creator_create_entity", "ok": False, "error": "not_found"}]
    assert codex(stack, "bob", "GET", "/entities/faction/intrus", expect=None).status_code == 404


# ---------------------------------------------------------------- critère 6
def test_6_une_carte_est_importee_et_les_lieux_y_sont_places(stack):
    # La génération (creator_generate_map) passe par le modèle d'image d'OpenRouter de rpg-media : hors recette locale.
    bob = state["bob"]
    assert any(gap["code"] == "universe.no_map" for gap in board(bob)["gaps"])  # « Les Îles de Sel n'ont aucune carte »
    image = base64.b64encode(png()).decode()
    made = bob.write("creator_import_map", map={
        "id": "map/archipel", "name": text("L'archipel", "The Archipelago"), "image_base64": image, "world": True,
        "places": [{"location_id": "location/port-sel", "x": 0.3, "y": 0.6},
                   {"location_id": "location/marais-gris", "x": 0.7, "y": 0.4}]})
    assert made["id"] == "map/archipel"
    # Export d'une scène Foundry VTT (v12) : la note « Tour du Guet » place le lieu du même nom.
    scene = {"name": "Tour", "width": 1280, "height": 960, "padding": 0, "grid": {"size": 80, "type": 1},  # 4:3 comme l'image
             "background": {"src": "tour.webp"}, "notes": [{"x": 320, "y": 240, "text": "Tour du Guet"}]}
    foundry = bob.write("creator_import_foundry_scene", map={"id": "map/la-tour", "scene": scene, "image_base64": image})
    assert [p["location_id"] for p in foundry["places"]] == ["location/tour-du-guet"]
    # bob déplace Port-Sel sur la carte du monde (UC-20) : même opération que dans le Studio.
    current = bob.ok("creator_get_map", universe_id=U, map_id="map/archipel")
    bob.write("creator_place_locations", map_id="map/archipel", update={
        "expected_revision": current["revision"], "places": [{"location_id": "location/port-sel", "x": 0.25, "y": 0.65}]})
    maps = {m["id"]: m for m in bob.ok("creator_list_maps", universe_id=U)["items"]}
    assert set(maps) == {"map/archipel", "map/la-tour"}
    places = {p["location_id"]: (p["x"], p["y"]) for p in maps["map/archipel"]["places"]}
    assert places["location/port-sel"] == (0.25, 0.65) and "location/marais-gris" in places
    # Les manques « pas de carte » (UC-14) disparaissent : les trois lieux sont placés sur une carte.
    assert not [gap for gap in board(bob)["gaps"] if gap["code"] in ("universe.no_map", "location.no_map")]


# ---------------------------------------------------------------- critère 7
def test_7_un_univers_starfinder_est_cree_en_texte_seul(stack):
    bob = state["bob"]
    editions = bob.ok("creator_list_rule_editions")
    assert any(e.get("text_only") for e in editions["items"]), editions
    bob.ok("creator_create_universe", universe_id=STAR, name=text("Les Étoiles mortes", "The Dead Stars"),
           edition_id="text-only", rules_system="Starfinder", conversation_id="claude-bob-starfinder",
           description=text("Space opera, épaves et cultes du vide."))
    for value in (entity("location", "station-absalom", "Station Absalom"),
                  entity("scenario", "signal-perdu", ("Le signal perdu", "The Lost Signal")),
                  entity("act", "derive", ("La dérive", "The Drift"), {"scenario_id": "scenario/signal-perdu", "position": 0}),
                  entity("scene", "le-quai-sept", ("Le quai sept", "Dock Seven"),
                         {"act_id": "act/derive", "position": 0, "location_id": "location/station-absalom"})):
        bob.ok("creator_create_entity", universe_id=STAR, conversation_id="claude-bob-starfinder", entity={**value, "universe_id": STAR})
    star = stack.api("codex", "GET", "/api/v1/universes/etoiles-mortes", stack.user_token("bob", "codex")).json()
    assert star["edition_id"] == "text-only" and star["rules_system"] == "Starfinder"


@pytest.mark.xfail(strict=True, reason="écart trouvé par la recette : rpg-rules n'a pas de mécanique de personnage pour "
                   "l'édition text-only, le hub ne peut pas asseoir de joueur, la partie ne démarre pas (YVE-85)")
def test_7_bis_la_table_d_une_partie_en_texte_seul_renvoie_au_mj(stack):
    # bob lance une partie sur cet univers, MJ humain : la table n'appelle pas rpg-rules et renvoie au MJ (UC-23).
    lobby = hub(stack, "bob", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + STAR, "edition_id": "text-only", "gm_type": "human", "expected_players": 1,
        "scenario": {"id": "codex:scenario/signal-perdu", "name": "Le signal perdu"}, "lang": "fr"}).json()
    state["star_session"] = lobby["session_id"].removeprefix("session/")
    stack.refresh_membership_tokens()
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    hub(stack, "alice", "PUT", f"/api/v1/games/{state['star_session']}/seat", json={"pregen": "magicien-humain"})
    hub(stack, "bob", "POST", f"/api/v1/games/{state['star_session']}/start")
    path = f"/api/v1/sessions/{state['star_session']}"
    version = stack.api("table", "GET", path + "/state", stack.user_token("bob", "table")).json()["version"]
    sent = stack.api("table", "POST", path + "/resolve", stack.user_token("bob", "table"), json={
        "operation_id": str(uuid4()), "expected_version": version,
        "action": {"kind": "ability_check", "ability": "dex", "dc": 12, "rollers": [], "label": "Pilotage"}}).json()
    assert sent["outcome"] == "gm_referral" and sent["rules"]["referral"]["reason"] == "rules_absent", sent
    listed = stack.api("table", "GET", path + "/referrals", stack.user_token("bob", "table")).json()
    assert listed["items"][0]["reason"] == "rules_absent"


# ---------------------------------------------------------------- puis joué
def test_8_l_univers_cree_par_chat_est_joue_avec_le_mj_ia(stack):
    lobby = hub(stack, "bob", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + U, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "scenario": {"id": "codex:scenario/le-sel-vole", "name": "Le sel volé"}, "lang": "fr"}).json()
    session = state["session"] = lobby["session_id"].removeprefix("session/")
    stack.refresh_membership_tokens()
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    state["character"] = hub(stack, "alice", "PUT", f"/api/v1/games/{session}/seat",
                             json={"pregen": "magicien-humain"}).json()["character_ref"]
    started = hub(stack, "bob", "POST", f"/api/v1/games/{session}/start").json()
    assert started["state"] == "running" and started["table"]["ai_gm"] == "connected", started
    scenes = table(stack, "bob", "GET", "/scenes").json()
    assert [scene["id"] for scene in scenes["scenes"]] == ["scene/le-quai-du-sel", "scene/la-tour"]
    screen = state["screen"] = Listener(stack, "alice", session)
    time.sleep(0.5)
    mark = screen.mark()
    table(stack, "bob", "POST", "/scenes/le-quai-du-sel/launch", json={"operation_id": str(uuid4()), "lang": "fr"})
    screen.wait(mark, "narration.published")  # la scène préparée par la liste de tâches se joue tout de suite
    action = table(stack, "alice", "POST", "/actions", json={
        "operation_id": str(uuid4()), "character_ref": state["character"], "lang": "fr",
        "text": "Je demande à Maîtresse Ondine qui a vu la cargaison de sel pour la dernière fois."}, expect=(202,)).json()
    end = time.monotonic() + 120
    while time.monotonic() < end:
        value = table(stack, "alice", "GET", "/actions/" + action["action_id"].removeprefix("action/")).json()
        if value["status"] in ("completed", "failed", "cancelled"):
            break
        time.sleep(0.2)
    assert value["status"] == "completed", value
    narrated = screen.wait(mark, "agent.narration")[1]
    print("recette : le MJ IA répond —", json.dumps(narrated["payload"], ensure_ascii=False)[:200])
