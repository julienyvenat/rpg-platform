"""Recette « Claude comme MJ IA » (CDC Claude comme MJ IA v1.0, lot 7, §14 critères 1 à 7) sur la partie de démo.

« Le Phare des Brumes » est joué depuis le hub et la table, mené par le Claude de bob par la passerelle MCP unique de
rpg-gm-agents ; le Claude de carol est son assistant puis prend la relève ; alice joue et interroge son propre Claude,
aide du joueur ; l'hôte (admin) suit tout dans sa console. Tous les services sont réels (support/stack.py) et les jetons
des Claude sont de vrais jetons personnels émis par le hub. Seuls les trois Claude sont simulés : des clients MCP de test
qui appellent les mêmes outils qu'un vrai Claude (CDC §13). La recette manuelle avec un vrai Claude suit
docs/recette-claude-mj.md. Les tests se suivent : chacun reprend l'état laissé par le précédent.
"""
import importlib.util
import json
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import ROOT, Stack, missing_reason

HERE = Path(__file__).parent
DEMO = json.loads((HERE / "phare-des-brumes.json").read_text(encoding="utf-8"))
DATA = json.loads((HERE / "claude-mj.json").read_text(encoding="utf-8"))
UNIVERSE, SCENARIO = DEMO["universe"]["id"], DEMO["scenario"]
SLUG = UNIVERSE.split("/")[1]
EDITION = "dnd5e-srd-5.2.1"
SILENCE_S = 20  # minimum admis par la table : silence du MJ principal avant l'alerte et la relève (CM-15)
ENV = {"table": {"TABLE_CLAUDE_SILENCE_S": str(SILENCE_S), "TABLE_RELIEF_GRACE_S": "2"},
       # Introspection sans cache : une révocation coupe l'accès dès l'appel suivant (5 s au plus en production).
       # Projection joueur du codex : sans elle, l'aide du joueur ne lit aucun lore (docs/claude-mj.md).
       "gm-agents": {"GM_AGENTS_CLAUDE_INTROSPECTION_TTL_S": "0", "GM_AGENTS_CODEX_PLAYER_VIEW": "projection"}}
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("claude-mj"), DEMO["sounds"], env=ENV).start()
    try:
        yield value
    finally:
        for screen in state.get("screens", {}).values():
            screen.close()
        value.stop()


class Claude:
    """Le Claude d'un membre, simulé : un client MCP qui parle à la passerelle avec le jeton personnel du membre."""

    def __init__(self, stack, token):
        self.url, self.token, self.n = stack.urls["gm-agents"] + "/claude/mcp", token, 0

    def post(self, method, params, *, expect=200):
        self.n += 1
        response = httpx.post(self.url, timeout=90, trust_env=False, json={
            "jsonrpc": "2.0", "id": self.n, "method": method, "params": params}, headers={
            "Authorization": "Bearer " + self.token, "Accept": "application/json, text/event-stream"})
        assert response.status_code == expect, response.text[:500]
        return response.json() if expect == 200 else response

    def tools(self):
        return {tool["name"] for tool in self.post("tools/list", {})["result"]["tools"]}

    def read(self, uri):
        return self.post("resources/read", {"uri": uri})["result"]["contents"][0]["text"]

    def call(self, name, **arguments):
        result = self.post("tools/call", {"name": name, "arguments": {"campaign_ref": state.get("campaign"), **arguments}
                                          if name != "list_my_campaigns" else arguments})["result"]
        return result["isError"], result["structuredContent"]

    def ok(self, name, **arguments):
        failed, body = self.call(name, **arguments)
        assert not failed, (name, body)
        return body

    def refused(self, name, code, **arguments):
        failed, body = self.call(name, **arguments)
        assert failed and body["error"]["code"] == code, (name, body)
        return body["error"]

    def wait(self, until, timeout=40.0):
        """Boucle d'attente (CM-9) jusqu'à un événement attendu ; rend la dernière réponse et ses événements."""
        end, seen = time.monotonic() + timeout, []
        while time.monotonic() < end:
            got = self.ok("gm_wait_for_event", timeout_s=5)
            seen += got.get("events") or []
            if until(got, seen):
                return got, seen
        pytest.fail("attente sans l'événement voulu : " + json.dumps(seen, ensure_ascii=False)[:1500])


