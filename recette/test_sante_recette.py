"""Recette de la page santé, lot 6 (CDC « Page santé de la plateforme » v1.0, §13 et critères 1 à 4 du §14).

Les sept services sont réels (support/stack.py), le collecteur rpg-sante aussi (support/sante.py), branché sur le hub
comme en production (`HUB_SANTE_URL`, `HUB_SANTE_API_TOKEN`) ; la table relaie le voyant du hub. Seuls sont factices :
le modèle de langue, Pushover (un serveur local qui note chaque notification) et la lenteur de rpg-media (un relais qui
retarde ses réponses). La collecte tourne toutes les 5 s au lieu de 30 s ; les seuils (2 minutes, 1 minute, 1 s) sont
ceux de production. Les tests se suivent dans l'ordre du parcours ; la panne dure environ 4 minutes de temps réel.
"""
import json
import os
import re
import sqlite3
import subprocess
import sys
import threading
from contextlib import contextmanager
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import SERVICES, Stack, free_port, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, UNIVERSE, codex, creator, hub, prepare_until_ready, state, table

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sante"))
from rpg_sante.stockage import Stockage  # noqa: E402

PASSWORD = "A-private-long-password"  # mot de passe des comptes du hub de recette (support/hub.py)
SECRET_TEXT = "SENTINELLE-texte-de-la-joueuse"
# Secrets de la recette : aucun ne doit apparaître dans un journal ni dans la base du collecteur.
PROBE_TOKEN, API_TOKEN = "sonde-" + uuid4().hex, "api-" + uuid4().hex
PUSHOVER_APP, PUSHOVER_USER = "a" + uuid4().hex[:29], "u" + uuid4().hex[:29]
LIMITS = {"session_usd": 4183.29, "month_usd": 6271.47}  # plafonds d'IA de la joueuse (montants privés)
GAME = "Le Phare des Brumes"
SLOW_MEDIA = "Les images et les voix sont lentes en ce moment."
NOTICE = "Maintenance ce soir à 21 h"
recette = {}


class FakePushover(BaseHTTPRequestHandler):
    """Faux api.pushover.net : note chaque notification (titre, message, priorité, clés reçues) et répond comme Pushover."""
    received = []

    def do_POST(self):
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
        self.received.append((time.monotonic(), form))
        body = json.dumps({"status": 1, "request": str(uuid4())}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


class SlowRelay(BaseHTTPRequestHandler):
    """Relais du collecteur vers rpg-media : retarde chaque réponse de `delay` secondes (lenteur simulée des images)."""
    target, delay = "", 0.0

    def do_GET(self):
        time.sleep(SlowRelay.delay)
        request = urllib.request.Request(SlowRelay.target + self.path, headers={
            k: v for k, v in self.headers.items() if k.lower() in ("accept", "x-sante-token")})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=10) as response:
                status, body = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, body = error.code, b""
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        pass


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    tmp = tmp_path_factory.mktemp("sante-recette")
    port = free_port()
    pushover, relay = serve(FakePushover), serve(SlowRelay)
    value = Stack(tmp, DATA["sounds"])
    value.env = {name: {"RPG_SANTE_TOKEN": PROBE_TOKEN} for name in SERVICES}
    value.env["hub"] |= {"HUB_SANTE_URL": f"http://127.0.0.1:{port}", "HUB_SANTE_API_TOKEN": API_TOKEN}
    collector = None
    try:
        value.start()
        SlowRelay.target = value.urls["media"]
        targets = {f"rpg-{name}": value.urls[name] for name in SERVICES} | {
            "rpg-media": f"http://127.0.0.1:{relay.server_address[1]}"}
        (tmp / "sante-data").mkdir()
        log = open(tmp / "sante.log", "w")
        collector = subprocess.Popen(
            [sys.executable, str(Path(__file__).parent / "support" / "sante.py"), str(port),
             f"http://127.0.0.1:{pushover.server_address[1]}/1/messages.json"],
            stdout=log, stderr=log, stdin=subprocess.DEVNULL, env={
                k: v for k, v in os.environ.items() if not k.startswith(("PYTHONPATH", "VIRTUAL_ENV"))} | {
                "SANTE_TARGETS": ",".join(f"{name}={url}" for name, url in targets.items()),
                "RPG_SANTE_TOKEN": PROBE_TOKEN, "SANTE_API_TOKEN": API_TOKEN, "SANTE_DATA_DIR": str(tmp / "sante-data"),
                "SANTE_MEASURE_INTERVAL_S": "5", "SANTE_LOG_INTERVAL_S": "3",
                "PUSHOVER_APP_TOKEN": PUSHOVER_APP, "PUSHOVER_USER_KEY": PUSHOVER_USER})
        value.logs["sante"], value.urls["sante"], value.files = tmp / "sante.log", f"http://127.0.0.1:{port}", [*value.files, log]
        recette.update(collector=collector, db=tmp / "sante-data" / "sante.sqlite")
        end = time.monotonic() + 30
        while True:
            try:
                if httpx.get(value.urls["sante"] + "/healthz", timeout=2, trust_env=False).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > end or collector.poll() is not None:
                pytest.fail("le collecteur n'a pas démarré : " + value.log_tail("sante"))
            time.sleep(0.3)
        yield value
    finally:
        if collector is not None and collector.poll() is None:
            collector.terminate()
            collector.wait(timeout=10)
        value.stop()
        pushover.shutdown()
        relay.shutdown()


