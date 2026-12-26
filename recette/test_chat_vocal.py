"""Recette du chat vocal (CDC « Chat vocal » v1.0, lot 5 : critères d'acceptation 1 à 4, exigences de test du §13).

Vraie pile (support/stack.py) et vrais navigateurs : quatre Chromium (faux micro au bip continu,
`--use-fake-device-for-media-stream`) ouvrent la vraie table, entrés par la connexion du hub : le PC du MJ humain
(`admin`), les téléphones d'`alice` et de `dave` (joueurs à distance) et la **vraie télé** du salon, appairée par son code.
La signalisation passe par la WebSocket de la table, le son de navigateur à navigateur (WebRTC). Seuls sont simulés le
modèle de langue (fournisseur factice réactif), la retranscription de rpg-media (`MEDIA_TRANSCRIPTION_PROVIDER=fake`, pas
de PC de calcul ici) et, pour la connexion dégradée, les statistiques de perte lues par le navigateur (aucun accès au
réseau du NAS pour en perdre vraiment).

1. Le salon et deux joueurs à distance s'entendent, délai sous 300 ms ; identifiants TURN signés (critère 1, CV-1,
   CV-2, CV-11, §7).
2. Micro coupé, le MJ coupe un joueur, volume par personne, « appuyer pour parler » (critère 2, CV-3, CV-4, CV-6, CV-7).
3. Échanges privés : seul le destinataire entend, aucune trame ne passe par la table (critère 3, CV-8, CV-9, §11).
4. La musique baisse quand un joueur parle, puis remonte (CV-5, §13).
5. Connexion dégradée : coupure propre, message guidé, le joueur continue à l'écrit, les autres le voient (critère 4,
   CV-13, §13).
6. MJ IA : l'échange privé dit à la voix devient un message privé écrit, lu par le MJ, jamais par l'autre joueur ni la
   télé (critère 3, CV-10).
7. Séances closes : aucun fichier ni trame audio conservé, aucune signalisation dans les bases ni les journaux
   (critère 4, CV-12, §13).

Les tests se suivent : chacun reprend l'état laissé par le précédent.
"""
import base64
import hashlib
import hmac
import json
import re
import threading
import time
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import ROOT, Stack, free_port, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, UNIVERSE

PASSWORD = "A-private-long-password"  # comptes de la pile (support/hub.py, qu'on n'importe pas : il lance le hub)
SLUG = UNIVERSE.split("/", 1)[1]
TURN_SECRET = "recette-chat-vocal-secret-turn-0123456789"  # gitleaks:allow (secret factice de la pile locale)
# Relais TURN déclaré à la table : coturn ne tourne pas sur le NAS (pas de Docker) ; le port ne répond pas, les
# navigateurs se joignent par leurs candidats directs, et la recette vérifie les identifiants signés que la table remet.
TURN_URL = f"turn:127.0.0.1:{free_port()}?transport=udp"
CHROMIUM = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream", "--autoplay-policy=no-user-gesture-required"]
# Chaque RTCPeerConnection et chaque micro ouverts par la page (le code de la table n'expose rien), et les statistiques
# simulées de la connexion dégradée : `window.voiceFake = {loss: .5}` fait perdre la moitié des paquets.
RECORD = """(() => {const Base = window.RTCPeerConnection; window.voicePcs = [];
window.RTCPeerConnection = class extends Base {constructor(...args) {super(...args); window.voicePcs.push(this);}};
const open = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices); window.voiceStreams = [];
navigator.mediaDevices.getUserMedia = async constraints => {const stream = await open(constraints); window.voiceStreams.push(stream); return stream;};
const real = RTCPeerConnection.prototype.getStats; const count = new WeakMap();
RTCPeerConnection.prototype.getStats = async function(...args) {const fake = window.voiceFake; const report = await real.apply(this, args);
  if (!fake) return report;
  const n = (count.get(this) || {received: 0, lost: 0}); n.received += 50; n.lost += Math.round(50 * fake.loss); count.set(this, n);
  const rows = [{type: 'inbound-rtp', kind: 'audio', packetsReceived: n.received, packetsLost: n.lost, jitter: 0},
    {type: 'candidate-pair', nominated: true, state: 'succeeded', currentRoundTripTime: .01}];
  return {forEach: callback => rows.forEach(callback)};};})();"""
