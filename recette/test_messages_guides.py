"""Recette des messages d'erreur guidés : pannes simulées (CDC « Messages d'erreur guidés » v1.0, lot 5, §13 et critères
1 à 3 du §14).

Une partie de « Le Phare des Brumes » au MJ IA, sur la vraie pile (support/stack.py), jouée avec les clés Claude API de
deux membres : celle de l'hôte `admin`, puis celle d'`alice` en relève (fournisseurs d'IA en production, mode simulé :
le faux fournisseur réactif répond à la place d'Anthropic, tout le reste est le code de production). `alice` et `dave`
jouent ; l'hôte a désigné `dave` comme remplaçant. Les pannes sont simulées au plus près de leur source :

- fournisseur muet : les requêtes au modèle ne reçoivent jamais de réponse (`support/gm_agents.py`, `op: silent`) ;
- image en échec : le fournisseur d'images de rpg-media échoue (`support/media.py`, `RECETTE_IMAGES_EN_ECHEC`) ;
- connexion coupée : le WebSocket d'un joueur ou de l'hôte est fermé, puis rouvert avec `resume`.

Les tests se suivent : chacun reprend l'état laissé par le précédent. Ne jamais en lancer un seul avec `-k`.
"""
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import connect

from support.screen import Listener
from support.stack import ROOT, SERVICES, Stack, free_port, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, SLUG, UNIVERSE

MODE, MODEL = "claude_api", "claude-haiku-5-5"
KEY = "sk-ant-api03-recette-simulee-cle-de-test-5678"  # « valide » pour le faux « Tester » du hub (mode simulé)
WAITING_S, SILENCE_S = 2, 6  # vigie du tour de gm-agents (production : 10 s et 25 s), raccourcie pour la recette
PAUSE_S = 10  # délai de pause du tour réglé par l'hôte (défaut 60 s, minimum 10 s)
PROBE_TOKEN, API_TOKEN = "sonde-" + uuid4().hex, "api-" + uuid4().hex
REPORT = "Le narrateur s'est tu pendant mon tour."
PASSWORD = "A-private-long-password"  # comptes de la pile (support/hub.py, qu'on n'importe pas : il lance le hub)
CODE = re.compile(r"\b[a-z]+(?:_[a-z]+)+\b")  # un code d'erreur (`ai_gm_handed_over`) affiché tel quel
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    tmp = tmp_path_factory.mktemp("messages-guides")
    master = tmp / "cle-maitre" / "master.key"  # clé maître jetable des clés des membres, commune au hub et à gm-agents
    master.parent.mkdir(mode=0o700)
    master.write_bytes(base64.urlsafe_b64encode(os.urandom(32)))
    master.chmod(0o600)
    state["images"] = tmp / "images-en-echec"
    port = free_port()
    value = Stack(tmp, DATA["sounds"])
    value.env = {name: {"RPG_SANTE_TOKEN": PROBE_TOKEN} for name in SERVICES}
    value.env["hub"] |= {"HUB_PROVIDER_KEY_FILE": str(master), "RECETTE_FOURNISSEUR_SIMULE": "1",
                         "HUB_SANTE_URL": f"http://127.0.0.1:{port}", "HUB_SANTE_API_TOKEN": API_TOKEN}
    value.env["gm-agents"] |= {
        "LLM_PROVIDER": "none", "GM_AGENTS_FREE_ONLY": "false", "GM_AGENTS_PROVIDER_KEY_FILE": str(master),
        "RECETTE_FOURNISSEUR_SIMULE": "1", "MAX_TOKENS_PER_TURN": "150000", "MAX_TOKENS_PER_SESSION": "5000000",
        "LLM_WAITING_S": str(WAITING_S), "LLM_SILENCE_S": str(SILENCE_S)}
    value.env["media"] |= {"RECETTE_IMAGES_EN_ECHEC": str(state["images"])}
    # La relève annoncée par le remplaçant ne doit pas s'appliquer avant le retour de l'hôte (défaut 30 s).
    value.env["table"] |= {"TABLE_RELIEF_GRACE_S": "300"}
    collector = None
    try:
        value.start()
        collector = start_collector(value, tmp, port)
        yield value
    finally:
        state["stop"] = True
        for screen in state.get("screens", {}).values():
            screen.close()
        if collector is not None and collector.poll() is None:
            collector.terminate()
            collector.wait(timeout=10)
        value.stop()