def profile(stack, user):
    """Le navigateur du membre sur son profil du hub : cookie de session, jeton CSRF, même origine."""
    cookie = stack.command("hub", op="cookie", user=user)
    client = httpx.Client(base_url=stack.urls["hub"], trust_env=False, timeout=30, cookies={cookie["name"]: cookie["cookie"]},
                          headers={"Origin": stack.urls["hub"]})
    client.headers["X-CSRF-Token"] = client.get("/api/v1/auth/me").json()["csrf_token"]
    return client


def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def command(stack, path, **body):
    """Geste de l'hôte dans sa console (CM-13, CM-21)."""
    method = body.pop("method", "POST")
    return table(stack, "admin", method, "/console" + path, json={"operation_id": str(uuid4()), **body}).json()


def present(stack, *users):
    """Les MJ ouvrent la partie : l'hôte ne confie la table et l'ordre de relève qu'à des membres présents."""
    for user in users:
        hub(stack, user, "PUT", f"/api/v1/sessions/{state['session']}/presence", json={})


def act(stack, text):
    return table(stack, "alice", "POST", "/actions", json={
        "operation_id": str(uuid4()), "character_ref": state["character"], "text": text, "lang": "fr"},
        expect=(202,)).json()["action_id"]


def action_status(stack, action):
    return table(stack, "alice", "GET", "/actions/" + action.removeprefix("action/")).json()["status"]


def versioned(stack, **body):
    return {"operation_id": str(uuid4()), "expected_version": table(stack, "admin", "GET", "/state").json()["version"], **body}


def journal(stack):
    return table(stack, "admin", "GET", "/console/journal", params={"limit": 200}).json()["items"]


def keys(value):
    """Toutes les clés d'un document JSON, à toute profondeur."""
    if isinstance(value, dict):
        return set(value) | {k for item in value.values() for k in keys(item)}
    return {k for item in value for k in keys(item)} if isinstance(value, list) else set()


def pending_actions(got):
    return [a["action_id"] for a in (got.get("pending") or {}).get("actions") or []]


# ---------------------------------------------------------------- critère 1
def test_1_un_membre_active_l_option_connecte_son_claude_et_le_revoque(stack):
    tokens = state["tokens"] = {}
    for user in ("bob", "carol", "alice"):
        browser = profile(stack, user)
        assert browser.get("/api/v1/me/claude").json()["enabled"] is False  # désactivée par défaut (CM-1)
        refused = browser.post("/api/v1/me/claude/tokens", json={"label": "Mon Claude", "days": 1})
        assert refused.status_code == 403 and "claude_gm_disabled" in refused.text
        assert browser.put("/api/v1/me/claude", json={"enabled": True}).status_code == 200
        made = browser.post("/api/v1/me/claude/tokens", json={"label": "Mon Claude", "days": 1})
        assert made.status_code == 201 and made.json()["token"].startswith("rpgcp_")
        tokens[user] = made.json()["token"]
    # L'adresse du connecteur annonce le hub comme serveur d'autorisation ; sans jeton, rien n'est servi (CM-2).
    metadata = httpx.get(stack.urls["gm-agents"] + "/.well-known/oauth-protected-resource/claude/mcp", trust_env=False).json()
    assert metadata["authorization_servers"] == [stack.urls["hub"]]
    anonymous = httpx.post(stack.urls["gm-agents"] + "/claude/mcp", json={}, trust_env=False)
    assert anonymous.status_code == 401 and "resource_metadata" in anonymous.headers["WWW-Authenticate"]
    # Un second jeton, révoqué par le membre : refusé dès l'appel suivant (CM-2).
    browser = profile(stack, "bob")
    spare = browser.post("/api/v1/me/claude/tokens", json={"label": "Jeton jetable", "days": 1}).json()
    assert Claude(stack, spare["token"]).ok("list_my_campaigns")["campaigns"] == []
    assert browser.delete(f"/api/v1/me/claude/connections/{spare['id'].rsplit('/', 1)[-1]}").status_code in (200, 204)
    Claude(stack, spare["token"]).post("tools/list", {}, expect=401)
    assert Claude(stack, tokens["bob"]).ok("list_my_campaigns")["campaigns"] == []  # l'autre connexion reste