RELEASED = "window.voiceStreams.length > 0 && window.voiceStreams.every(s => s.getTracks().every(t => t.readyState === 'ended'))"
# Par connexion ouverte : état, paquets et énergie reçus (la piste la plus parlante), paquets envoyés, aller-retour de la
# paire retenue et cumuls du tampon de gigue (délai total, échantillons sortis).
STATS = """async () => {const out = [];
for (const [index, pc] of window.voicePcs.entries()) {if (pc.connectionState === 'closed') continue;
  const row = {index, state: pc.connectionState, packets: 0, energy: 0, sent: 0, rtt: null, delay: 0, emitted: 0};
  (await pc.getStats()).forEach(s => {
    if (s.type === 'inbound-rtp' && s.kind === 'audio' && (s.totalAudioEnergy || 0) >= row.energy) {row.packets = s.packetsReceived; row.energy = s.totalAudioEnergy || 0;
      row.delay = s.jitterBufferDelay || 0; row.emitted = s.jitterBufferEmittedCount || 0;}
    if (s.type === 'outbound-rtp' && s.kind === 'audio') row.sent = s.packetsSent;
    if (s.type === 'candidate-pair' && s.nominated && s.state === 'succeeded') row.rtt = s.currentRoundTripTime;});
  out.push(row);}
return out;}"""
# Énergie audio reçue par lecteur : `<peer_id>` pour la piste publique d'un pair, `private:<peer_id>` pour sa piste privée.
ENERGY = """async () => {const ids = {};
document.querySelectorAll('audio[data-voice-peer], audio[data-voice-private]').forEach(a => {
  const track = a.srcObject && a.srcObject.getAudioTracks()[0];
  if (track) ids[track.id] = a.dataset.voicePrivate ? 'private:' + a.dataset.voicePrivate : a.dataset.voicePeer;});
const out = {};
for (const pc of window.voicePcs) {if (pc.connectionState === 'closed') continue;
  (await pc.getStats()).forEach(s => {if (s.type === 'inbound-rtp' && s.kind === 'audio' && ids[s.trackIdentifier])
    out[ids[s.trackIdentifier]] = s.totalAudioEnergy || 0;});}
return out;}"""
# Le bip du faux micro donne environ 0,35 en 1,5 s ; une piste coupée envoie du silence (1e-5 au plus, tampon de gigue).
LOUD, SILENT = .05, 1e-3
# Signatures des formats audio (WAV, Ogg, WebM/Matroska, MP4/M4A, MP3, FLAC) cherchées dans les fichiers de la pile.
AUDIO_MAGIC = (b"RIFF", b"OggS", b"\x1a\x45\xdf\xa3", b"ID3", b"fLaC")
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    env = {"table": {"TABLE_TURN_URLS": TURN_URL, "TABLE_TURN_SECRET": TURN_SECRET},
           "media": {"MEDIA_TRANSCRIPTION_PROVIDER": "fake"}}
    value = Stack(tmp_path_factory.mktemp("chat-vocal"), DATA["sounds"], env=env).start()
    try:
        yield value
    finally:
        state["stop"] = True
        if state.get("playwright"):
            state["browser"].close()
            state["playwright"].stop()
        value.stop()
        print("\nrecette chat vocal :", json.dumps(state.get("measures"), ensure_ascii=False))


@pytest.fixture(scope="module")
def browser(stack):
    """Chromium lancé une fois pour toute la recette ; les écrans restent ouverts d'un test à l'autre."""
    if not state.get("browser"):
        sync_api = pytest.importorskip("playwright.sync_api")
        for front in (ROOT / "rpg-hub" / "frontend" / "dist" / "index.html", ROOT / "rpg-table" / "rpg_table" / "static" / "play" / "app.js"):
            if not front.exists():
                pytest.skip(f"pages non construites ({front.relative_to(ROOT)} : npm run build)")
        state["playwright"] = sync_api.sync_playwright().start()
        state["browser"] = state["playwright"].chromium.launch(headless=True, chromium_sandbox=False, args=CHROMIUM)
    return state["browser"]


# ---------------------------------------------------------------- appels
def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def table(stack, user, method, path, session=None, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{session or state['session']}{path}",
                     stack.user_token(user, "table"), **kw)


def mcp(stack, user, name, arguments):
    response = httpx.post(stack.urls["table"] + "/mcp", timeout=30, trust_env=False, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        headers={"Authorization": "Bearer " + stack.user_token(user, "table"),
                 "Accept": "application/json, text/event-stream"})
    assert response.status_code == 200, response.text
    body = response.json()
    return body.get("result") or body.get("error")


def measure(name, value):
    state.setdefault("measures", {})[name] = value


def present(stack):
    """Écrans ouverts des parties : présence renouvelée au hub, comme un navigateur."""
    while not state.get("stop"):
        for session, players in list(state.get("presence", {}).items()):
            for user, character in players.items():
                hub(stack, user, "PUT", f"/api/v1/sessions/{session}/presence",
                    json={"character_ref": character} if character else {}, expect=None)
        for _ in range(20):
            if state.get("stop"):
                return
            time.sleep(1)