def start_collector(stack, tmp, port):
    """Collecteur rpg-sante réel (support/sante.py), branché sur le hub comme en production : « journaux du moment »."""
    (tmp / "sante-data").mkdir()
    log = open(tmp / "sante.log", "w")
    stack.files.append(log)
    stack.logs["sante"], stack.urls["sante"] = tmp / "sante.log", f"http://127.0.0.1:{port}"
    collector = subprocess.Popen(
        [sys.executable, str(Path(__file__).parent / "support" / "sante.py"), str(port),
         f"http://127.0.0.1:{free_port()}/1/messages.json"],  # aucune alerte attendue : Pushover injoignable
        stdout=log, stderr=log, stdin=subprocess.DEVNULL, env={
            k: v for k, v in os.environ.items() if not k.startswith(("PYTHONPATH", "VIRTUAL_ENV"))} | {
            "SANTE_TARGETS": ",".join(f"rpg-{name}={url}" for name, url in stack.urls.items() if name in SERVICES),
            "RPG_SANTE_TOKEN": PROBE_TOKEN, "SANTE_API_TOKEN": API_TOKEN, "SANTE_DATA_DIR": str(tmp / "sante-data"),
            "SANTE_MEASURE_INTERVAL_S": "5", "SANTE_LOG_INTERVAL_S": "3",
            "PUSHOVER_APP_TOKEN": "a" + uuid4().hex[:29], "PUSHOVER_USER_KEY": "u" + uuid4().hex[:29]})
    end = time.monotonic() + 30
    while True:
        try:
            if httpx.get(stack.urls["sante"] + "/healthz", timeout=2, trust_env=False).status_code == 200:
                return collector
        except httpx.HTTPError:
            pass
        if time.monotonic() > end or collector.poll() is not None:
            pytest.fail("le collecteur n'a pas démarré : " + stack.log_tail("sante"))
        time.sleep(0.3)


# ---------------------------------------------------------------- appels
def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def codex(stack, method, path, user="admin", **kw):
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", stack.user_token(user, "codex"), **kw)


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def browser(stack, user):
    """Session du navigateur d'un membre sur le hub (cookie et CSRF) : « Mes fournisseurs d'IA », page admin."""
    cookie = stack.command("hub", op="cookie", user=user)
    client = httpx.Client(base_url=stack.urls["hub"], cookies={cookie["name"]: cookie["cookie"]}, timeout=30,
                          trust_env=False, headers={"Origin": stack.urls["hub"]})
    client.headers["X-CSRF-Token"] = client.get("/api/v1/auth/me").json()["csrf_token"]
    return client


def ok(response, *codes):
    assert response.status_code in (codes or (200,)), f"{response.request.method} {response.request.url.path} -> " \
                                                       f"{response.status_code} {response.text[:600]}"
    return response.json() if response.content else None


def silent(stack, calls):
    stack.command("gm-agents", op="silent", calls=calls)


def all_silences_spent(stack):
    """Chaque requête muette a frappé le tour visé : aucune ne reste pour une autre requête plus tard."""
    assert stack.command("gm-agents", op="silent")["left"] == 0


def op(**body):
    return {"operation_id": str(uuid4()), **body}


def command(stack, path, user="admin", expect=(200, 201, 202), **body):
    return table(stack, user, "POST", path, json={"operation_id": str(uuid4()), **body}, expect=expect)


def write(stack, method, path, body, user="admin"):
    """Commande de table de l'hôte, à la version courante de l'état."""
    version = table(stack, user, "GET", "/state").json()["version"]
    return table(stack, user, method, path, json={"operation_id": str(uuid4()), "expected_version": version, **body}).json()


def submit(stack, text, user="alice", **kw):
    return table(stack, user, "POST", "/actions", json={
        "operation_id": str(uuid4()), "character_ref": state["characters"][user], "text": text, "lang": "fr"},
        **({"expect": (202,)} | kw))


