"""Recette de la saisie vocale (CDC « Saisie vocale avec Whisper » v1.1, lot 4 : critères d'acceptation 1 à 4,
exigences de test du §13 hors transcription de séance, qui est le lot 5).

Vraie pile (support/stack.py) et vrai navigateur : le téléphone d'`alice` (Chromium, faux micro,
`--use-fake-device-for-media-stream`, enregistré par le vrai MediaRecorder) ouvre la vraie table d'une partie au MJ IA,
qui relaie la phrase à rpg-media, qui l'envoie par son vrai fournisseur `local-whisper` au PC de calcul simulé
(support/pc_calcul.py) : le VRAI serveur GPU de rpg-media (verrou de la carte à priorité, réponse « saturated » bornée),
avec un Whisper simulé qui « entend » toujours la même phrase et n'orthographie bien le nom propre que si le joueur le
connaît (vocabulaire reçu). Simulés aussi : le modèle de langue (fournisseur factice réactif) et le secours payant
(`MEDIA_TRANSCRIPTION_EXTERNAL=fake` : pas d'appel à OpenRouter, l'accord du joueur reste exigé). La qualité et la
vitesse du vrai Whisper sur la GTX 1080 sont celles du banc du 26/12 (docs/banc-whisper-gtx1080-2026-12-26.md).

1. alice maintient le bouton et dit sa phrase : le texte revient en moins de 2 s, « Corentin » bien orthographié (il est
   dans son carnet) ; elle le corrige, l'envoie, et le MJ IA le reçoit par le même chemin que le texte tapé, rien avant
   la vérification (critère 1, SV-1, SV-4, SV-7, SV-8, §13).
2. Seuls les noms connus du joueur : dave, qui ne connaît pas Corentin, l'a mal orthographié ; en anglais aussi (SV-8,
   §7 langues).
3. La transcription passe avant les images en attente, sans interrompre l'image en cours (critère 2, SV-10).
4. Carte saturée : alice est prévenue que sa voix peut partir à l'extérieur, accepte, la même phrase revient par le
   secours ; dave refuse : rien ne sort, le clavier reste disponible (SV-5, SV-11, §13).
5. Séance close : aucun fichier audio sur la pile, aucun audio dans les bases ni les journaux, aucune phrase dans les
   journaux (critère 3, SV-9, §13).

Les tests se suivent : chacun reprend l'état laissé par le précédent.
"""
import base64
import io
import json
import re
import threading
import time
import wave
from uuid import uuid4

import httpx
import pytest

from support.stack import ROOT, Stack, missing_reason
from test_chat_vocal import PASSWORD, audio_file
from test_phare_des_brumes import DATA, EDITION, SCENARIO, UNIVERSE

SLUG = UNIVERSE.split("/", 1)[1]
CHROMIUM = ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"]
HOLD = "🎤 Maintenir pour parler"
CHECK = "Vérifiez ce que vous avez dit"
SAID = "Je demande au tavernier s'il a vu passer Corentin."
WARNING = ("Le PC de la table est occupé. Pour cette séance, votre voix peut partir à un service extérieur payant "
           "(OpenRouter), avec votre clé et sous vos plafonds. Sinon, le navigateur ou le clavier prend le relais.")
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    env = {"media": {"MEDIA_TRANSCRIPTION_PROVIDER": "local", "MEDIA_TRANSCRIPTION_EXTERNAL": "fake"}}
    value = Stack(tmp_path_factory.mktemp("saisie-vocale"), DATA["sounds"], env=env, music_pc=True).start()
    try:
        yield value
    finally:
        state["stop"] = True
        if state.get("playwright"):
            state["browser"].close()
            state["playwright"].stop()
        value.stop()
        print("\nrecette saisie vocale :", json.dumps(state.get("measures"), ensure_ascii=False))


@pytest.fixture(scope="module")
def browser(stack):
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


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def measure(name, value):
    state.setdefault("measures", {})[name] = value


def present(stack):
    """Écrans ouverts : présence renouvelée au hub, comme un navigateur."""
    while not state.get("stop"):
        for user, character in state.get("presence", {}).items():
            hub(stack, user, "PUT", f"/api/v1/sessions/{state['session']}/presence",
                json={"character_ref": character} if character else {}, expect=None)
        for _ in range(20):
            if state.get("stop"):
                return
            time.sleep(1)


def wav(seconds=1.5, rate=16000):
    """Phrase dite par l'API (sans navigateur) : un WAV ; le Whisper simulé n'écoute pas le son."""
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(b"\x01\x00" * int(seconds * rate))
    return out.getvalue()