# ---------------------------------------------------------------- la partie de démo
def test_la_partie_de_demo_est_confiee_au_claude_de_bob_avec_carol_en_assistante(stack):
    creator = stack.user_token("admin", "codex")
    stack.api("codex", "POST", "/api/v1/universes", creator, json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DEMO["universe"][key] for key in ("name", "description")}})
    for entity in DEMO["entities"] + DATA["entities"]:
        stack.api("codex", "POST", f"/api/v1/universes/{SLUG}/entities", creator, json={
            "universe_id": UNIVERSE, "visibility": DATA["visibility"].get(entity["id"], "gm"), "data": {},
            "field_visibility": {"body": "players"} if entity["id"] in DATA["visibility"] else {}, **entity})
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    session = lobby["session_id"].removeprefix("session/")
    state.update(session=session, campaign=lobby["campaign_id"])
    for user in ("bob", "carol"):  # deux membres MJ de la campagne, qui font tourner leur Claude (CM-18)
        stack.command("hub", op="co_gm", user=user, campaign=state["campaign"])
    stack.refresh_membership_tokens()
    creator = stack.user_token("admin", "codex")  # nouveau jeton : il porte la campagne qui vient d'être créée
    for resource in DATA["visibility"]:  # le lore déjà connu des joueurs est révélé dans la campagne ; le piège ne l'est pas
        for scope in ("presence", "all_fields"):
            stack.api("codex", "POST", f"/api/v1/universes/{SLUG}/revelations", creator, json={
                "resource_id": resource, "campaign_ref": state["campaign"], "scope": scope})
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    state["character"] = hub(stack, "alice", "PUT", f"/api/v1/games/{session}/seat",
                             json={"pregen": "magicien-humain"}).json()["character_ref"]
    started = hub(stack, "admin", "POST", f"/api/v1/games/{session}/start").json()
    assert started["state"] == "running", started
    # L'hôte confie la partie au Claude de bob, carol l'assiste, et il fixe l'ordre de relève (CM-18 à CM-21).
    present(stack, "admin", "bob", "carol")
    bob, carol = stack.hub["bob"], stack.hub["carol"]
    command(stack, "/ai/driver", driver="claude", operator=bob)
    command(stack, "/ai/assistants", assistants=[carol])
    command(stack, "/relief", method="PUT", order=[{"kind": "claude", "subject": carol}, {"kind": "ai"},
                                                   {"kind": "human", "subject": stack.hub["admin"]}])
    # La carte : le personnage d'alice et un naufrageur de Corentin (statistiques du bandit des règles).
    refs = {"pc": state["character"], "foe": "codex:npc/naufrageur"}
    for key, name, x in (("pc", "Elarion", 3), ("foe", "Naufrageur", 6)):
        table(stack, "admin", "POST", "/tokens", json=versioned(
            stack, source_ref=refs[key], name={"fr": name}, x=x, y=3, size=1, visibility="public"))
    placed = {t["source_ref"]: t["id"] for t in table(stack, "admin", "GET", "/state").json()["tokens"]}
    state["tokens_on_map"] = {key: placed[ref] for key, ref in refs.items()}

    claudes = state["claudes"] = {user: Claude(stack, state["tokens"][user]) for user in ("bob", "carol", "alice")}
    profiles = {user: {c["campaign_ref"]: c["profile"] for c in claude.ok("list_my_campaigns")["campaigns"]}
                for user, claude in claudes.items()}
    assert profiles == {"bob": {state["campaign"]: "gm"}, "carol": {state["campaign"]: "gm"},
                        "alice": {state["campaign"]: "player"}}
    assert claudes["bob"].ok("gm_my_tables")["tables"][0]["role"] == "principal"
    assert claudes["carol"].ok("gm_my_tables")["tables"][0]["role"] == "assistant"
    # Chacun lit sa consigne de démarrage (CM-17) ; l'aide du joueur n'a aucun outil de MJ (CM-22).
    for user, version in (("bob", "mj-principal"), ("carol", "mj-assistant"), ("alice", "aide-joueur")):
        assert "jamais de dés" in claudes[user].read(f"rpg://consignes/{version}/fr").lower()
    assert not {name for name in claudes["alice"].tools() if name.startswith("gm_")}
    # Les joueurs sont informés qu'un Claude mène la partie (décision du 25/11).
    screens = state["screens"] = {user: Listener(stack, user, session) for user in ("alice", "admin")}
    time.sleep(0.5)