# ---------------------------------------------------------------- aides
def light(stack, user="alice"):
    """Voyant des membres, tel que le hub le donne à un compte connecté."""
    return stack.api("hub", "GET", "/api/v1/health/status", stack.user_token(user, "hub")).json()


def wait_light(stack, level, timeout, where=lambda body: True):
    end, seen = time.monotonic() + timeout, None
    while time.monotonic() < end:
        seen = light(stack)
        if seen["level"] == level and where(seen):
            return seen
        time.sleep(2)
    pytest.fail(f"voyant {level} attendu : {json.dumps(seen, ensure_ascii=False)}")


@contextmanager
def browser(stack, user):
    """Session navigateur d'un membre (cookie) et son jeton CSRF, comme la page du hub."""
    cookie = stack.command("hub", op="cookie", user=user)
    with httpx.Client(base_url=stack.urls["hub"], cookies={cookie["name"]: cookie["cookie"]}, timeout=30,
                      trust_env=False, headers={"Origin": stack.urls["hub"]}) as client:
        client.headers["X-CSRF-Token"] = client.get("/api/v1/auth/me").json()["csrf_token"]
        yield client


def pushes():
    return [form for _, form in FakePushover.received]


# ---------------------------------------------------------------- critère 1 : voyant juste, lenteur simulée
def test_1_le_voyant_passe_a_l_orange_sur_lenteur_simulee_des_images(stack):
    with browser(stack, "alice") as alice:  # plafonds d'IA privés : ne doivent apparaître dans aucun journal (test 5)
        assert alice.put("/api/v1/me/ai-limits", json=LIMITS).status_code == 200
    wait_light(stack, "green", 60)
    SlowRelay.delay = 1.5
    try:
        slow = wait_light(stack, "orange", 60)
    finally:
        SlowRelay.delay = 0.0
    assert slow["message"] == {"fr": SLOW_MEDIA, "en": "Images and voices are slow right now."}
    wait_light(stack, "green", 60)
    assert pushes() == []  # une lenteur passagère n'est pas une alerte


# ---------------------------------------------------------------- critère 1 : message manuel
def test_2_le_message_manuel_de_l_admin_s_affiche_aux_membres(stack):
    ends = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    with browser(stack, "admin") as admin:
        assert admin.put("/api/v1/admin/health/notice", json={"text": NOTICE, "ends_at": ends}).status_code == 200
    seen = wait_light(stack, "green", 20, where=lambda body: body.get("notice"))
    assert seen["notice"]["text"] == NOTICE