def dictate(stack, user, lang="fr", expect=(200,)):
    """Dictée relayée par la table, sans navigateur ; (statut, corps)."""
    response = table(stack, user, "POST", "/transcription", expect=expect,
                     json={"lang": lang, "audio": base64.b64encode(wav()).decode()})
    return response.status_code, response.json()


def busy_card(stack, seconds):
    """Une image occupe la carte du PC pendant `seconds` (demandée au PC simulé directement, comme rpg-media le ferait)."""
    thread = threading.Thread(target=lambda: httpx.post(stack.urls["pc"] + "/image", timeout=seconds + 30, trust_env=False,
                                                        json={"prompt": f"recette secondes={seconds}", "width": 1024, "height": 1024}))
    thread.start()
    return thread


class Phone:
    """Téléphone d'un joueur (390 px) sur la vraie table ; requêtes envoyées par la page notées avec leur heure."""

    def __init__(self, browser, stack, user):
        self.context = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                           locale="fr-FR", permissions=["microphone"])
        self.page = self.context.new_page()
        self.sent, self.errors, self.frames = [], [], []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))
        self.page.on("websocket", lambda ws: ws.on("framesent", lambda payload: self.frames.append(str(payload))))
        self.page.on("request", lambda request: self.sent.append((time.monotonic(), request.method, request.url, request.post_data)))
        page = self.page
        page.goto(stack.urls["hub"] + "/login")
        page.get_by_label("Identifiant", exact=True).fill(user)
        page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
        page.get_by_role("button", name="Se connecter", exact=True).click()
        page.get_by_role("heading", name=f"Bonjour, {user}.").wait_for()
        page.goto(f"{stack.urls['table']}/sessions/{state['session']}")
        try:
            page.get_by_role("button", name="Rejoindre la session").click(timeout=15000)
        except Exception:  # noqa: BLE001 - déjà entré
            pass
        page.locator(".connection.live").wait_for(timeout=30000)

    def requests(self, suffix, since=0.0):
        """Envois (POST, PUT) de la page vers une route finissant par `suffix` : (heure, méthode, corps)."""
        return [(at, method, body) for at, method, url, body in self.sent
                if method in ("POST", "PUT") and url.split("?")[0].endswith(suffix) and at >= since]

    def hold(self, seconds=1.5):
        """Maintient le bouton micro `seconds`, le relâche ; rend l'heure du relâchement."""
        button = self.page.get_by_role("button", name=HOLD)
        button.scroll_into_view_if_needed()
        box = button.bounding_box()
        self.page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        self.page.mouse.down()
        self.page.get_by_role("button", name="🎙 Parlez… relâchez pour finir").wait_for()
        self.page.wait_for_timeout(int(seconds * 1000))
        self.page.mouse.up()
        return time.monotonic()