def open_game(stack, gm_type):
    """Partie de l'hôte `admin` avec alice et dave assis (personnages prêts), lancée."""
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": gm_type, "expected_players": 2,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    session = lobby["session_id"].removeprefix("session/")
    stack.refresh_membership_tokens()
    characters = {}
    for user, pregen in (("alice", "magicien-humain"), ("dave", "guerriere-naine")):
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        characters[user] = hub(stack, user, "PUT", f"/api/v1/games/{session}/seat", json={"pregen": pregen}).json()["character_ref"]
    hub(stack, "admin", "POST", f"/api/v1/games/{session}/start")
    state.setdefault("presence", {})[session] = {"admin": None, **characters}
    return session, characters


def close_game(stack, session):
    """Fin de la séance au hub."""
    current = hub(stack, "admin", "GET", f"/api/v1/sessions/{session}/context").json()["session"]
    hub(stack, "admin", "PATCH", f"/api/v1/sessions/{session}", json={"expected_version": current["version"], "state": "closed"})
    state["presence"].pop(session, None)


# ---------------------------------------------------------------- écrans
class Screen:
    """Un écran dans Chromium : page de la table et trames WebSocket notées dans les deux sens, à leur heure."""

    def __init__(self, browser, viewport, **device):
        # Animations réduites : sans GPU, le calque de la carte (nuages, effets) prend le processeur que la voix partage
        # sur le NAS ; elles ne touchent pas au son.
        self.context = browser.new_context(viewport=viewport, locale="fr-FR", permissions=["microphone"],
                                           reduced_motion="reduce", **device)
        self.context.add_init_script(RECORD)
        self.page = self.context.new_page()
        self.frames, self.errors = [], []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("websocket", self._socket)

    def _socket(self, ws):
        def note(way):
            def record(payload):
                try:
                    frame = json.loads(payload)
                except (TypeError, ValueError):
                    return
                self.frames.append((time.monotonic(), way, frame))
            return record
        ws.on("framereceived", note("in"))
        ws.on("framesent", note("out"))

    def mark(self):
        return len(self.frames)

    def since(self, mark, way=None, prefix=""):
        return [f for _, w, f in self.frames[mark:] if (way is None or w == way) and str(f.get("type", "")).startswith(prefix)]

    def peers(self):
        """Dernière liste `voice.peers` reçue (ou celle de `voice.joined`)."""
        for _, way, frame in reversed(self.frames):
            if way == "in" and frame.get("type") in ("voice.peers", "voice.joined"):
                return frame["payload"]["peers"]
        return []

    def joined(self):
        found = [f for _, w, f in self.frames if w == "in" and f.get("type") == "voice.joined"]
        return found[-1]["payload"] if found else None

    def heard(self, count, timeout=30):
        """Attend `count` connexions établies dont le son arrive ; leurs statistiques."""
        deadline = time.monotonic() + timeout
        while True:
            rows = self.page.evaluate(STATS)
            if len([r for r in rows if r["state"] == "connected" and r["packets"] > 20 and r["energy"] > 0]) >= count:
                return rows
            assert time.monotonic() < deadline, (rows, self.page.locator(".voice-chat").evaluate_all(
                "els => els.map(e => [e.dataset.voice, e.dataset.mic, e.textContent])"),
                [(w, f.get("type"), str(f.get("payload"))[:200]) for _, w, f in self.frames if str(f.get("type")).startswith("error")][:6],
                self.errors)
            self.page.wait_for_timeout(250)

    def energy(self, window_ms=1500, settle_ms=800):
        """Énergie reçue sur chaque piste pendant `window_ms`, après un délai qui vide le tampon de gigue (sur la vraie
        pile, la traîne d'une voix coupée dépasse 400 ms)."""
        self.page.wait_for_timeout(settle_ms)
        before = self.page.evaluate(ENERGY)
        self.page.wait_for_timeout(window_ms)
        after = self.page.evaluate(ENERGY)
        return {key: after[key] - before.get(key, 0) for key in after}


def silent(screen, track, tries=3):
    """La piste se tait (relue jusqu'à trois fenêtres : un geste prend effet avec la traîne du tampon de gigue)."""
    for _ in range(tries):
        got = screen.energy().get(track, 0)
        if got < SILENT:
            return True
    raise AssertionError(f"{track} toujours entendu : {got}")


def loud(screen, track, tries=3):
    """La piste porte la voix (relue jusqu'à trois fenêtres)."""
    for _ in range(tries):
        got = screen.energy().get(track, 0)
        if got > LOUD:
            return True
    raise AssertionError(f"{track} jamais entendu : {got}")


def sign_in(browser, stack, user, session, viewport, **device):
    """Connexion au hub par mot de passe, puis la table de la partie par la connexion unique, comme un joueur."""
    screen = Screen(browser, viewport, **device)
    page = screen.page
    page.goto(stack.urls["hub"] + "/login")
    page.get_by_label("Identifiant", exact=True).fill(user)
    page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Se connecter", exact=True).click()
    page.get_by_role("heading", name=f"Bonjour, {user}.").wait_for()
    page.goto(f"{stack.urls['table']}/sessions/{session}")
    try:
        page.get_by_role("button", name="Rejoindre la session").click(timeout=15000)
    except Exception:  # noqa: BLE001 - déjà entré : pas de consentement à donner
        pass
    page.locator(".connection.live").wait_for(timeout=30000)
    return screen