# ---------------------------------------------------------------- critères 2 et 3 : panne simulée de gm-agents en partie
def test_3_panne_de_gm_agents_en_partie_alerte_voyant_et_diagnostic(stack):
    stack.api("codex", "POST", "/api/v1/universes", creator(stack), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", "data": {}, **entity})
    prepare_until_ready(stack)
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 1,
        "scenario": {"id": "codex:" + SCENARIO, "name": GAME}, "lang": "fr"}).json()
    session = lobby["session_id"].removeprefix("session/")
    state.update(session=session)
    stack.refresh_membership_tokens()
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    character = hub(stack, "alice", "PUT", f"/api/v1/games/{session}/seat", json={"pregen": "magicien-humain"}).json()["character_ref"]
    assert hub(stack, "admin", "POST", f"/api/v1/games/{session}/start").json()["state"] == "running"
    time.sleep(6)  # une passe du collecteur voit la partie en cours au hub

    # La joueuse reste à la table pendant toute la panne : sa présence au hub (fenêtre de 90 s) est renouvelée comme
    # le fait son navigateur, sinon la table ferme son écran.
    present = threading.Event()

    def presence():
        while not present.wait(30):
            hub(stack, "alice", "PUT", f"/api/v1/sessions/{session}/presence", json={"character_ref": character})

    hub(stack, "alice", "PUT", f"/api/v1/sessions/{session}/presence", json={"character_ref": character})
    threading.Thread(target=presence, daemon=True).start()
    screen = Listener(stack, "alice", session)
    try:
        # Le voyant arrive sur l'écran de la table avant tout le reste, sans détail admin ; le message manuel suit à la
        # lecture suivante du hub par la table (toutes les 30 s).
        screen.wait(0, "session.ready", timeout=20)
        assert screen.events[0][1]["type"] == "health.status"
        notice = screen.wait(0, "health.status", timeout=45, where=lambda event: event["payload"]["notice"])[1]
        assert set(notice["payload"]) == {"level", "message", "notice"} and notice["payload"]["notice"]["text"] == NOTICE

        stack.kill("gm-agents")
        down = time.monotonic()
        mark, rid = screen.mark(), str(uuid4())
        screen.ws.send(json.dumps({"v": 1, "type": "action.submit", "request_id": rid, "payload": {
            "operation_id": str(uuid4()), "character_ref": character, "text": "Je salue Yann. " + SECRET_TEXT, "lang": "fr"}}))
        recette.update(request_id=rid, session=session)
        ack = screen.wait(mark, "ack", where=lambda event: event["request_id"] == rid)[1]["payload"]

        orange = wait_light(stack, "orange", 60)
        assert orange["message"]["fr"] == "Le MJ IA est lent en ce moment.", orange  # en échec depuis moins de 2 min
        red = wait_light(stack, "red", 150)
        assert red["message"] == {"fr": "Le MJ IA est indisponible pour le moment.",
                                  "en": "The AI game master is unavailable for now."}
        assert red["notice"]["text"] == NOTICE
        red_at = time.monotonic() - down
        # La table relaie le rouge à l'écran de la joueuse (lecture du hub toutes les 30 s).
        screen.wait(mark, "health.status", timeout=60, where=lambda event: event["payload"]["level"] == "red")

        # Une seule alerte urgente, 2 à 3 minutes après le début de la panne, avec le nom de la partie.
        end = down + 200
        while not FakePushover.received and time.monotonic() < end:
            time.sleep(1)
        assert FakePushover.received, "aucune alerte Pushover"
        alert_at, alert = FakePushover.received[0][0] - down, FakePushover.received[0][1]
        print(f"\nrecette santé : orange puis rouge à {red_at:.0f} s, alerte Pushover à {alert_at:.0f} s")
        assert 120 <= alert_at <= 180, alert_at
        assert alert["title"] == "URGENT — rpg-gm-agents ne répond plus" and alert["priority"] == "1", alert
        assert f"« {GAME} »" in alert["message"], alert
        assert (alert["token"], alert["user"]) == (PUSHOVER_APP, PUSHOVER_USER)

        # Diagnostic depuis la page admin : gm-agents rouge, puis l'action de la joueuse suivie par son identifiant.
        with browser(stack, "admin") as admin:
            overview = admin.get("/api/v1/admin/health/overview").json()
            assert overview["collector"] == "ok"
            assert overview["status"]["services"]["rpg-gm-agents"]["level"] == "red", overview["status"]
            gm = next(item for item in overview["services"] if item["service"] == "rpg-gm-agents")
            assert gm["level"] == "red" and gm["reason"] == "sans réponse depuis 2 minutes"
            traced = admin.get("/api/v1/admin/health/logs", params={"request_id": rid}).json()["items"]
            by_session = admin.get("/api/v1/admin/health/logs", params={
                "session_id": session, "level": "warning"}).json()["items"]
        print("recette santé : lignes de l'action", json.dumps(
            [{k: row.get(k) for k in ("service", "level", "event", "error_type", "error_code", "status")} for row in traced],
            ensure_ascii=False))
        command = next(row for row in traced if row["service"] == "rpg-table" and row["event"] == "ws.command")
        assert command["type"] == "action.submit" and command["session_id"] == session
        assert command["user_id"] == stack.hub["alice"]
        # La cause : l'appel de la table à gm-agents a échoué, puis l'action est restée sans résultat.
        cause = next(row for row in traced if row["event"] == "upstream.failed")
        assert cause["service"] == "rpg-table" and cause["level"] == "WARNING" and cause["upstream"] == "rpg-gm-agents"
        failed = next(row for row in traced if row["event"] == "agent.action_failed")
        assert failed["action_id"] == ack["action_id"] and failed["session_id"] == session and failed["level"] == "ERROR"
        assert any(row["event"] == "agent.action_failed" for row in by_session)  # aussi en filtrant sur la partie
        action = table(stack, "alice", "GET", "/actions/" + ack["action_id"].removeprefix("action/")).json()
        assert action["status"] != "completed", action

        # Retour à la normale : gm-agents relancé, une seule notification de retour, puis le voyant redevient vert.
        stack.restart("gm-agents")
        back = time.monotonic()
        end = back + 150
        while len(FakePushover.received) < 2 and time.monotonic() < end:
            time.sleep(1)
        assert len(FakePushover.received) >= 2, pushes()
        resolved = FakePushover.received[1][1]
        print(f"recette santé : retour à la normale annoncé {FakePushover.received[1][0] - back:.0f} s après la relance")
        assert resolved["title"] == "Retour à la normale" and resolved["priority"] == "0"
        assert resolved["message"].startswith("rpg-gm-agents ne répond plus : résolu après "), resolved
        wait_light(stack, "green", 60)
        screen.wait(mark, "health.status", timeout=60, where=lambda event: event["payload"]["level"] == "green")
    finally:
        present.set()
        screen.close()
    time.sleep(15)  # trois passes de plus : rien d'autre n'est envoyé
    assert [form["title"] for form in pushes()] == ["URGENT — rpg-gm-agents ne répond plus", "Retour à la normale"]


