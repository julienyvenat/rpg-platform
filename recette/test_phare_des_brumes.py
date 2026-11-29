"""Recette de la préparation du scénario (CDC « Préparation du scénario en amont » v1.0, lot 7, §14 critères 1 à 6).

« Le Phare des Brumes » est écrit dans le Studio, préparé automatiquement par l'agent de rpg-gm-agents, corrigé par la
créatrice, puis joué depuis le hub et la table avec le MJ IA. Tous les services sont réels (support/stack.py) ; seuls
le modèle (fournisseur factice réactif) et les octets des voix et images (`fake-*` de rpg-media) sont factices. Les
tests se suivent : chacun reprend l'état laissé par le précédent, dans l'ordre du parcours.
"""
import base64
import json
import sqlite3
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import connect

from support.stack import Stack, missing_reason

DATA = json.loads((Path(__file__).parent / "phare-des-brumes.json").read_text(encoding="utf-8"))
UNIVERSE = DATA["universe"]["id"]
SLUG = UNIVERSE.split("/")[1]
SCENARIO = DATA["scenario"]
EDITION = "dnd5e-srd-5.2.1"
KINDS = {"narration", "image", "music", "npc_line", "waiting_text"}
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("recette"), DATA["sounds"]).start()
    try:
        yield value
    finally:
        value.stop()


def creator(stack):
    return stack.user_token("admin", "codex")


def codex(stack, method, path, **kw):
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", creator(stack), **kw)


def progress(stack):
    return codex(stack, "GET", "/preparation/progress", params={"scenario_id": SCENARIO}).json()


def elements(stack, owner):
    items = codex(stack, "GET", "/prepared", params={"owner_id": owner, "limit": 200}).json()["items"]
    return {(item["kind"], item["key"]): item for item in items}


def prepare_until_ready(stack, passes=12):
    """L'agent repasse comme `prepare --watch` jusqu'à ce que les médias en cours soient rattachés."""
    for _ in range(passes):
        stack.prepare()
        value = progress(stack)
        owners = value["scenes"] + [value["universe_stock"]]
        if all(item["state"] == "ready" and not item["pending"] for item in owners):
            return value
        time.sleep(1)
    pytest.fail("préparation inachevée : " + json.dumps(value, ensure_ascii=False))


def slug(element):
    return element["id"].split("/", 1)[1]