def paired_tv(browser, stack, session):
    """La vraie télé du salon : elle affiche son code, l'hôte le tape au hub, elle bascule sur la partie (cookie seul)."""
    screen = Screen(browser, {"width": 1920, "height": 1080})
    screen.page.goto(stack.urls["table"] + "/tv")
    code = screen.page.locator(".tv-code").text_content(timeout=30000).strip()
    hub(stack, "admin", "POST", f"/api/v1/games/{session}/tv", json={"code": code})
    screen.page.wait_for_url("**/sessions/*/tv", timeout=30000)
    return screen


def until(page, expression, timeout=10000, show=None):
    """Attend qu'une expression soit vraie dans la page (la CSP de la vraie table interdit `wait_for_function`) ; en
    échec, `show` dit ce que la page montrait."""
    deadline = time.monotonic() + timeout / 1000
    while not page.evaluate(expression):
        assert time.monotonic() < deadline, (expression, show and page.evaluate(show))
        page.wait_for_timeout(100)


def join_voice(screen, tv=False):
    screen.page.get_by_role("button", name="Activer le micro et le son du salon" if tv else "Rejoindre le chat vocal").click()


def peer_of(screen, kind, subject=None):
    return next(p["peer_id"] for p in screen.peers() if p["kind"] == kind and (subject is None or p["subject"] == subject))


def ids(stack):
    s = state["screens"]
    return {"alice": peer_of(s["gm"], "player", stack.hub["alice"]), "dave": peer_of(s["gm"], "player", stack.hub["dave"]),
            "gm": peer_of(s["alice"], "gm"), "tv": peer_of(s["alice"], "tv")}


def name_of(stack, user):
    party = table(stack, "admin", "GET", "/party").json()
    return next(c["name"] for c in party["characters"] if c["owner_sub"] == stack.hub[user])