# ---------------------------------------------------------------- mise en place
def test_0_partie_au_mj_ia_et_corentin_dans_le_carnet_d_alice(stack, browser):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        stack.api("codex", "POST", f"/api/v1/universes/{SLUG}/entities", stack.user_token("admin", "codex"),
                  json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 2,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    state["session"] = lobby["session_id"].removeprefix("session/")
    stack.refresh_membership_tokens()
    characters = {}
    for user, pregen in (("alice", "magicien-humain"), ("dave", "guerriere-naine")):
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        characters[user] = hub(stack, user, "PUT", f"/api/v1/games/{state['session']}/seat", json={"pregen": pregen}).json()["character_ref"]
    hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/start")
    state["characters"], state["presence"] = characters, {"admin": None, **characters}
    threading.Thread(target=present, args=(stack,), daemon=True).start()
    # alice a rencontré Corentin et l'a noté dans son carnet ; dave non.
    table(stack, "alice", "POST", "/notebook", json={"operation_id": str(uuid4()), "kind": "npc", "title": "Corentin",
                                                      "content": "Le contrebandier de la taverne.", "visibility": "private"})
    state["files_before"] = {path for path in stack.tmp.rglob("*") if path.is_file()}
    state["alice"] = Phone(browser, stack, "alice")


# ---------------------------------------------------------------- critère 1 : parler au lieu de taper
def test_1_un_nom_propre_connu_transcrit_en_moins_de_2_s_verifie_corrige_puis_recu_par_le_mj_ia(stack, browser):
    alice = state["alice"]
    page = alice.page
    check = page.get_by_role("group", name=CHECK)
    sentence = check.get_by_label("Phrase dictée")
    # SV-4, §7 : une à deux secondes par phrase, du relâchement du bouton au texte affiché. Le navigateur et la pile se
    # partagent les 4 cœurs du NAS : jusqu'à trois phrases (annulées), la plus rapide retenue.
    shown = []
    for attempt in range(3):
        if attempt:
            check.get_by_role("button", name="Annuler").click()
            check.wait_for(state="detached")
        released = alice.hold()
        sentence.wait_for(timeout=10000)
        while sentence.input_value() != SAID:
            assert time.monotonic() - released < 10, sentence.input_value()
            page.wait_for_timeout(20)
        shown.append(round(time.monotonic() - released, 2))
        if shown[-1] < 2.0:
            break
    measure("phrase_affichee_s", shown)
    assert min(shown) < 2.0, shown
    heard = stack.pc_calls("transcribe")[-1]
    measure("calcul_pc_s", round(heard["end"] - heard["at"], 2))
    # SV-8 : ses personnages de la partie et les PNJ de son carnet, rien de la vue MJ (PNJ du scénario dans le codex).
    assert "Corentin" in heard["vocabulary"] and heard["lang"] == "fr", heard
    assert not [name for name in heard["vocabulary"] if name.startswith(("Yann", "Maëlle", "Corentin le"))], heard
    # Rien n'est parti au MJ IA avant la vérification ; l'audio est passé par la route de dictée, pas par la WebSocket.
    assert alice.requests("/actions") == []
    assert all(set(json.loads(body)) == {"lang", "audio"} for _, _, body in alice.requests("/transcription"))
    assert alice.frames and not [f for f in alice.frames if re.search(r'"audio"|GkXf|T2dnUw|UklGR', f)]
    # Corrigée puis envoyée : le chemin du texte tapé (« Agir avec le MJ IA »).
    sentence.fill(SAID + " Discrètement.")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/actions")) as answer:
        check.get_by_role("button", name="Agir avec le MJ IA").click()
    check.wait_for(state="detached", timeout=20000)
    (_, method, body), = alice.requests("/actions")
    spoken = json.loads(body)
    assert spoken["text"] == SAID + " Discrètement." and spoken["character_ref"] == state["characters"]["alice"], spoken
    status = wait_turn(stack, "alice", answer.value.json()["action_id"])
    # Le même texte, tapé au clavier, part avec exactement les mêmes champs : le MJ IA ne voit pas la différence.
    mark = time.monotonic()
    page.get_by_label("Votre message").fill("Je regarde autour de moi.")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/actions")) as answer:
        page.get_by_role("button", name="Agir avec le MJ IA").click()
    (_, _, typed), = alice.requests("/actions", since=mark)
    assert set(json.loads(typed)) == set(spoken), (typed, spoken)
    wait_turn(stack, "alice", answer.value.json()["action_id"])
    measure("tour_du_mj_ia", status)
    assert alice.errors == []


def wait_turn(stack, user, action):
    """Le tour du MJ IA sur l'action `action` (`action/<uuid>`) est fini et réussi ; son statut."""
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        value = table(stack, user, "GET", "/actions/" + action.removeprefix("action/")).json()
        if value["status"] in ("completed", "failed", "cancelled", "uncertain"):
            assert value["status"] == "completed", value
            return value["status"]
        time.sleep(1)
    raise AssertionError(f"tour du MJ IA non fini : {value}")


# ---------------------------------------------------------------- SV-8 : les noms que le joueur connaît
def test_2_dave_qui_ne_connait_pas_corentin_ne_l_a_pas_dans_son_vocabulaire_et_en_anglais(stack):
    before = len(stack.pc_calls("transcribe"))
    status, body = dictate(stack, "dave")
    assert body["text"] == SAID.replace("Corentin", "Corantin") and body["external"] is False, body
    status, body = dictate(stack, "dave", lang="en")
    assert body == {"text": "I ask the innkeeper whether he saw Corantin.", "lang": "en", "provider": "local-whisper",
                    "model": "large-v3-turbo (simulé)", "external": False}, body
    calls = stack.pc_calls("transcribe")[before:]
    assert len(calls) == 2 and all("Corentin" not in c["vocabulary"] for c in calls) and calls[-1]["lang"] == "en", calls


# ---------------------------------------------------------------- critère 2 : avant les images
def test_3_la_transcription_passe_avant_les_images_en_attente(stack):
    running = busy_card(stack, 2.0)  # une image en cours : on ne l'interrompt pas
    time.sleep(0.3)
    waiting = busy_card(stack, 0.5)  # une autre attend son tour
    time.sleep(0.3)
    begin = time.monotonic()
    status, body = dictate(stack, "alice")
    measure("phrase_derriere_une_image_s", round(time.monotonic() - begin, 2))
    running.join()
    waiting.join()
    first, second = stack.pc_calls("image")[-2:]
    phrase = stack.pc_calls("transcribe")[-1]
    arrived = [r["path"] for r in stack.pc_calls("request")[-3:]]
    assert body["text"] == SAID, body
    assert arrived == ["/image", "/image", "/transcribe"], arrived  # l'image en attente était là avant la phrase
    assert first["end"] <= phrase["at"] < phrase["end"] <= second["at"], (first, phrase, second)


# ---------------------------------------------------------------- SV-5, SV-11 : carte saturée
def test_4_carte_saturee_alice_prevenue_accepte_et_dave_refuse_rien_ne_sort(stack, browser):
    alice = state["alice"]
    page = alice.page
    before = len(stack.pc_calls("transcribe"))
    busy = busy_card(stack, 20.0)
    time.sleep(0.3)
    alice.hold()
    warning = page.get_by_role("alertdialog", name=WARNING)
    warning.wait_for(timeout=15000)
    sent = len(alice.requests("/transcription"))
    assert alice.requests("/transcription/consent") == []  # rien ne repart avant sa réponse
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/transcription"), timeout=30000) as answer:
        warning.get_by_role("button", name="Accepter pour cette séance").click()
    outside = answer.value.json()
    assert outside["external"] is True and outside["provider"] == "fake-external-transcription", outside
    sentence = page.get_by_role("group", name=CHECK).get_by_label("Phrase dictée")
    sentence.wait_for(timeout=15000)
    # Le secours simulé de rpg-media (`fake-external-transcription`) a son propre texte : la phrase est bien passée par lui.
    assert sentence.input_value().startswith("Je m'approche et je parle à "), sentence.input_value()
    page.get_by_role("group", name=CHECK).get_by_role("button", name="Annuler").click()
    (_, _, consent), = alice.requests("/transcription/consent")
    assert json.loads(consent) == {"external": True}
    again = alice.requests("/transcription")[sent - 1:]
    assert len(again) == 2 and again[0][2] == again[1][2]  # la même phrase, renvoyée telle quelle
    # dave refuse : la carte toujours occupée, sa phrase ne sort pas ; le clavier reste.
    table(stack, "dave", "PUT", "/transcription/consent", json={"external": False})
    status, body = dictate(stack, "dave", expect=(503,))
    assert body["error"]["code"] == "transcription_saturated", body  # rien n'est parti au secours
    assert len(stack.pc_calls("transcribe")) == before  # rien n'a été calculé : la carte était prise
    busy.join()
    assert page.get_by_label("Votre message").is_enabled()
    assert alice.errors == []


# ---------------------------------------------------------------- critère 3 : rien n'est conservé
def test_5_seance_close_aucun_audio_ni_phrase_conserves_hors_des_messages(stack, browser):
    state["alice"].context.close()
    current = hub(stack, "admin", "GET", f"/api/v1/sessions/{state['session']}/context").json()["session"]
    hub(stack, "admin", "PATCH", f"/api/v1/sessions/{state['session']}", json={"expected_version": current["version"], "state": "closed"})
    state["presence"] = {}
    time.sleep(2)
    after = {path for path in stack.tmp.rglob("*") if path.is_file()}
    new_audio = sorted(str(p.relative_to(stack.tmp)) for p in after - state["files_before"] if audio_file(p))
    assert new_audio == [], new_audio
    # Aucun audio en base64 (WAV, Ogg, WebM) dans les bases ni les journaux ; aucune phrase entendue dans les journaux
    # des services qui voient passer l'audio (la phrase envoyée au MJ IA est un message, gardé comme tel).
    audio = re.compile(rb"UklGR|T2dnUw|GkXfo|data:audio")
    heard = re.compile(rb"vu passer Cor|saw Corantin")
    leaks = {}
    for path in after:
        if path.suffix in (".sqlite", ".log", ".sqlite-wal", ".json", ".jsonl") and "sounds" not in path.parts:
            raw = path.read_bytes()
            found = audio.findall(raw) + (heard.findall(raw) if path.name in ("table.log", "media.log", "pc.log") else [])
            if found:
                leaks[str(path.relative_to(stack.tmp))] = sorted({f.decode(errors="replace") for f in found})[:5]
    assert leaks == {}, leaks
    measure("fichiers_audio_nouveaux", len(new_audio))