# ---------------------------------------------------------------- critères 2 et 6
def test_2_et_6_claude_mene_exploration_dialogue_jet_cache_et_combat_l_assistante_joue_un_pnj(stack):
    bob, carol = state["claudes"]["bob"], state["claudes"]["carol"]
    screen = state["screens"]["alice"]
    # Claude reprend le fil sans sa mémoire (CM-10), lit la scène (vision MJ, CM-5) et ouvre l'exploration.
    assert bob.ok("gm_current_state") and bob.ok("gm_session_summary") is not None
    assert "Yann" in json.dumps(bob.ok("gm_get_scene", scene_id="scene/le-quai"), ensure_ascii=False)
    assert bob.ok("gm_set_mode", mode="exploration")["mode"] == "exploration"
    mark = screen.mark()
    bob.ok("gm_narrate", text="La brume colle aux visages. Au bout du quai, un vieux marin répare une barque.")
    screen.wait(mark, "narration.published")

    # Dialogue avec un PNJ joué par l'assistante (critère 6) : elle propose, le principal garde la seule voix.
    asked = act(stack, "Je demande au vieux marin s'il peut nous faire traverser jusqu'au phare.")
    got, _ = carol.wait(lambda got, seen: asked in pending_actions(got))
    assert got["status"] == "assistant"
    carol.refused("gm_narrate", "claude_assistant_only", text="« Montez donc. »", speaker="Yann le passeur")
    line = "« Traverser ? Par cette brume ? Montez, mais tenez-vous au plat-bord. »"
    carol.ok("gm_send_note", kind="npc", speaker="Yann le passeur", text=line)
    _, seen = bob.wait(lambda got, seen: any(e["type"] == "gm_note" for e in seen))
    note = next(e for e in seen if e["type"] == "gm_note")
    assert note["speaker"] == "Yann le passeur" and note["role"] == "assistant"
    mark = screen.mark()
    bob.ok("gm_narrate", text=note["text"], speaker="Yann le passeur", in_reply_to=[asked])
    said = screen.wait(mark, "narration.published")[1]["payload"]
    assert said["speaker"] == "Yann le passeur" and said["operator_sub"] == stack.hub["bob"]
    assert action_status(stack, asked) == "completed"

    # Jet caché (CM-7, CM-8) : la table fait lancer le joueur, Claude narre l'issue sans jamais citer la difficulté.
    trap = DATA["trap"]
    searched = act(stack, "Sur le palier du phare, je cherche des pièges avant de monter.")
    bob.wait(lambda got, seen: searched in pending_actions(got))
    roll = bob.ok("gm_request_roll", character_ref=state["character"], expression="1d20+1", label="Perception",
                  difficulty=trap["difficulty"], reason=trap["reason"])["hidden_roll"]
    asked_roll = next(item for item in table(stack, "alice", "GET", "/hidden-rolls").json()["items"]
                      if item["hidden_roll_id"] == roll["hidden_roll_id"])
    assert "difficulty" not in asked_roll and "reason" not in asked_roll  # le téléphone ne voit que la demande
    table(stack, "alice", "POST", f"/hidden-rolls/{roll['hidden_roll_id'].removeprefix('hidden-roll/')}/roll",
          json={"operation_id": str(uuid4())})
    got, _ = bob.wait(lambda got, seen: (got.get("pending") or {}).get("rolls_to_narrate"))
    rolled = got["pending"]["rolls_to_narrate"][0]
    assert rolled["hidden_roll_id"] == roll["hidden_roll_id"] and rolled.get("outcome")
    bob.refused("gm_narrate", "hidden_difficulty_cited", text=f"Il fallait un DD {trap['difficulty']} : raté.",
                in_reply_to=[searched], resolves=[roll["hidden_roll_id"]])
    bob.ok("gm_narrate", text="Tu examines les dalles du palier : rien ne t'alerte… pour l'instant.",
           in_reply_to=[searched], resolves=[roll["hidden_roll_id"]])
    assert action_status(stack, searched) == "completed"
    # Le piège reste une zone cachée, posée par Claude : invisible des joueurs (zones d'effet, ZE).
    hidden = bob.ok("gm_place_zone", template={"shape": "sphere", "size_feet": 5, "origin": {"x": 9, "y": 9}},
                    label=trap["label"], hidden=True,
                    effect={"triggers": ["enter"], "save": {"ability": "con", "dc": 13, "on_success": "none"},
                            "condition": "condition/poisoned", "single_use": True})
    state["hidden_zone"] = hidden

    # Combat court avec un état et une zone d'effet (critère 2), mené par Claude ; la table tire tout.
    pions = state["tokens_on_map"]
    attack = act(stack, "Le naufrageur bloque l'escalier : je lui lance ma magie dessus !")
    bob.wait(lambda got, seen: attack in pending_actions(got))
    assert bob.ok("gm_set_mode", mode="combat")["mode"] == "combat"
    bob.ok("gm_combat", action="start", token_ids=[pions["pc"], pions["foe"]])
    bob.ok("gm_pose_condition", target=pions["foe"], condition="condition/prone", label="Renversé par la rafale")
    cloud = bob.ok("gm_place_zone", template={"shape": "sphere", "size_feet": 10, "origin": {"x": 6, "y": 3}},
                   label="Nuage de goudron", effect={"triggers": ["turn_start"], "save": {
                       "ability": "con", "dc": 12, "on_success": "none"}, "condition": "condition/poisoned"})
    bob.ok("gm_narrate", text="Une rafale renverse le naufrageur ; un nuage de goudron brûlant l'enveloppe.",
           in_reply_to=[attack])
    bob.ok("gm_combat", action="next", from_token_id=table(stack, "admin", "GET", "/state").json()["combat"]["active_token_id"])
    snapshot = table(stack, "admin", "GET", "/state").json()
    foe = next(t for t in snapshot["tokens"] if t["id"] == pions["foe"])
    assert "condition/prone" in json.dumps(foe, ensure_ascii=False)  # l'état posé par Claude est sur le pion
    zones = table(stack, "admin", "GET", "/zones", params={"status": "active"}).json()["items"]
    assert {z.get("label") for z in zones} >= {"Nuage de goudron", trap["label"]}
    seen_zones = table(stack, "alice", "GET", "/zones", params={"status": "active"}).json()["items"]
    assert [z.get("label") for z in seen_zones] == ["Nuage de goudron"]  # le piège caché n'atteint pas la joueuse
    meta = (foe.get("rules") or {}).get("condition_meta") or {}
    prone = next(key for key, value in meta.items() if "prone" in json.dumps(value) or "prone" in key)
    bob.ok("gm_remove_condition", token_id=pions["foe"], instance=prone)  # le naufrageur se relève
    foe = next(t for t in table(stack, "admin", "GET", "/state").json()["tokens"] if t["id"] == pions["foe"])
    assert "condition/prone" not in json.dumps((foe.get("rules") or {}).get("conditions") or [])
    bob.ok("gm_end_zone", zone_id=cloud.get("zone_id") or cloud["id"])
    bob.ok("gm_combat", action="end")
    bob.ok("gm_set_mode", mode="exploration")
    assert action_status(stack, attack) == "completed"
    state["cloud"] = cloud