# ---------------------------------------------------------------- SA-4 : compte non admin refusé partout
def test_4_un_compte_non_admin_n_accede_a_rien_de_la_page_admin(stack):
    ends = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    admin_routes = ("/api/v1/admin/health/overview", "/api/v1/admin/health/logs")
    with browser(stack, "alice") as alice:
        for route in admin_routes:
            assert alice.get(route).status_code == 403, route
        assert alice.put("/api/v1/admin/health/notice", json={"text": "piraté", "ends_at": ends}).status_code == 403
        assert alice.delete("/api/v1/admin/health/notice").status_code == 403
        page = alice.get("/admin/sante")
        assert "rpg-gm-agents" not in page.text and "sans réponse" not in page.text  # page sans donnée : « Page introuvable »
    for user in ("alice", "admin"):  # un jeton, même celui de l'admin, n'ouvre pas la page admin
        for route in admin_routes:
            r = stack.api("hub", "GET", route, stack.user_token(user, "hub"), expect=None)
            assert r.status_code == 403, (user, route, r.status_code)
    for route in admin_routes:
        assert httpx.get(stack.urls["hub"] + route, trust_env=False).status_code == 401
    # Le collecteur n'a aucune route ouverte sans son jeton (seul le hub le lit).
    for token in (None, stack.user_token("alice", "hub"), PROBE_TOKEN):
        r = httpx.get(stack.urls["sante"] + "/api/v1/logs", trust_env=False,
                      headers={"Authorization": "Bearer " + token} if token else {})
        assert r.status_code == 401
    # MCP : aucun outil du hub ne donne la santé, les journaux ou l'admin.
    tools = httpx.post(stack.urls["hub"] + "/mcp", trust_env=False, timeout=30, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}, headers={
        "Authorization": "Bearer " + stack.user_token("alice", "hub"), "Accept": "application/json, text/event-stream"})
    names = [tool["name"] for tool in tools.json()["result"]["tools"]]
    assert names and not [name for name in names if re.search(r"health|sante|admin|alert|status", name)], names
    # WebSocket : la table n'a envoyé que le voyant (niveau, phrase, message manuel), vérifié au test 3.