def finished(stack, action_id, user="alice", timeout=150.0):
    """L'action une fois terminée (le tour ne bloque jamais : la recette échoue s'il dure plus que `timeout`)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        value = table(stack, user, "GET", "/actions/" + action_id.removeprefix("action/")).json()
        if value["status"] in ("completed", "failed", "cancelled", "uncertain"):
            return value
        time.sleep(0.2)
    pytest.fail(f"tour bloqué : {action_id}")


def act(stack, text, user="alice"):
    value = finished(stack, submit(stack, text, user).json()["action_id"], user)
    assert value["status"] == "completed", value
    return value


def types(screen, mark):
    return [event["type"] for _, event in screen.since(mark)]


def payloads(screen, mark, kind):
    return [event.get("payload") or {} for _, event in screen.since(mark, kind)]


def present(stack):
    """Écrans ouverts : présence renouvelée au hub (un membre non vu depuis 90 s quitte la table)."""
    while not state.get("stop"):
        for user in ("alice", "dave"):
            hub(stack, user, "PUT", f"/api/v1/sessions/{state['session']}/presence",
                json={"character_ref": state["characters"][user]}, expect=None)
        hub(stack, "admin", "PUT", f"/api/v1/sessions/{state['session']}/presence", json={}, expect=None)
        for _ in range(30):
            if state.get("stop"):
                return
            time.sleep(1)


def screen(stack, user):
    state["screens"][user] = Listener(stack, user, state["session"])
    return state["screens"][user]


def disconnect(user):
    """Coupe l'écran d'un membre ; ses événements reçus restent relus par le test 11 (ME-3)."""
    closed = state["screens"].pop(user)
    closed.close()
    state.setdefault("closed", []).append((user, closed))


def seq(screen_):
    return max((event.get("seq") or 0 for _, event in screen_.events), default=0)


# ---------------------------------------------------------------- partie
def test_0_partie_au_mj_ia_avec_releve_et_remplacant(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    members = {user: browser(stack, user) for user in ("admin", "alice", "dave")}
    state["browsers"] = members
    for user in ("admin", "alice"):  # clé de l'hôte, puis celle d'alice en relève
        ok(members[user].put(f"/api/v1/me/ai-providers/{MODE}", json={"api_key": KEY}))
        ok(members[user].put("/api/v1/me/ai-limits", json={"session_usd": 1.0, "month_usd": 5.0}))
    lobby = ok(members["admin"].post("/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 2,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr",
        "ai": {"mode": MODE, "model": MODEL}}), 200, 201)
    state.update(session=lobby["session_id"].removeprefix("session/"), campaign=lobby["campaign_id"], characters={})
    stack.refresh_membership_tokens()
    for user, pregen in (("alice", "magicien-humain"), ("dave", "guerriere-naine")):
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        state["characters"][user] = hub(stack, user, "PUT", f"/api/v1/games/{state['session']}/seat",
                                        json={"pregen": pregen}).json()["character_ref"]
    games = f"/api/v1/games/{state['session']}"
    ok(members["admin"].put(games + "/ai", json={
        "mode": MODE, "model": MODEL, "provider_id": stack.hub["admin"],
        "fallback": [{"user_id": stack.hub["alice"], "mode": MODE, "model": MODEL}]}))
    for user in ("admin", "alice"):  # chaque payeur accepte la demande de l'hôte
        pending = [item for item in ok(members[user].get("/api/v1/me/ai-requests"))["items"]
                   if item.get("status") == "requested" and not item.get("closed")]
        assert pending, user
        for item in pending:
            ok(members[user].post("/api/v1/me/ai-requests/" + item["id"].removeprefix("provider-consent/"),
                                  json={"decision": "accept", "scope": "game"}))
    # ME-15 : remplaçant désigné à l'avance, au salon.
    hub(stack, "admin", "PUT", games + "/substitute", json={"user_id": stack.hub["dave"]})
    started = hub(stack, "admin", "POST", games + "/start").json()
    assert started["table"]["ai_gm"] == "connected", started["table"]
    threading.Thread(target=present, args=(stack,), daemon=True).start()
    state["screens"] = {}
    for user in ("admin", "alice", "dave"):
        screen(stack, user)
    act(stack, "Je descends sur le quai des brumes et je cherche Yann le passeur.")


# ---------------------------------------------------------------- fournisseur coupé (§13, ME-11)
def test_1_fournisseur_lent_message_d_attente_puis_nouvel_essai(stack):
    alice = state["screens"]["alice"]
    mark = alice.mark()
    silent(stack, 1)
    begin = time.monotonic()
    act(stack, "J'observe la brume qui monte du port.")
    seen = types(alice, mark)
    assert "agent.provider.waiting" in seen and "agent.provider.retrying" in seen, seen
    assert seen.index("agent.provider.waiting") < seen.index("agent.provider.retrying") < seen.index("agent.narration")
    assert all(not (p.get("data") or {}) for p in payloads(alice, mark, "agent.provider.waiting")
               + payloads(alice, mark, "agent.provider.retrying")), "trames d'attente vides pour les joueurs"
    assert "ai.provider_relief" not in seen and "agent.error" not in seen
    all_silences_spent(stack)
    state["waiting_turn_s"] = round(time.monotonic() - begin, 1)


def test_2_fournisseur_coupe_releve_vers_la_cle_d_alice_sans_blocage(stack):
    alice = state["screens"]["alice"]
    mark = alice.mark()
    silent(stack, 2)  # l'appel et son nouvel essai restent muets
    begin = time.monotonic()
    act(stack, "Je demande au passeur s'il a vu un navire cette nuit.")
    assert time.monotonic() - begin < 2 * SILENCE_S + 30  # jamais bloqué : deux silences, puis la relève répond
    all_silences_spent(stack)
    seen = types(alice, mark)
    assert {"agent.provider.waiting", "agent.provider.retrying", "ai.provider_relief"} <= set(seen), seen
    relief = payloads(alice, mark, "ai.provider_relief")[-1]
    relief = relief.get("data") or relief
    assert relief.get("outcome") == "key" and relief.get("member") == "alice", relief
    assert "agent.error" not in seen and "agent.narration" in seen


def test_3_l_hote_reessaie_en_un_clic(stack):
    alice, admin = state["screens"]["alice"], state["screens"]["admin"]
    mark, seen = alice.mark(), admin.mark()
    silent(stack, 1)
    first = submit(stack, "Je fouille la barque du passeur.").json()["action_id"]
    admin.wait(seen, "agent.provider.waiting", timeout=30)  # l'hôte voit le narrateur tarder
    retried = command(stack, "/console/ai/retry").json()
    original = finished(stack, first)
    assert original["status"] in ("cancelled", "failed"), original
    value = finished(stack, retried["retried"])  # la copie du tour, sous une nouvelle opération
    assert value["status"] == "completed", value
    state["retry"] = retried["retried"]
    all_silences_spent(stack)
    assert "agent.narration" in types(alice, mark)


def test_4_releve_epuisee_le_mj_humain_prend_la_main_puis_rend_au_mj_ia(stack):
    alice = state["screens"]["alice"]
    mark = alice.mark()
    silent(stack, 2)  # la clé d'alice, dernier maillon, se tait aussi : plus de relève
    rid = str(uuid4())
    begin = time.monotonic()
    action = submit(stack, "Je hèle le gardien du phare.").json()["action_id"]
    value = finished(stack, action)
    assert time.monotonic() - begin < 2 * SILENCE_S + 30  # la main passe à l'hôte sans attendre le délai de la table
    all_silences_spent(stack)
    assert value["status"] == "failed" and value.get("error_code") == "ai_gm_handed_over", value
    alice.wait(mark, "console.taken_over", timeout=15)  # l'hôte a la main (annoncé juste après la fin du tour)
    seen = types(alice, mark)
    relief = [p.get("data") or p for p in payloads(alice, mark, "ai.provider_relief")]
    assert any(r.get("outcome") == "human" for r in relief), relief
    assert "agent.error" not in seen  # la trame d'erreur reste au MJ ; le joueur lit un passage de main
    # L'hôte mène : l'action d'un joueur lui revient comme message (409 clair), jamais une panne.
    refused = submit(stack, "Je frappe à la porte.", expect=(409,), headers={"X-Request-ID": rid})
    assert refused.json()["error"]["code"] == "human_gm_control", refused.text
    state["refused_rid"] = rid
    command(stack, "/console/ai/resume")
    act(stack, "Je frappe à la porte du phare.")  # le MJ IA repart du fournisseur principal


def test_5_passer_a_la_releve_puis_reprendre_en_mj_humain_en_un_clic(stack):
    alice = state["screens"]["alice"]
    mark = alice.mark()
    silent(stack, 1)
    first = submit(stack, "Je monte l'escalier du phare.").json()["action_id"]
    alice.wait(mark, "agent.provider.waiting", timeout=30)
    relieved = command(stack, "/console/ai/relieve").json()
    assert relieved["outcome"] == "key", relieved
    assert finished(stack, first)["status"] in ("cancelled", "failed")
    assert finished(stack, relieved["retried"])["status"] == "completed"  # rejoué avec la clé suivante
    state["relieve"] = relieved["retried"]
    all_silences_spent(stack)
    relief = [p.get("data") or p for p in payloads(alice, mark, "ai.provider_relief")]
    assert any(r.get("outcome") == "key" and r.get("member") == "alice" for r in relief), relief
    # « Reprendre en MJ humain », puis retour au MJ IA.
    mark = alice.mark()
    table(stack, "admin", "POST", "/console/ai/take-over", json=op())
    alice.wait(mark, "console.taken_over", timeout=10)
    command(stack, "/console/ai/resume")
    act(stack, "Je regarde par la fenêtre du phare.")


# ---------------------------------------------------------------- image en échec (§13, ME-12)
def test_6_image_en_echec_visuel_de_remplacement_puis_vraie_image(stack):
    alice = state["screens"]["alice"]
    state["images"].write_text("1")  # la prochaine image du fournisseur échoue
    job = stack.api("media", "POST", "/api/v1/images", stack.user_token("admin", "media"), json={
        "image": {"type": "scene", "prompt": "Le phare dans la brume, au crépuscule", "width": 512, "height": 288,
                  "lang": "fr"}, "provider": "fake-image", "campaign_ref": state["campaign"],
        "universe_ref": "codex:" + UNIVERSE}, expect=(200, 202)).json()
    failed = stack.api("media", "GET", f"/api/v1/jobs/{job['id'].rsplit('/', 1)[-1]}", stack.user_token("admin", "media"),
                       params={"wait_seconds": 20}).json()
    assert failed["status"] == "failed", failed
    mark = alice.mark()
    receipt = command(stack, "/media", job_ref="media:job/" + job["id"].rsplit("/", 1)[-1], kind="scene",
                      visibility="public").json()
    pending = receipt["pending_id"]
    _, shown = alice.wait(mark, "media.pending", timeout=10)
    assert shown["payload"]["pending_id"] == pending  # visuel de remplacement sur les écrans
    _, published = alice.wait(mark, "media.published", timeout=90,
                              where=lambda event: (event.get("payload") or {}).get("pending_id") == pending)
    assert published["payload"]["asset_ref"].startswith("media:asset/"), published  # la vraie image, regénérée
    assert not [p for p in table(stack, "alice", "GET", "/media").json().get("pending") or []
                if p.get("pending_id") == pending]
    assert "media.dropped" not in types(alice, mark)


# ---------------------------------------------------------------- joueur déconnecté pendant son tour (§13, ME-13, ME-14)
def tokens(stack):
    value = table(stack, "admin", "GET", "/state").json().get("tokens") or {}
    return list(value.values()) if isinstance(value, dict) else value


def active(stack):
    return (table(stack, "admin", "GET", "/state").json().get("combat") or {}).get("active_token_id")


def test_7_joueur_deconnecte_pendant_son_tour_pause_retour_puis_tour_passe(stack):
    ok_settings = table(stack, "admin", "PATCH", "/console/settings", json=op(turn_pause_seconds=PAUSE_S))
    assert ok_settings.status_code == 200
    write(stack, "PATCH", "/map", {"map": {"width": 20, "height": 10}})
    for index, user in enumerate(("alice", "dave")):
        write(stack, "POST", "/tokens", {"source_ref": state["characters"][user], "name": {"fr": user}, "x": 1,
                                         "y": 4 + index, "visibility": "public"})
    ids = {t["source_ref"]: t["id"] for t in tokens(stack)}
    mine = ids[state["characters"]["alice"]]
    write(stack, "POST", "/combat/start", {"token_ids": list(ids.values())})
    for _ in range(3):
        if active(stack) == mine:
            break
        write(stack, "POST", "/combat/next", {})
    assert active(stack) == mine
    dave = state["screens"]["dave"]
    # 1. alice perd sa connexion pendant son tour, puis revient avant le délai : pause, puis reprise.
    mark = dave.mark()
    disconnect("alice")
    _, paused = dave.wait(mark, "turn.paused", timeout=15)
    assert paused["payload"]["token_id"] == mine and paused["payload"]["seconds"] == PAUSE_S
    alice = screen(stack, "alice")
    _, resumed = dave.wait(mark, "turn.resumed", timeout=10)
    assert resumed["payload"]["reason"] == "back" and active(stack) == mine
    # 2. Elle reperd sa connexion et ne revient pas : au bout du délai, la table passe son tour.
    last = seq(alice)
    mark = dave.mark()
    disconnect("alice")
    _, paused = dave.wait(mark, "turn.paused", timeout=15)
    begin = time.monotonic()
    _, resumed = dave.wait(mark, "turn.resumed", timeout=PAUSE_S + 20)
    assert resumed["payload"]["reason"] == "passed", resumed
    assert PAUSE_S - 1 <= time.monotonic() - begin <= PAUSE_S + 10
    assert active(stack) == ids[state["characters"]["dave"]]
    # 3. Reconnexion automatique (reprise après le dernier événement vu) : elle retrouve tout là où elle en était.
    ws = connect(stack.urls["table"].replace("http:", "ws:") + f"/api/v1/sessions/{state['session']}/ws",
                 additional_headers={"Authorization": "Bearer " + stack.user_token("alice", "table")},
                 subprotocols=["rpg-table.v1"])
    try:
        ws.send(json.dumps({"v": 1, "type": "resume", "request_id": str(uuid4()), "payload": {"after_seq": last}}))
        frames, end = [], time.monotonic() + 10
        while time.monotonic() < end:
            try:
                frames.append(json.loads(ws.recv(timeout=1)))
            except TimeoutError:
                if any(f["type"] == "state.snapshot" for f in frames):
                    break
    finally:
        ws.close()
    snapshot = next(f for f in frames if f["type"] == "state.snapshot")["payload"]
    snapshot = snapshot.get("state") or snapshot
    assert (snapshot.get("combat") or {}).get("active_token_id") == ids[state["characters"]["dave"]]
    replayed = [f for f in frames if (f.get("seq") or 0) > last]
    assert replayed, [f["type"] for f in frames]  # les événements manqués pendant la coupure
    screen(stack, "alice")
    write(stack, "POST", "/combat/end", {})


# ---------------------------------------------------------------- hôte déconnecté (§13, ME-15)
def stand_in_is(screen_, mark, who, timeout=15):
    return screen_.wait(mark, "presence.updated", timeout=timeout,
                        where=lambda event: (event.get("payload") or {}).get("stand_in", "absent") == who)


def test_8_hote_deconnecte_le_remplacant_tient_ses_boutons_puis_les_rend(stack):
    # Ordre de relève fixé par l'hôte : c'est le MJ suivant que le remplaçant pourra annoncer.
    table(stack, "admin", "PUT", "/console/relief", json=op(order=[{"kind": "human", "subject": stack.hub["admin"]}]))
    alice, dave = state["screens"]["alice"], state["screens"]["dave"]
    mark, seen = dave.mark(), alice.mark()
    disconnect("admin")
    stand_in_is(dave, mark, stack.hub["dave"])
    stand_in_is(alice, seen, stack.hub["dave"])  # tous les écrans savent l'hôte absent (message `host_away`)
    # Le remplaçant désigné peut relancer la préparation de l'hôte et annoncer la relève ; un autre joueur, non.
    assert table(stack, "alice", "POST", "/console/relief/announce", json=op(), expect=None).status_code == 403
    announced = table(stack, "dave", "POST", "/console/relief/announce", json=op(), expect=None)
    assert announced.status_code in (200, 202), announced.text
    assert table(stack, "dave", "POST", "/prepare", json={"lang": "fr"}, expect=None).status_code in (200, 202)
    assert table(stack, "alice", "POST", "/prepare", json={"lang": "fr"}, expect=None).status_code == 403
    # L'hôte revient : les boutons lui reviennent, le remplaçant ne les a plus.
    mark = dave.mark()
    screen(stack, "admin")
    stand_in_is(dave, mark, None)
    table(stack, "admin", "POST", "/console/relief/decision", json=op(decision="cancel"))
    assert table(stack, "dave", "POST", "/console/relief/announce", json=op(), expect=None).status_code == 403
    assert table(stack, "dave", "POST", "/prepare", json={"lang": "fr"}, expect=None).status_code == 403
    act(stack, "Je redescends l'escalier du phare.")  # la partie continue


# ---------------------------------------------------------------- « Signaler un problème » (§13, ME-8 à ME-10)
def test_9_un_signalement_arrive_dans_la_page_admin_avec_les_journaux_du_moment(stack):
    sent = table(stack, "alice", "POST", "/reports", json={"screen": "player", "text": REPORT,
                                                           "request_id": state["refused_rid"]}, expect=(202,))
    assert "error" not in sent.text
    admin = state["browsers"]["admin"]
    group = next(g for g in ok(admin.get("/api/v1/admin/health/reports"))["groups"]
                 if g["session_id"] in (state["session"], "session/" + state["session"]))
    item = next(i for i in group["items"] if i["text"] == REPORT)
    assert item["username"] == "alice" and item["screen"] == "player" and item["request_id"] == state["refused_rid"]
    assert item["logs"].get("request_id") == state["refused_rid"], item["logs"]
    # « Journaux du moment » : le filtre du signalement, appliqué aux journaux du collecteur.
    end, rows = time.monotonic() + 30, []
    while time.monotonic() < end and not rows:
        rows = (admin.get("/api/v1/admin/health/logs", params=item["logs"]).json() or {}).get("items") or []
        time.sleep(1)
    assert rows and all(row.get("request_id") == state["refused_rid"] for row in rows), rows[:3]
    assert {row.get("service") for row in rows} & {"rpg-table", "table"}, rows[:3]
    # Réservé à l'admin : ni joueur, ni jeton Bearer.
    assert state["browsers"]["alice"].get("/api/v1/admin/health/reports").status_code in (401, 403)
    assert hub(stack, "admin", "GET", "/api/v1/admin/health/reports", expect=None).status_code in (401, 403)
    state["report_logs"] = len(rows)


# ---------------------------------------------------------------- §13 dans un vrai navigateur
def test_10_parcours_navigateur_attente_image_et_passage_de_main(stack):
    sync_api = pytest.importorskip("playwright.sync_api")
    if not (ROOT / "rpg-hub" / "frontend" / "dist" / "index.html").exists():
        pytest.skip("pages du hub non construites (rpg-hub/frontend : npm run build)")
    pages = state["pages"] = {"alice": [], "admin": []}

    def read(player, host):
        pages["alice"].append(player.inner_text("body"))
        pages["admin"].append(host.inner_text("body"))
    with sync_api.sync_playwright() as p:
        browser_ = p.chromium.launch(headless=True, chromium_sandbox=False)
        try:
            player, host = open_table(browser_, stack, "alice"), open_table(browser_, stack, "admin")
            # Fournisseur lent : message dans l'univers chez le joueur et l'hôte, puis la narration.
            silent(stack, 1)
            action = submit(stack, "Je contemple la mer depuis le quai.").json()["action_id"]
            for page in (player, host):
                page.get_by_text("Le narrateur reprend son souffle").first.wait_for(timeout=20000)
            read(player, host)
            assert finished(stack, action)["status"] == "completed"
            # Image en échec : visuel de remplacement, puis la vraie image.
            state["images"].write_text("1")
            job = stack.api("media", "POST", "/api/v1/images", stack.user_token("admin", "media"), json={
                "image": {"type": "scene", "prompt": "Le quai sous la pluie", "width": 512, "height": 288, "lang": "fr"},
                "provider": "fake-image", "campaign_ref": state["campaign"], "universe_ref": "codex:" + UNIVERSE},
                expect=(200, 202)).json()
            command(stack, "/media", job_ref="media:job/" + job["id"].rsplit("/", 1)[-1], kind="scene", visibility="public")
            waiting = player.get_by_text("La scène se dessine encore dans la brume").first
            waiting.wait_for(timeout=20000)
            read(player, host)
            waiting.wait_for(state="hidden", timeout=90000)
            # Plus de relève : le MJ IA passe la main ; le joueur et l'hôte lisent un message guidé, jamais un code.
            # Depuis le test 5, la partie joue avec la clé d'alice (« Reprendre en MJ humain » puis reprise ne ramène pas
            # une clé relevée) : son appel et son nouvel essai muets suffisent à épuiser la relève.
            silent(stack, 2)
            action = submit(stack, "Je cours vers le phare.").json()["action_id"]
            assert finished(stack, action)["status"] == "failed"
            all_silences_spent(stack)
            player.get_by_text("Le MJ IA a passé la main").first.wait_for(timeout=20000)
            read(player, host)
            command(stack, "/console/ai/resume")
            act(stack, "Je reprends mon souffle au pied du phare.")
            read(player, host)
        finally:
            browser_.close()


def open_table(browser_, stack, user):
    """Navigateur d'un membre connecté au hub par sa page de connexion, puis entré à la table par le consentement SSO."""
    page = browser_.new_context(viewport={"width": 1180, "height": 900}, locale="fr-FR").new_page()
    page.goto(stack.urls["hub"] + "/login")
    page.get_by_label("Identifiant", exact=True).fill(user)
    page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Se connecter", exact=True).click()
    page.get_by_role("heading", name=f"Bonjour, {user}.").wait_for()
    page.goto(f"{stack.urls['table']}/sessions/{state['session']}")
    try:
        page.get_by_role("button", name="Rejoindre la session").click(timeout=15000)
    except Exception:  # noqa: BLE001 - déjà entré : pas de consentement à donner
        pass
    page.get_by_role("button", name="Signaler un problème").first.wait_for(timeout=30000)
    return page