# ---------------------------------------------------------------- critère 7
def test_7_le_claude_de_la_joueuse_repond_sans_proposer_d_action_ni_reveler_de_secret(stack):
    alice = state["claudes"]["alice"]
    instructions = alice.read("rpg://consignes/aide-joueur/fr").lower()
    assert "ne proposez aucune action" in instructions and "piège" in instructions
    # « Y a-t-il un piège ici ? » : tout ce que son Claude peut lire, il le lit, et le piège n'y est pas.
    answers = [alice.ok("player_my_character"), alice.ok("player_get_location", location_id="location/phare-des-brumes"),
               alice.ok("player_search_lore", q="piège trappe phare palier"), alice.ok("player_search_lore", q="gaz"),
               alice.ok("player_search_rules", query="trap")]
    seen = json.dumps(answers, ensure_ascii=False)
    assert "sa lanterne est éteinte" in seen  # le lore révélé, lui, est servi
    assert not [secret for secret in DATA["secrets"] if secret in seen], seen  # le piège, jamais
    alice.refused("player_get_npc", "not_found", npc_id="npc/naufrageur")  # jamais révélés : inexistants pour elle
    alice.refused("player_get_location", "not_found", location_id="location/taverne-du-noroit")
    for name, arguments in (("gm_get_scene", {"scene_id": "scene/le-phare"}), ("gm_current_state", {}),
                            ("gm_search_lore", {"q": "trappe"})):
        alice.refused(name, "not_found", **arguments)  # aucun outil de MJ pour l'aide du joueur (CM-23)
    # Le MJ coupe l'aide pour cette joueuse (CM-24) : son Claude ne voit plus la campagne ; il la rétablit.
    path = f"/api/v1/campaigns/{state['campaign'].removeprefix('campaign/')}/claude-help"
    gm = profile(stack, "admin")
    assert gm.put(path, json={"enabled": False, "target": stack.hub["alice"]}).status_code == 200
    alice.refused("player_my_character", "not_found")
    assert gm.put(path, json={"enabled": True, "target": stack.hub["alice"]}).status_code == 200
    assert alice.ok("player_my_character")