# ---------------------------------------------------------------- §13 : aucun secret dans les journaux
def test_5_aucun_journal_ne_contient_une_cle_un_mot_de_passe_ou_une_limite_de_joueur(stack):
    rid = recette["request_id"]
    with sqlite3.connect(recette["db"]) as db:
        stored = "\n".join(str(row) for table_name in ("logs", "measures", "alerts")
                           for row in db.execute(f"SELECT * FROM {table_name}"))
    assert rid in stored  # la base du collecteur contient bien l'action de la joueuse, sans ses secrets
    sources = {name: stack.logs[name].read_text(errors="replace") for name in [*SERVICES, "sante"]} | {"collecteur": stored}
    forbidden = [PASSWORD, SECRET_TEXT, PROBE_TOKEN, API_TOKEN, PUSHOVER_APP, PUSHOVER_USER]
    amounts = re.compile("|".join(rf"(?<![\d.]){re.escape(str(value))}(?!\d)" for value in LIMITS.values()))
    for name, text in sources.items():
        for value in forbidden:
            assert value not in text, (name, value[:12])
        assert not amounts.search(text), (name, "plafond d'IA")
        assert not re.search(r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.", text), name  # aucun jeton JWT


# ---------------------------------------------------------------- critère 4 : 14 jours détaillés, 60 jours compressés
def test_6_apres_14_jours_compresse_apres_60_jours_efface(stack):
    collector = recette["collector"]
    collector.terminate()  # la passe de rétention est jouée ici, à l'horloge simulée, sur la base de la recette
    collector.wait(timeout=10)
    base = Stockage(str(recette["db"]))
    rid, now = recette["request_id"], datetime.now(timezone.utc)

    def count(table_name, where=""):
        with sqlite3.connect(recette["db"]) as db:
            return db.execute(f"SELECT count(*) FROM {table_name} {where}").fetchone()[0]
    measures, logs, errors = count("measures"), count("logs"), count("logs", "WHERE severity >= 40")
    assert measures and logs and errors < logs

    # J+13 : rien ne bouge.
    assert base.compacter(now + timedelta(days=13))["measures_compressed"] == 0
    assert count("measures") == measures and count("logs") == logs

    # J+15 : mesures agrégées par 5 minutes, seules les erreurs des journaux restent, compressées.
    bilan = base.compacter(now + timedelta(days=15))
    print(f"\nrecette santé : rétention à J+15 {bilan}")
    assert count("measures") == 0 and count("logs") == 0
    assert bilan["measures_compressed"] == measures and bilan["logs_compressed"] == errors > 0
    history = base.historique(service="rpg-gm-agents")
    assert history and sum(slot["failures"] for slot in history) > 0 and sum(slot["samples"] for slot in history) > 0
    assert all(set(slot) == {"service", "ts", "samples", "failures", "latency_avg_ms", "latency_max_ms"} for slot in history)
    # L'incident se retrouve encore par l'identifiant de l'action : l'échec du tour est une erreur, gardée 60 jours.
    archived = base.journaux(request_id=rid)
    assert [line["event"] for line in archived] == ["agent.action_failed"], archived
    assert all(line["level"].upper() in ("ERROR", "CRITICAL") for line in base.journaux(limite=1000))
    assert len(base.alertes()) == 1  # l'incident reste consultable

    # J+61 : tout est effacé.
    base.compacter(now + timedelta(days=61))
    for table_name in ("measures", "logs", "measures_5min", "logs_archive", "alerts"):
        assert count(table_name) == 0, table_name