# ---------------------------------------------------------------- critère 1
def test_1_le_scenario_ecrit_au_studio_est_entierement_prepare_sans_action_de_la_creatrice(stack):
    stack.api("codex", "POST", "/api/v1/universes", creator(stack), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION, **{
            key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", "data": {}, **entity})
    # Aucune demande de préparation : l'enregistrement au Studio a suffi à tout mettre en file (PS-1, PS-3).
    queued = progress(stack)
    assert [item["owner_id"] for item in queued["scenes"]] == ["scene/le-quai", "scene/le-phare"]
    assert all(item["state"] == "todo" and item["pending"] for item in queued["scenes"])

    done = prepare_until_ready(stack)
    assert done["totals"] == {"ready": 2}
    quai, phare = elements(stack, "scene/le-quai"), elements(stack, "scene/le-phare")
    for scene, npc in ((quai, "npc/yann-le-passeur"), (phare, "npc/maelle-la-gardienne")):
        assert {kind for kind, _ in scene} == KINDS  # les cinq éléments de chaque scène (§13)
        assert all(item["status"] == "ready" and not item["corrected"] for item in scene.values())
        for kind in ("narration", "image", "music"):
            assert scene[(kind, "main")]["media"]["assets"], kind  # voix, image et ambiance rattachées par l'agent
        lines = [item for (kind, key), item in scene.items() if kind == "npc_line"]
        assert lines and all(item["npc_id"] == npc and item["media"]["assets"] for item in lines)
        assert len([key for kind, key in scene if kind == "waiting_text"]) == 3
    # L'ambiance vient de la banque de sons, avec sa source et sa licence (PS-4).
    music = quai[("music", "main")]
    assert music["origin"] == "sound_bank" and music["license"]["license"] == "CC0-1.0"
    assert music["license"]["source"] == "BigSoundBank"
    stock = elements(stack, UNIVERSE)
    assert {kind for kind, _ in stock} == {"waiting_text"} and len(stock) == 8  # stock de secours de l'univers (PS-7)
    state["quai"] = quai
    state["phare"] = phare


# ---------------------------------------------------------------- critère 2
def test_2_les_corrections_de_la_creatrice_survivent_a_la_repreparation(stack):
    quai = state["quai"]
    image, narration = quai[("image", "main")], quai[("narration", "main")]
    replaced = codex(stack, "POST", f"/prepared/{slug(image)}/media", params={"expected_revision": image["revision"]},
                     content=PNG, headers={"Content-Type": "image/png"}).json()
    assert replaced["corrected"] and replaced["origin"] == "creator"
    picture = codex(stack, "GET", f"/prepared/{slug(image)}/media/0")  # le PNG tel que rpg-media l'a normalisé
    assert picture.headers["content-type"] == "image/png"
    state["picture"] = picture.content
    corrected = codex(stack, "PATCH", f"/prepared/{slug(narration)}", json={
        "expected_revision": narration["revision"], "text": {"fr": "Le quai craque sous vos pas ; Yann vous attend."}}).json()
    assert corrected["corrected"]
    # La créatrice renomme ensuite le lieu de la scène : la scène repart en préparation, sans autre geste.
    place = codex(stack, "GET", "/entities/location/quai-des-brumes").json()
    codex(stack, "PATCH", "/entities/location/quai-des-brumes", json={
        "expected_revision": place["revision"], "name": {"fr": "Quai des Brumes noires", "en": None}})
    assert next(item for item in progress(stack)["scenes"] if item["owner_id"] == "scene/le-quai")["pending"]

    prepare_until_ready(stack)
    after, phare = elements(stack, "scene/le-quai"), elements(stack, "scene/le-phare")
    kept_image, kept_narration = after[("image", "main")], after[("narration", "main")]
    assert kept_image["corrected"] and kept_image["media"] == replaced["media"]
    assert codex(stack, "GET", f"/prepared/{slug(kept_image)}/media/0").content == picture.content
    assert kept_narration["corrected"] and kept_narration["text"]["fr"] == "Le quai craque sous vos pas ; Yann vous attend."
    # Les éléments non corrigés de la scène suivent le nouveau nom ; l'autre scène n'a pas été touchée (PS-3).
    waiting = [item["text"]["fr"] for (kind, _), item in after.items() if kind == "waiting_text"]
    assert all("Quai des Brumes noires" in text for text in waiting)
    assert {key: item["revision"] for key, item in phare.items()} == {
        key: item["revision"] for key, item in state["phare"].items()}
    state["quai"] = after


# ---------------------------------------------------------------- la partie
class Listener:
    """Écran d'un membre branché sur le WebSocket de la table ; note chaque événement à sa réception."""

    def __init__(self, stack, user, session):
        url = stack.urls["table"].replace("http:", "ws:") + f"/api/v1/sessions/{session}/ws"
        self.ws = connect(url, additional_headers={"Authorization": "Bearer " + stack.user_token(user, "table")},
                          subprotocols=["rpg-table.v1"])
        self.ws.send(json.dumps({"v": 1, "type": "resume", "request_id": str(uuid4()), "payload": {"after_seq": 0}}))
        self.events, self.stopped = [], threading.Event()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        while not self.stopped.is_set():
            try:
                event = json.loads(self.ws.recv(timeout=0.5))
            except TimeoutError:
                continue
            except Exception:
                return
            self.events.append((time.time(), event))

    def mark(self):
        return len(self.events)

    def since(self, mark, *types):
        return [(at, event) for at, event in self.events[mark:] if not types or event["type"] in types]

    def wait(self, mark, kind, timeout=60.0, where=lambda event: True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            for at, event in self.since(mark, kind):
                if where(event):
                    return at, event
            time.sleep(0.05)
        pytest.fail(f"aucun {kind} : " + json.dumps([e["type"] for _, e in self.events[mark:]]))

    def close(self):
        self.stopped.set()
        self.ws.close()


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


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


def test_la_partie_est_lancee_depuis_le_hub_avec_le_mj_ia(stack):
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr",
        "return_delay_minutes": 5}).json()  # délai de retour au scénario réglé par l'hôte (PS-17)
    session = lobby["session_id"].removeprefix("session/")
    state.update(session=session, campaign=lobby["campaign_id"])
    stack.refresh_membership_tokens()  # la nouvelle campagne dans les jetons d'appartenance des services
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    seat = hub(stack, "alice", "PUT", f"/api/v1/games/{session}/seat", json={"pregen": "magicien-humain"}).json()
    state["character"] = seat["character_ref"]  # prêt-à-jouer créé par rpg-characters pour la joueuse
    started = hub(stack, "admin", "POST", f"/api/v1/games/{session}/start").json()
    assert started["state"] == "running" and started["table"]["ai_gm"] == "connected", started["table"]
    scenes = table(stack, "admin", "GET", "/scenes").json()
    assert scenes["scenario_id"] == SCENARIO and scenes["current"] is None
    assert scenes["off_script"]["return_delay_minutes"] == 5
    assert [(scene["id"], scene["state"]) for scene in scenes["scenes"]] == [
        ("scene/le-quai", "ready"), ("scene/le-phare", "ready")]


# ---------------------------------------------------------------- critère 3
def test_3_une_scene_prevue_se_joue_immediatement_sans_appel_ia(stack):
    # Rien de préparé n'atteint la joueuse avant sa diffusion (§13, par rôle) ; le MJ, lui, voit tout.
    picture = f"/scenes/files/{slug(state['quai'][('image', 'main')])}/0"
    for path in ("/scenes", "/scenes/le-quai", picture):
        assert table(stack, "admin", "GET", path).status_code == 200
        assert table(stack, "alice", "GET", path, expect=None).status_code in (403, 404)
    screen = state["screen"] = Listener(stack, "alice", state["session"])
    time.sleep(0.5)
    mark, before = screen.mark(), stack.command("gm-agents", op="calls")
    clicked = time.time()
    table(stack, "admin", "POST", "/scenes/le-quai/launch", json={"operation_id": str(uuid4()), "lang": "fr"})
    at, spoken = screen.wait(mark, "narration.published")
    staged_at, staged = screen.wait(mark, "scene.stage")
    assert max(at, staged_at) - clicked <= 1.0  # image, musique et narration sans attente (§7 : 1 s)
    time.sleep(1)  # un appel tardif au MJ IA serait compté
    assert stack.command("gm-agents", op="calls") == before  # aucun appel au MJ IA ni au modèle (PS-9)
    assert "Le quai craque sous vos pas" in json.dumps(spoken, ensure_ascii=False)  # la narration corrigée
    # Le MJ déclenche ensuite une réplique préparée de Yann, toujours sans IA (PS-11) : Yann compte comme joué.
    line = state["quai"][("npc_line", "npc/yann-le-passeur#1")]
    mark = screen.mark()
    table(stack, "admin", "POST", "/scenes/play", json={"operation_id": str(uuid4()), "element_id": line["id"], "lang": "fr"})
    said = screen.wait(mark, "narration.published")[1]["payload"]
    assert said["text"] == line["text"]["fr"] and said["prepared"]["voice"]
    stage = table(stack, "alice", "GET", "/scenes/stage").json()
    assert stage["music"]["license"]["license"] == "CC0-1.0"
    assert stage["image"]["element_id"] == state["quai"][("image", "main")]["id"]
    assert table(stack, "alice", "GET", picture).content == state["picture"]  # diffusée, l'image de la créatrice


# ---------------------------------------------------------------- critère 4
def test_4_pendant_que_le_mj_ia_reflechit_la_table_enchaine_les_textes_d_attente(stack):
    screen = state["screen"]
    stack.command("gm-agents", op="think", seconds=20)  # réflexion simulée de 20 s (§13)
    mark = screen.mark()
    sent = time.time()
    act(stack, "Je demande à Yann de nous faire traverser jusqu'au phare.")
    texts = [event["payload"] for _, event in screen.since(mark, "waiting.text")]
    stopped = screen.wait(mark, "waiting.stopped")[1]["payload"]["at"]
    narrated = screen.wait(mark, "agent.narration")[0]
    print("\nrecette : réflexion", round(stopped - sent, 1), "s ; premier texte à", round(texts[0]["at"] - sent, 2),
          "s du geste ;", len(texts), "textes ; écarts", [round(b["at"] - a["at"] - a["duration_ms"] / 1000, 2)
                                                       for a, b in zip(texts, texts[1:])])
    assert stopped - sent >= 19 and len(texts) >= 4
    # La musique de la scène joue tout du long (§7 : un son ou un texte) ; le premier texte d'attente suit le geste
    # dans les 2 s tolérées, puis jamais plus d'une seconde sans texte jusqu'à la réponse (PS-10).
    assert not screen.since(mark, "scene.stage")
    assert table(stack, "alice", "GET", "/scenes/stage").json()["music"]
    assert texts[0]["at"] - sent <= 2.0
    for previous, following in zip(texts, texts[1:]):
        assert following["at"] - (previous["at"] + previous["duration_ms"] / 1000) <= 1.0
    assert texts[-1]["at"] + texts[-1]["duration_ms"] / 1000 >= stopped - 1.0
    assert abs(stopped - narrated) <= 1.0  # les textes s'arrêtent dès la réponse du MJ IA
    ids = [text["element_id"] for text in texts]
    assert len(ids) == len(set(ids))  # aucun texte répété dans la session
    scene = {item["id"] for (kind, _), item in state["quai"].items() if kind == "waiting_text"}
    assert set(ids[:3]) == scene  # ceux de la scène d'abord, puis le stock de l'univers
    assert set(ids[3:]) <= {item["id"] for item in elements(stack, UNIVERSE).values()}


# ---------------------------------------------------------------- critère 5
def test_5_le_mj_humain_est_alerte_du_hors_scenario_et_l_improvisation_rejoint_l_univers(stack):
    gm, screen = Listener(stack, "admin", state["session"]), state["screen"]
    time.sleep(0.5)
    mark, seen = gm.mark(), screen.mark()
    table(stack, "admin", "POST", "/scenes/off-script", json={"operation_id": str(uuid4()), "off_script": True})
    gm.wait(mark, "scenario.off")
    time.sleep(0.5)
    assert not screen.since(seen, "scenario.off")  # l'alerte est pour le MJ seul
    ideas = table(stack, "admin", "GET", "/scenes/suggestions").json()
    assert {"npc/corentin-le-contrebandier", "npc/maelle-la-gardienne"} <= {item["id"] for item in ideas["npc"]}
    assert "location/taverne-du-noroit" in {item["id"] for item in ideas["location"]}
    assert "scene/le-phare" in {item["id"] for item in ideas["scene"]}
    assert "npc/yann-le-passeur" not in {item["id"] for item in ideas["npc"]}  # déjà joué dans le scénario
    made = table(stack, "admin", "POST", "/scenes/improvise", json={
        "operation_id": str(uuid4()), "type": "npc", "name": "Gwen la pêcheuse",
        "description": "Elle a vu des lanternes de contrebandiers sur les récifs.", "lang": "fr"}).json()
    gm.close()
    # Dans le Studio : le PNJ inventé est dans la version de la campagne, marqué « improvisé en partie ».
    studio = codex(stack, "GET", "/entities", params={"campaign_ref": state["campaign"], "types": "npc",
                                                      "improvised": "true", "limit": 200, "lang": "fr"}).json()["items"]
    found = next(item for item in studio if item["id"] == made["resource_id"])
    assert found["name"]["text"] == "Gwen la pêcheuse"
    marks = codex(stack, "GET", "/improvisations", params={"campaign_ref": state["campaign"], "limit": 50}).json()["items"]
    mark = next(item for item in marks if item["resource_id"] == made["resource_id"])  # mêmes lectures que le Studio
    assert mark["session_ref"] == "session/" + state["session"] and mark["author_kind"] == "human_gm"
    base = codex(stack, "GET", "/entities", params={"types": "npc", "limit": 200}).json()["items"]
    assert made["resource_id"] not in {item["id"] for item in base}  # la base de l'univers reste intacte


# ---------------------------------------------------------------- critère 6
def test_6_le_mj_ia_ramene_les_joueurs_au_scenario_apres_le_delai_regle(stack):
    screen = state["screen"]
    act(stack, "Je suis Gwen vers les récifs.")  # avant le délai : le MJ IA improvise, rien ne le ramène
    scenes = table(stack, "admin", "GET", "/scenes").json()
    assert scenes["off_script"]["active"] and not scenes["off_script"]["due"]
    # Le délai réglé (5 min) s'écoule : l'heure de début du hors scénario est reculée dans la base de la table.
    db = sqlite3.connect(stack.tmp / "table.sqlite")
    with db:
        (raw,) = db.execute("SELECT data FROM scenerecord WHERE session_id = ?", (state["session"],)).fetchone()
        data = json.loads(raw)
        data["off_since"] -= 6 * 60
        db.execute("UPDATE scenerecord SET data = ? WHERE session_id = ?", (json.dumps(data), state["session"]))
    db.close()
    assert table(stack, "admin", "GET", "/scenes").json()["off_script"]["due"]
    mark = screen.mark()
    act(stack, "Je fouille les rochers à la recherche des lanternes.")
    back = table(stack, "admin", "GET", "/scenes").json()
    assert not back["off_script"]["active"]  # le MJ IA a quitté seul le hors scénario (PS-16)
    # Il ramène les joueurs à la scène en cours, déjà jouée : rien n'est rediffusé, un événement du récit les y ramène.
    assert back["current"]["scene_id"] == "scene/le-quai" and not screen.since(mark, "scene.stage")
    told = [event["payload"]["data"]["text"] for _, event in screen.since(mark, "agent.narration")]
    assert any("ramène Elarion et ses compagnons vers Le quai" in text for text in told)
    screen.close()
    # Par rôle (§13) : rien de la scène du phare, jamais jouée, n'a atteint l'écran de la joueuse.
    unplayed = [item["text"]["fr"] for item in state["phare"].values() if item.get("text") and item["kind"] != "waiting_text"]
    seen = json.dumps([event for _, event in screen.events], ensure_ascii=False)
    assert unplayed and not any(text in seen for text in unplayed)