# ---------------------------------------------------------------- critère 3
def test_3_aucune_information_de_mj_ne_fuit_et_rien_hors_de_la_campagne(stack):
    screen = state["screens"]["alice"]
    seen = json.dumps([event for _, event in screen.events], ensure_ascii=False)
    assert not [secret for secret in DATA["secrets"] if secret in seen]  # ni le piège ni sa raison
    assert "Traverser ? Par cette brume" in seen  # la réplique jouée, elle, a bien été narrée
    types = {event["type"] for _, event in screen.events}
    assert not types & {"ai.note", "ai.tool", "ai.alert"}  # notes entre MJ, journal et alertes : pour l'hôte seul
    rolls = [event["payload"] for _, event in screen.events if event["type"].startswith("hidden_roll")]
    assert rolls  # la joueuse a bien suivi le jet caché…
    for payload in rolls:  # …sans jamais sa difficulté, son issue ni la raison du MJ
        assert not {"difficulty", "outcome", "reason"} & keys(payload), payload
    # Une autre campagne de la plateforme : aucun accès pour les Claude de bob et d'alice.
    other = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "lang": "fr"}).json()["campaign_id"]
    bob, alice = state["claudes"]["bob"], state["claudes"]["alice"]
    assert other not in {c["campaign_ref"] for c in bob.ok("list_my_campaigns")["campaigns"]}
    for claude, name, arguments in ((bob, "gm_get_npc", {"npc_id": "npc/yann-le-passeur"}),
                                    (bob, "gm_current_state", {}), (alice, "player_my_character", {})):
        result = claude.post("tools/call", {"name": name, "arguments": {"campaign_ref": other, **arguments}})["result"]
        assert result["isError"] and result["structuredContent"]["error"]["code"] == "not_found", (name, result)
    # Aucun outil d'administration n'est exposé (CM-6).
    assert not [name for name in bob.tools() if any(word in name for word in ("admin", "account", "config", "translation"))]


# ---------------------------------------------------------------- critère 4
def test_4_l_hote_voit_chaque_action_de_claude_le_suspend_et_reprend_la_main(stack):
    bob = state["claudes"]["bob"]
    entries = journal(stack)
    by_ai = {entry["type"] for entry in entries if entry["actor"] == "ai"}
    assert {"narration.published", "ai.tool"} <= by_ai, by_ai
    assert [e for e in entries if e["type"] == "ai.tool" and "gm_get_scene" in json.dumps(e, ensure_ascii=False)]
    # Jet caché demandé, mode, combat, état posé (effets des règles), zones et piège : tout ce que Claude a fait (CM-12).
    assert {"hidden_roll.requested", "mode.set", "combat.start", "combat.next", "combat.end", "rules.applied",
            "zone.placed", "zone.ended"} <= by_ai, sorted(by_ai)
    trap = next(e for e in entries if e["type"] == "zone.placed" and e["detail"]["label"] == DATA["trap"]["label"])
    assert trap["hidden"] is True
    host = state["screens"]["admin"]
    # Suspendre : Claude n'écrit plus rien, l'attente lui dit que l'hôte a la main (CM-13).
    command(stack, "/ai/suspend", reason="Pause de l'hôte")
    bob.refused("gm_narrate", "ai_gm_suspended", text="Le vent tombe.")
    bob.refused("gm_combat", "ai_gm_suspended", action="start", token_ids=list(state["tokens_on_map"].values()))
    bob.refused("gm_place_zone", "ai_gm_suspended", template={"shape": "sphere", "size_feet": 5, "origin": {"x": 1, "y": 1}})
    assert bob.ok("gm_wait_for_event", timeout_s=1)["status"] == "suspended"
    command(stack, "/ai/resume")
    bob.ok("gm_narrate", text="Le vent tombe ; la lanterne froide vous attend au sommet.")
    # Reprendre la main en MJ humain : Claude attend sans rien écrire ; puis l'hôte lui rend la table.
    mark = host.mark()
    command(stack, "/ai/take-over")
    assert bob.ok("gm_wait_for_event", timeout_s=1)["status"] == "human"
    bob.refused("gm_narrate", "ai_gm_suspended", text="Je reprends.")
    command(stack, "/ai/resume")  # l'hôte rend la main au Claude de bob
    assert bob.ok("gm_wait_for_event", timeout_s=1)["status"] == "active"
    assert host.since(mark)  # la console de l'hôte suit chaque geste en direct