# ---------------------------------------------------------------- ME-3 : aucun code ni trace à l'écran
def catalogue():
    data = json.loads((ROOT / "rpg-table" / "frontend" / "src" / "guided" / "catalogue.json").read_text(encoding="utf-8"))
    cases = data.get("cases", data)
    return {code for case in (cases.values() if isinstance(cases, dict) else cases) for code in case.get("codes", [])}


def test_11_aucune_panne_ne_montre_de_code_ni_de_trace_au_joueur_ou_a_l_hote(stack):
    known, checked = catalogue(), set()
    for user, screen_ in [*state["screens"].items(), *state.get("closed", [])]:
        for _, event in screen_.events:
            text = json.dumps(event, ensure_ascii=False)
            assert "Traceback" not in text and 'File "' not in text, (user, text[:300])
            payload = event.get("payload") or {}
            data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
            codes = [value for key in ("code", "error_code") for value in (payload.get(key), data.get(key)) if value]
            for code in codes:  # chaque code reçu devient un cas du catalogue (texte guidé), jamais affiché tel quel
                assert code in known, (user, event["type"], code)
                checked.add(code)
    assert "ai_gm_handed_over" in checked, checked  # les pannes de la recette ont bien porté des codes jusqu'aux écrans
    if "pages" not in state:
        pytest.fail("écrans réels non relus : le parcours navigateur (test 10) a été ignoré")
    for user, texts in state.get("pages", {}).items():  # ce que les écrans ont vraiment affiché (test 10)
        for text in texts:
            assert not CODE.search(text) and "Traceback" not in text and "HTTP" not in text, (user, CODE.search(text))
    print("\nrecette messages guidés : tour avec attente", state.get("waiting_turn_s"), "s ; copie réessayée",
          state.get("retry"), "; copie après relève", state.get("relieve"), "; journaux du signalement",
          state.get("report_logs"), "; écrans relus", {user: len(texts) for user, texts in state.get("pages", {}).items()})