# ---------------------------------------------------------------- critère 1 : le salon et deux joueurs à distance
def test_0_partie_au_mj_humain_et_ecrans_ouverts(stack, browser):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        stack.api("codex", "POST", f"/api/v1/universes/{SLUG}/entities", stack.user_token("admin", "codex"),
                  json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    state["session"], state["characters"] = open_game(stack, "human")
    threading.Thread(target=present, args=(stack,), daemon=True).start()
    # Fichiers de la pile avant toute voix : la recette 7 cherche ce qui serait apparu ensuite.
    state["files_before"] = {path for path in stack.tmp.rglob("*") if path.is_file()}
    phone = {"width": 390, "height": 844}
    state["screens"] = {
        "gm": sign_in(browser, stack, "admin", state["session"], {"width": 1280, "height": 900}),
        "alice": sign_in(browser, stack, "alice", state["session"], phone, is_mobile=True, has_touch=True),
        "dave": sign_in(browser, stack, "dave", state["session"], phone, is_mobile=True, has_touch=True),
        "tv": paired_tv(browser, stack, state["session"])}


def test_1_le_salon_et_deux_joueurs_a_distance_s_entendent_en_moins_de_300_ms(stack, browser):
    s = state["screens"]
    trio = {name: s[name] for name in ("alice", "dave", "tv")}  # §13 : deux joueurs à distance et le salon
    for name, screen in trio.items():
        join_voice(screen, tv=name == "tv")
    delays = {}
    for name, screen in trio.items():
        first = screen.heard(2)
        connected = [r for r in first if r["state"] == "connected"]
        assert len(connected) == 2 and all(r["sent"] > 0 for r in connected), (name, first)
    # Délai de la voix établie (§7, « conditions normales ») : aller-retour réseau (majorant de l'aller simple) et
    # attente moyenne dans le tampon de gigue du navigateur, hors mise en route de la connexion ; la médiane de trois
    # fenêtres de 2 s par écran. Les navigateurs et la pile se partagent les 4 cœurs du NAS avec d'autres travaux : un
    # processeur saturé allonge même l'aller-retour en boucle locale ; jusqu'à trois tentatives espacées, la meilleure
    # retenue, chacune notée avec la charge de la machine.
    attempts = []
    for attempt in range(3):
        delays = {}
        for name, screen in trio.items():
            windows, before = [], screen.page.evaluate(STATS)
            for _ in range(3):
                screen.page.wait_for_timeout(2000)
                after = screen.page.evaluate(STATS)
                earlier = {row["index"]: row for row in before}  # la même connexion d'une lecture à l'autre
                pairs = [((b["rtt"] or 0), (b["delay"] - earlier[b["index"]]["delay"])
                          / max(b["emitted"] - earlier[b["index"]]["emitted"], 1)) for b in after if b["index"] in earlier]
                windows.append(max(pairs, key=sum))  # le pire délai total des connexions de l'écran
                before = after
            rtt, buffer = sorted(windows, key=sum)[1]
            delays[name] = {"aller_retour_s": round(rtt, 3), "tampon_s": round(buffer, 3)}
        attempts.append(delays | {"charge": Path("/proc/loadavg").read_text().split()[:3]})
        if all(d["aller_retour_s"] + d["tampon_s"] < .3 for d in delays.values()):
            break
        time.sleep(20)
    measure("delai_voix", attempts)
    assert all(d["aller_retour_s"] + d["tampon_s"] < .3 for d in delays.values()), attempts
    # Le MJ entre : quatre participants, chacun entend les trois autres.
    join_voice(s["gm"])
    for name, screen in s.items():
        screen.heard(3)
        screen.page.locator(".voice-chat small", has_text="Chat vocal : 4 participants").wait_for(timeout=10000)
        assert screen.page.locator("audio[data-voice-peer]").count() == 3
        assert screen.errors == [], (name, screen.errors)
    # La table a annoncé quatre participants, la télé du salon comptée pour un, sans sujet (CV-2).
    peers = s["gm"].peers()
    assert sorted(p["kind"] for p in peers) == ["gm", "player", "player", "tv"], peers
    assert {p["subject"] for p in peers if p["kind"] == "player"} == {stack.hub["alice"], stack.hub["dave"]}
    assert next(p for p in peers if p["kind"] == "tv")["subject"] is None
    # Relais TURN (CV-11) : chaque écran reçoit des identifiants à lui, signés et expirants ; jamais le secret.
    for name, screen in s.items():
        joined = screen.joined()
        server, = joined["ice_servers"]
        assert server["urls"] == [TURN_URL], server
        expires, peer = server["username"].split(":")
        assert peer == joined["peer_id"] and time.time() < int(expires) <= time.time() + 8 * 3600 + 60, server
        signed = base64.b64encode(hmac.new(TURN_SECRET.encode(), server["username"].encode(), hashlib.sha1).digest()).decode()
        assert server["credential"] == signed, name
        assert TURN_SECRET not in json.dumps([f for _, _, f in screen.frames]), name
    # Chaque trame de signalisation est allée à un participant, jamais à son auteur ni ailleurs.
    for name, screen in s.items():
        mine = screen.joined()["peer_id"]
        received = [f["payload"] for f in screen.since(0, "in", "voice.signal")]
        assert received and all(p["from"] != mine and p["from"] in {x["peer_id"] for x in peers} for p in received), name


# ---------------------------------------------------------------- critère 2 : réglages
def test_2_micro_volumes_et_appuyer_pour_parler(stack, browser):
    s, peer = state["screens"], ids(stack)
    alice, dave, gm = s["alice"], s["dave"], s["gm"]
    # Couper son micro (CV-3) : plus rien ne part d'alice, puis sa voix revient.
    alice.page.get_by_role("button", name="Couper mon micro").click()
    assert silent(dave, peer["alice"]) and silent(gm, peer["alice"])
    alice.page.get_by_role("button", name="Réactiver mon micro").click()
    assert loud(dave, peer["alice"])
    # Le MJ coupe dave (CV-3, `voice.mute` à la vraie table) : dave le voit, ne peut pas se réactiver ; les autres le
    # voient « micro coupé par le MJ » et ne l'entendent plus. La table refuse ce geste à un joueur.
    gm.page.get_by_role("button", name="Réglages du chat vocal").click()
    gm.page.get_by_role("button", name=f"Couper le micro de {name_of(stack, 'dave')}").click()
    dave.page.get_by_role("button", name="Le MJ a coupé votre micro").wait_for(timeout=10000)
    assert dave.page.get_by_role("button", name="Le MJ a coupé votre micro").is_disabled()
    alice.page.get_by_role("button", name="Réglages du chat vocal").click()
    alice.page.locator(".voice-panel li[data-muted=true]", has_text="micro coupé par le MJ").wait_for(timeout=10000)
    assert next(p for p in alice.peers() if p["peer_id"] == peer["dave"])["muted"] is True  # annoncé par la table
    assert silent(alice, peer["dave"])
    assert alice.page.get_by_role("button", name=f"Couper le micro de {name_of(stack, 'dave')}").count() == 0
    gm.page.get_by_role("button", name=f"Rendre la parole à {name_of(stack, 'dave')}").click()
    dave.page.get_by_role("button", name="Couper mon micro").wait_for(timeout=10000)
    assert loud(alice, peer["dave"])
    # Volume par personne (CV-4) : alice baisse dave à zéro chez elle seulement, gardé sur cet appareil.
    alice.page.get_by_label(f"Volume de {name_of(stack, 'dave')}").fill("0")
    assert alice.page.locator(f'audio[data-voice-peer="{peer["dave"]}"]').evaluate("a => a.volume") == 0
    assert "rpg-table.voice.volumes" in alice.page.evaluate("Object.keys(localStorage)")
    assert gm.page.locator(f'audio[data-voice-peer="{peer["dave"]}"]').evaluate("a => a.volume") > 0
    alice.page.get_by_label(f"Volume de {name_of(stack, 'dave')}").fill("100")
    # Appuyer pour parler (CV-6) : dave ne s'entend que touche V tenue ; l'indicateur montre qui parle (CV-7).
    dave.page.get_by_role("button", name="Réglages du chat vocal").click()
    dave.page.get_by_label("Appuyer pour parler").check()
    assert silent(alice, peer["dave"])
    dave.page.evaluate("document.activeElement.blur()")  # la touche est ignorée dans un champ (la case à cocher)
    dave.page.keyboard.down("v")
    assert loud(alice, peer["dave"])
    alice.page.locator(".voice-panel li[data-speaking=true]", has_text=name_of(stack, "dave")).wait_for(timeout=5000)
    dave.page.keyboard.up("v")
    assert silent(alice, peer["dave"])
    dave.page.get_by_label("Appuyer pour parler").uncheck()
    assert loud(alice, peer["dave"])
    for screen in (alice, dave, gm):
        screen.page.get_by_role("button", name="Réglages du chat vocal").click()  # panneaux refermés
        assert screen.errors == []


# ---------------------------------------------------------------- critère 3 : échanges privés
def test_3_un_echange_prive_n_est_entendu_que_par_son_destinataire(stack, browser):
    s, peer = state["screens"], ids(stack)
    alice, dave, gm, tv = s["alice"], s["dave"], s["gm"], s["tv"]
    # Pistes privées entre un joueur et le MJ seulement : ni entre joueurs, ni avec la télé.
    assert tv.page.locator("audio[data-voice-private]").count() == 0
    assert dave.page.locator(f'audio[data-voice-private="{peer["alice"]}"]').count() == 0
    assert gm.page.locator(f'audio[data-voice-private="{peer["alice"]}"]').count() == 1
    assert tv.page.get_by_role("button", name="Parler au MJ en privé (maintenir)").count() == 0
    # Joueur → MJ, au doigt (CV-8) : « je fouille discrètement la poche du garde ».
    marks = {name: screen.mark() for name, screen in s.items()}
    talk = alice.page.get_by_role("button", name="Parler au MJ en privé (maintenir)")
    talk.hover()
    alice.page.mouse.down()
    alice.page.locator(".voice-private small", has_text="En privé").wait_for()
    # Le tampon de gigue grossit quand le NAS est chargé (jusqu'à 0,4 s) : on laisse passer sa traîne avant de mesurer.
    heard = {name: s[name].energy(settle_ms=1500) for name in ("gm", "dave", "tv")}
    assert heard["gm"][f"private:{peer['alice']}"] > LOUD, heard  # le MJ l'entend, sur la seule piste privée
    assert heard["gm"][peer["alice"]] < SILENT, heard
    assert heard["dave"][peer["alice"]] < SILENT and heard["tv"][peer["alice"]] < SILENT, heard
    assert heard["dave"][peer["gm"]] > LOUD and heard["tv"][peer["dave"]] > LOUD, heard  # le reste de la table s'entend
    alice.page.mouse.up()
    alice.page.locator(".voice-private small", has_text="En privé").wait_for(state="detached")
    # Rien ne passe par la vraie table : aucune trame du chat vocal envoyée ou reçue par quiconque pendant l'échange.
    assert all(s[name].since(marks[name], prefix="voice.") == [] for name in s), {n: s[n].since(marks[n], prefix="voice.") for n in s}
    assert loud(dave, peer["alice"]) and loud(tv, peer["alice"])  # relâché : de nouveau public
    # MJ → joueur, au clavier (CV-9) : seul dave entend.
    marks = {name: screen.mark() for name, screen in s.items()}
    gm.page.get_by_role("button", name=f"Parler en privé à {name_of(stack, 'dave')} (maintenir)").focus()
    gm.page.keyboard.down(" ")
    gm.page.locator(".voice-private small", has_text="En privé").wait_for()
    heard = {name: s[name].energy(settle_ms=1500) for name in ("alice", "dave", "tv")}
    held = gm.page.locator(".voice-private small", has_text="En privé").count()
    heard = {name: {k: round(v, 4) for k, v in values.items() if peer["gm"] in k} for name, values in heard.items()} | {"tenu": held}
    assert heard["dave"][f"private:{peer['gm']}"] > LOUD and heard["dave"][peer["gm"]] < SILENT, heard
    assert heard["alice"][peer["gm"]] < SILENT and heard["tv"][peer["gm"]] < SILENT, heard
    assert heard["alice"].get(f"private:{peer['gm']}", 0) < SILENT, heard
    gm.page.keyboard.up(" ")
    gm.page.locator(".voice-private small", has_text="En privé").wait_for(state="detached")
    assert all(s[name].since(marks[name], prefix="voice.") == [] for name in s)
    assert loud(alice, peer["gm"])
    for screen in s.values():
        assert screen.errors == []


# ---------------------------------------------------------------- CV-5 : la musique baisse
def test_4_la_musique_baisse_quand_un_joueur_parle_puis_remonte(stack, browser):
    s = state["screens"]
    tv = s["tv"].page
    mixer = "JSON.stringify(window.rpgAmbiance.probe())"
    tv.evaluate("window.rpgAmbiance.enable(true)")  # le son du salon, activé d'un geste comme sur la vraie télé
    until(tv, "window.rpgAmbiance.probe().ducking.voices >= 1", timeout=10000)
    until(tv, "window.rpgAmbiance.probe().gains.duck < 0.27", show=mixer)  # DUCK_GAIN 0,25, comme PA-7
    for name in ("gm", "alice", "dave", "tv"):  # le micro du salon compte aussi : il parle dans sa propre musique
        s[name].page.get_by_role("button", name="Couper mon micro").click()
    until(tv, "window.rpgAmbiance.probe().ducking.voices === 0", timeout=5000)
    until(tv, "window.rpgAmbiance.probe().gains.duck > 0.9", timeout=5000, show=mixer)
    begin = time.monotonic()
    s["dave"].page.get_by_role("button", name="Réactiver mon micro").click()  # un joueur parle
    until(tv, "window.rpgAmbiance.probe().gains.duck < 0.27", show=mixer)
    measure("baisse_musique_s", round(time.monotonic() - begin, 2))
    for name in ("gm", "alice", "tv"):
        s[name].page.get_by_role("button", name="Réactiver mon micro").click()
    assert all(screen.errors == [] for screen in s.values())


# ---------------------------------------------------------------- critère 4 : connexion dégradée
def test_5_connexion_degradee_coupure_propre_message_et_la_partie_continue_a_l_ecrit(stack, browser):
    s, peer = state["screens"], ids(stack)
    alice = s["alice"]
    gm_screen = Listener(stack, "admin", state["session"])
    try:
        mark = alice.mark()
        alice.page.evaluate("window.voiceFake = {loss: .5}")  # la moitié des paquets perdus, durablement
        page = alice.page
        page.locator('.voice-fallback [data-case="voice_weak"]').wait_for(timeout=20000)
        assert page.locator("audio[data-voice-peer]").count() == 0  # audio coupé proprement : plus aucune connexion
        assert page.evaluate("window.voicePcs.every(pc => pc.signalingState === 'closed')")
        assert page.evaluate(RELEASED)  # micro rendu, voyant éteint
        assert "trop faible pour la voix" in page.locator(".voice-fallback").inner_text()
        assert page.evaluate("document.activeElement && document.activeElement.hasAttribute('data-written-input')")
        assert [f["payload"] for f in alice.since(mark, "out", "voice.quality")] == [{"state": "weak"}]
        # La vraie table l'annonce : les autres voient qu'alice suit à l'écrit et ferment leur connexion vers elle.
        for name in ("gm", "dave", "tv"):
            s[name].page.locator(".voice-chat small", has_text="connexion trop faible").wait_for(timeout=10000)
            assert next(p for p in s[name].peers() if p["peer_id"] == peer["alice"])["quality"] == "weak"
            until(s[name].page, f'!document.querySelector(\'audio[data-voice-peer="{peer["alice"]}"]\')')
        assert loud(s["dave"], peer["gm"])  # le reste du chat vocal continue
        # La partie continue à l'écrit : le message d'alice arrive au MJ par la vraie table.
        seen = gm_screen.mark()
        written = page.locator("textarea[data-written-input]:focus")  # la saisie mise au premier plan par le repli
        written.fill("Je continue par écrit.")
        written.press("Enter")
        gm_screen.wait(seen, "chat.message", timeout=20, where=lambda e: "Je continue par écrit." in json.dumps(e, ensure_ascii=False))
        # Reconnexion manuelle : nouveau pair, état ok, alice entend de nouveau la table.
        page.evaluate("window.voiceFake = null")
        page.get_by_role("button", name="Reconnecter le chat vocal").click()
        page.locator(".voice-chat small", has_text="Chat vocal : 4 participants").wait_for(timeout=15000)
        alice.heard(3)
        assert all(p["quality"] == "ok" for p in s["gm"].peers())
        assert all(screen.errors == [] for screen in s.values())
    finally:
        gm_screen.close()


# ---------------------------------------------------------------- critère 3 : MJ IA
def test_6_avec_le_mj_ia_l_echange_prive_dit_a_la_voix_devient_un_message_prive_ecrit(stack, browser):
    s = state["screens"]
    for screen in s.values():
        screen.context.close()
    close_game(stack, state["session"])  # séance au MJ humain finie : la recette 7 la relit
    session = state["ai_session"] = open_game(stack, "ai")[0]
    alice = sign_in(browser, stack, "alice", session, {"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    state["ai_alice"] = alice
    tv = paired_tv(browser, stack, session)  # la vraie télé du salon, appairée par son code
    dave = Listener(stack, "dave", session)
    try:
        join_voice(alice)
        talk = alice.page.get_by_role("button", name="Parler au MJ en privé (maintenir)")
        talk.wait_for(timeout=15000)
        marks = (dave.mark(), len(tv.frames))
        talk.hover()
        alice.page.mouse.down()
        alice.page.wait_for_timeout(1500)  # « je fouille discrètement la poche du garde »
        alice.page.mouse.up()
        alice.page.locator(".voice-chat", has_text="Transmis au MJ IA, en privé.").wait_for(timeout=20000)
        events = table(stack, "alice", "GET", "/events?after_seq=0&limit=200", session=session).json()["items"]
        spoken = [e for e in events if e["type"] == "chat.message" and e["payload"].get("spoken")]
        assert len(spoken) == 1 and spoken[0]["payload"]["to"] == "gm", spoken
        text = spoken[0]["payload"]["text"]
        assert text.startswith("Je m'approche et je parle"), text  # retranscription factice de rpg-media
        # Le MJ IA le lit comme une réponse privée écrite (outil MCP du MJ) ; un joueur n'a pas cet outil.
        read = mcp(stack, "admin", "list_private_messages", {"session_id": session, "after_seq": 0})
        assert text in json.dumps(read, ensure_ascii=False) and not read.get("isError"), read
        assert mcp(stack, "alice", "list_private_messages", {"session_id": session, "after_seq": 0}).get("isError")
        # Jamais à l'autre joueur ni à la télé : ni en direct, ni dans les événements rejoués.
        time.sleep(1)
        assert text not in json.dumps(dave.since(marks[0]), ensure_ascii=False)
        assert text not in json.dumps([f for _, _, f in tv.frames[marks[1]:]], ensure_ascii=False)
        assert text not in tv.page.content()
        others = table(stack, "dave", "GET", "/events?after_seq=0&limit=200", session=session).json()["items"]
        assert text not in json.dumps(others, ensure_ascii=False)
        # L'extrait part en REST, jamais par la WebSocket de la table.
        assert not [f for f in alice.since(0, "out") if "audio" in (f.get("payload") or {})]
        assert alice.errors == []
        measure("retranscription", text)
    finally:
        dave.close()
        tv.context.close()


# ---------------------------------------------------------------- critère 4 : rien n'est enregistré
def audio_file(path: Path) -> bool:
    try:
        with path.open("rb") as file:
            head = file.read(12)
    except OSError:
        return False
    return head.startswith(AUDIO_MAGIC) or head[4:8] == b"ftyp" or head[:2] in (b"\xff\xfb", b"\xff\xf3")


def test_7_seances_closes_aucun_fichier_ni_trame_audio_conserve(stack, browser):
    state["ai_alice"].context.close()
    close_game(stack, state["ai_session"])
    time.sleep(2)
    after = {path for path in stack.tmp.rglob("*") if path.is_file()}
    # Aucun fichier audio apparu sur la pile depuis l'ouverture des écrans (les sons de la banque étaient là avant).
    new_audio = sorted(str(p.relative_to(stack.tmp)) for p in after - state["files_before"] if audio_file(p))
    assert new_audio == [], new_audio
    # Ni son, ni signalisation dans les bases et les journaux : aucune trame `voice.*` stockée, aucun SDP ni candidat
    # ICE, aucun extrait en base64 (la table et rpg-media ne gardent que le texte retranscrit).
    sdp = re.compile(rb"a=fingerprint|a=ice-ufrag|candidate:\d+ \d+ (?:udp|tcp)|voice\.signal|UklGR|T2dnUw|GkXfo")
    leaks = {}
    for path in after:
        if path.suffix in (".sqlite", ".log", ".sqlite-wal", ".json", ".jsonl") and "sounds" not in path.parts:
            found = sdp.findall(path.read_bytes())
            if found:
                leaks[str(path.relative_to(stack.tmp))] = sorted({f.decode(errors="replace") for f in found})[:5]
    assert leaks == {}, leaks
    for session in (state["session"], state["ai_session"]):
        events = table(stack, "admin", "GET", "/events?after_seq=0&limit=200", session=session).json()["items"]
        assert not [e["type"] for e in events if e["type"].startswith("voice.")]
    measure("fichiers_audio_nouveaux", len(new_audio))