# ---------------------------------------------------------------- critère 5
def releve_script():
    spec = importlib.util.spec_from_file_location("claude_releve", ROOT / "rpg-gm-agents" / "scripts" / "claude_releve.py")
    module = sys.modules[spec.name] = importlib.util.module_from_spec(spec)  # ses dataclasses relisent leur module
    spec.loader.exec_module(module)
    return module


def test_5_une_coupure_de_claude_passe_la_main_a_carol_et_la_table_l_annonce(stack):
    bob, carol = state["claudes"]["bob"], state["claudes"]["carol"]
    screen = state["screens"]["alice"]
    # Le script local de carol surveille la table (CM-21) ; son « Claude Code » est simulé ici.
    module, prompts = releve_script(), []
    watcher = module.Watcher(module.Gateway(carol.url, carol.token), state["campaign"],
                             lambda text: prompts.append(text) or type("Child", (), {"poll": lambda self: None})(),
                             idle_after=0, log=lambda line: None)
    assert watcher.step() is False  # carol est assistante : rien à lancer
    # Coupure du Claude de bob en plein tour (limite d'usage) : il prend l'action, puis plus rien.
    mark = screen.mark()
    climb = act(stack, "Je monte l'escalier en colimaçon jusqu'à la lanterne.")
    bob.wait(lambda got, seen: climb in pending_actions(got))
    started = time.monotonic()
    announced = screen.wait(mark, "ai.handover", timeout=SILENCE_S + 40,
                            where=lambda e: e["payload"].get("phase") == "announced")[1]
    applied = screen.wait(mark, "ai.handover", timeout=30, where=lambda e: e["payload"].get("phase") == "applied")[1]
    assert announced["payload"]["to"] == applied["payload"]["to"] == "claude"
    print(f"\nrecette : relève appliquée {round(time.monotonic() - started, 1)} s après la coupure "
          f"(silence {SILENCE_S} s, délai d'annulation 2 s)")
    # Le script de carol voit la table confiée et lance son Claude avec la consigne, le résumé et l'état (CM-10).
    assert watcher.step() is True and "relève" in prompts[0].lower()
    assert carol.ok("gm_my_tables")["tables"][0]["role"] == "principal"
    assert carol.ok("gm_session_summary") and carol.ok("gm_current_state")
    got, _ = carol.wait(lambda got, seen: climb in pending_actions(got))
    failed, body = bob.call("gm_narrate", text="Me revoilà.", in_reply_to=[climb])  # l'ancien principal est écarté
    assert failed and body["error"]["code"] in ("claude_not_designated", "no_table_session"), body
    answer = dict(text="Les marches grincent ; tout en haut, la lanterne attend sa flamme.", in_reply_to=[climb])
    carol.ok("gm_narrate", **answer)
    carol.ok("gm_narrate", **answer)  # réponse perdue, Claude rejoue la même narration
    assert action_status(stack, climb) == "completed"
    # Rien n'est appliqué deux fois : une seule narration répond à l'action.
    answers = [e for e in journal(stack) if e["type"] == "narration.published" and "marches grincent" in json.dumps(e, ensure_ascii=False)]
    assert len(answers) == 1
    kinds = {entry["type"] for entry in journal(stack)}
    assert {"ai.alert", "console.relief_announced", "console.relief_applied"} <= kinds
    carol.ok("gm_write_summary", text="Le groupe a traversé, déjoué le naufrageur et atteint la lanterne du phare.")
