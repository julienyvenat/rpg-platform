"""Recette de la musique générée (CDC « Musique générée en local » v1.1, lot 4 : critères d'acceptation 1 à 4, tests
§13 hors chansons).

Vraie pile (support/stack.py) : hub, codex, media, table et l'agent de préparation de gm-agents. Seuls le modèle de
langue (fournisseur factice réactif) et le modèle de musique sont simulés : le PC de calcul (support/pc_calcul.py)
remplace ACE-Step 1.5 par un morceau synthétique de 3 min, mais la boucle est coupée et vérifiée par le vrai code du
serveur GPU, et rpg-media l'appelle par son vrai fournisseur `local-music`, en dernière priorité, en lisant les parties
en cours dans le /healthz du hub.

1. Une scène dont l'ambiance n'est dans aucune banque libre (« Bosquet des elfes ») : la préparation demande un morceau
   sur mesure (3 versions, style de l'univers) et joue en attendant le morceau le plus proche de la bibliothèque libre ;
   une scène que la banque couvre ne demande rien (critère 1, MG-1, MG-2, MG-6, MG-7).
2. Une partie est en cours : aucune génération ; la partie finie, les 3 versions arrivent « à écouter » (MG-3, §13).
3. Le créateur les écoute, garde la deuxième (les autres sont rejetées), en redemande ; la préparation place le
   morceau gardé dans la scène (critère 2, MG-4, MG-5, MG-10).
4. Au pupitre, le MJ joue le morceau gardé : le joueur le reçoit, la jointure de la boucle est sans coupure ; un morceau
   rejeté n'est jamais proposé ni joué (critère 3, §13).
5. PC de calcul éteint : la génération échoue, la bibliothèque libre reste la source, la scène n'est jamais bloquée
   (§7, §13).

Les tests se suivent : chacun reprend l'état laissé par le précédent.
"""
import array
import io
import json
import math
import threading
import time
import wave
from uuid import uuid4

import pytest

from support.stack import Stack, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, UNIVERSE

SLUG = UNIVERSE.split("/", 1)[1]
ELVES = "scene/le-bosquet"  # aucune banque libre n'a d'ambiance qui colle
CAVE = "scene/la-grotte"  # idem, préparée PC éteint
QUAY = "scene/le-quai"  # couverte par la banque (« Port dans la brume »)
# Morceau le plus proche de la bibliothèque libre, cherché par le ton de la scène (« mystery ambience ») quand la
# génération n'a encore rien donné ou est impossible.
MYSTERY = {"file": "mystere.wav", "tags": ["mystery", "mystere"], "title": "Brume mystérieuse", "source": "BigSoundBank",
           "license": "CC0-1.0", "url": "https://bigsoundbank.com/recette-brume-mysterieuse.html",
           "attribution": "Joseph Sardin, BigSoundBank"}
PLACES = [
    {"type": "location", "id": "location/bosquet-des-elfes", "name": {"fr": "Bosquet des elfes", "en": None},
     "body": {"fr": "Des chants tristes montent entre les bouleaux.", "en": None}},
    {"type": "location", "id": "location/grotte-aux-echos", "name": {"fr": "Grotte aux échos", "en": None},
     "body": {"fr": "Chaque goutte résonne longtemps.", "en": None}},
    {"type": "scene", "id": ELVES, "name": {"fr": "Le bosquet", "en": None},
     "body": {"fr": "Une complainte elfique flotte dans la brume.", "en": None},
     "data": {"act_id": "act/la-baie", "position": 2, "location_id": "location/bosquet-des-elfes", "npc_ids": []}},
    {"type": "scene", "id": CAVE, "name": {"fr": "La grotte", "en": None},
     "body": {"fr": "L'eau goutte au fond de la grotte.", "en": None},
     "data": {"act_id": "act/la-baie", "position": 3, "location_id": "location/grotte-aux-echos", "npc_ids": []}},
]
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("musique"), DATA["sounds"] + [MYSTERY], music_pc=True).start()
    try:
        yield value
    finally:
        state["stop"] = True
        value.stop()
        print("\nrecette musique générée :", json.dumps(state.get("measures"), ensure_ascii=False))


# ---------------------------------------------------------------- appels
def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def codex(stack, method, path, **kw):
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", stack.user_token("admin", "codex"), **kw)


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def write(stack, method, path, body, **kw):
    version = table(stack, "admin", "GET", "/state").json()["version"]
    return table(stack, "admin", method, path, json={"operation_id": str(uuid4()), "expected_version": version, **body}, **kw)


def library(stack, scene=None, rejected=False):
    params = {"include_rejected": "true"} if rejected else {}
    return codex(stack, "GET", "/music", params=params | ({"scene_id": scene} if scene else {})).json()


def music_element(stack, scene):
    items = codex(stack, "GET", "/prepared", params={"owner_id": scene, "kind": "music"}).json()["items"]
    assert len(items) == 1, items
    return items[0]


def prepare(stack, scene, until, what, passes=20):
    """L'agent repasse sur la scène comme `prepare --watch`, jusqu'à `until(élément musique)`."""
    for _ in range(passes):
        stack.prepare([f"{UNIVERSE}:{scene}"])
        element = music_element(stack, scene)
        if until(element):
            return element
        time.sleep(1)
    pytest.fail(f"{what} : {json.dumps(element, ensure_ascii=False)[:800]}")


def wait(what, probe, timeout, every=3.0):
    end = time.monotonic() + timeout
    while True:
        value = probe()
        if value:
            return value
        if time.monotonic() > end:
            pytest.fail(f"{what} : rien après {timeout:g} s")
        time.sleep(every)


def present(stack):
    """Écrans ouverts de la partie : présence renouvelée au hub, comme un navigateur."""
    while not state.get("stop"):
        if not state.get("closed"):
            hub(stack, "alice", "PUT", f"/api/v1/sessions/{state['session']}/presence",
                json={"character_ref": state["character"]}, expect=None)
            hub(stack, "admin", "PUT", f"/api/v1/sessions/{state['session']}/presence", json={}, expect=None)
        for _ in range(20):
            if state.get("stop"):
                return
            time.sleep(1)


def start_game(stack):
    """Une partie au MJ humain (admin) avec alice, lancée et suivie par la présence de leurs écrans."""
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "human", "expected_players": 1,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    state.update(session=lobby["session_id"].removeprefix("session/"), closed=None)
    stack.refresh_membership_tokens()
    hub(stack, "alice", "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
    state["character"] = hub(stack, "alice", "PUT", f"/api/v1/games/{state['session']}/seat",
                             json={"pregen": "magicien-humain"}).json()["character_ref"]
    hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/start")


def close_game(stack):
    """Fin de la séance au hub : elle n'est plus une partie en cours (une table en pause le reste, MG-3)."""
    session = hub(stack, "admin", "GET", f"/api/v1/sessions/{state['session']}/context").json()["session"]
    hub(stack, "admin", "PATCH", f"/api/v1/sessions/{state['session']}",
        json={"expected_version": session["version"], "state": "closed"})
    state["closed"] = time.time()


def measure(name, value):
    state.setdefault("measures", {})[name] = value


def from_bank(element, sound):
    """Élément prêt avec ce son de la bibliothèque libre, licence et source gardées (MG-1)."""
    licence = element.get("license") or {}
    return (element["status"], element["origin"], licence.get("license"), licence.get("url")) == \
        ("ready", "sound_bank", sound["license"], sound["url"])


def wav_info(data):
    """(fréquence, canaux, durée en s, échantillons 16 bits entrelacés) d'un WAV PCM."""
    with wave.open(io.BytesIO(data)) as file:
        rate, channels, frames = file.getframerate(), file.getnchannels(), file.getnframes()
        assert file.getsampwidth() == 2
        samples = array.array("h", file.readframes(frames))
    return rate, channels, frames / rate, samples


def seam(data):
    """Jointure de la boucle rejouée de la fin vers le début, mesurée indépendamment du serveur, comme la démo de recette
    (scripts/recette-demo.py, `loop_seam`) : niveau sur 0,5 s de part et d'autre (écart en dB, plus faible des deux en
    dBFS) et saut du dernier au premier échantillon, rapporté au plus grand pas entre voisins dans la seconde autour."""
    rate, channels, _, samples = wav_info(data)
    half = rate // 2 * channels
    tail, head = samples[-half:], samples[:half]
    mono = [sum(tail[i:i + channels]) / channels for i in range(0, len(tail), channels)] + \
        [sum(head[i:i + channels]) / channels for i in range(0, len(head), channels)]

    def level(part):
        return 20 * math.log10(max(math.sqrt(sum(x * x for x in part) / len(part)), 1e-9) / 32768)
    middle = len(mono) // 2
    largest = max(abs(b - a) for i, (a, b) in enumerate(zip(mono, mono[1:])) if i != middle - 1) or 1e-9
    return {"jump_db": round(abs(level(mono[:middle]) - level(mono[middle:])), 2),
            "floor_dbfs": round(min(level(mono[:middle]), level(mono[middle:])), 1),
            "sample_step": round(abs(mono[middle] - mono[middle - 1]) / largest, 3)}


# ---------------------------------------------------------------- critère 1 : la préparation demande un morceau
def test_0_univers_et_partie_en_cours(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"] + PLACES:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    start_game(stack)
    threading.Thread(target=present, args=(stack,), daemon=True).start()


def test_1_rien_ne_colle_la_preparation_demande_un_morceau_et_joue_la_bibliotheque_libre_en_attendant(stack):
    element = prepare(stack, ELVES, lambda e: e["status"] == "ready" and library(stack, ELVES)["requests"],
                      "morceau sur mesure jamais demandé")
    # MG-1 : en attendant, le morceau le plus proche de la bibliothèque libre, avec sa licence ; la scène est prête.
    assert from_bank(element, MYSTERY), element
    requests = library(stack, ELVES)["requests"]
    assert len(requests) == 1 and requests[0]["status"] == "pending", requests
    request = requests[0]
    # MG-6 : 3 versions ; MG-7 (hypothèse : pas encore de partie « son ») : style tiré du ton et de l'univers.
    assert request["versions"] == 3 and request["scene_id"] == ELVES, request
    assert "Côte des Brumes" in request["style"], request
    state["request"] = request["id"]
    # Une scène que la banque libre couvre ne demande rien.
    quay = prepare(stack, QUAY, lambda e: e["status"] == "ready", "musique du quai")
    assert from_bank(quay, DATA["sounds"][0]), quay
    assert library(stack, QUAY)["requests"] == [] and library(stack, QUAY)["items"] == []


# ---------------------------------------------------------------- MG-3 : jamais pendant une partie
def test_2_aucune_generation_pendant_la_partie_puis_trois_versions_a_ecouter(stack):
    # rpg-media relit le hub au plus toutes les 30 s et, partie en cours, n'essaie plus la musique pendant 60 s :
    # 75 s couvrent deux essais refusés.
    time.sleep(75)
    assert stack.music_generations() == [], "génération pendant une partie"
    assert [r["status"] for r in library(stack, ELVES)["requests"]] == ["pending"]
    close_game(stack)
    tracks = wait("versions générées après la fin de la partie", lambda: (lambda m: m["items"] if len(m["items"]) == 3 else None)(
        library(stack, ELVES)), timeout=300)
    calls = stack.music_generations()
    assert calls and min(c["at"] for c in calls) >= state["closed"], (calls, state["closed"])
    measure("première version après la fin de la partie (s)", round(min(c["at"] for c in calls) - state["closed"], 1))
    # MG-7 : le modèle reçoit la description et le style de l'univers.
    assert all("Côte des Brumes" in c["prompt"] and "instrumental" in c["prompt"] for c in calls), calls
    assert sorted(t["version"] for t in tracks) == [1, 2, 3], tracks
    for track in tracks:
        assert track["status"] == "to_review" and track["license"]["license"] == "MIT", track
        assert track["model"] == "ace-step-1.5-turbo" and track["provider"] == "local-music", track
        assert 120 <= track["duration_seconds"] <= 160, track
        assert track["request_id"] == state["request"] and track["scene_id"] == ELVES, track
    assert library(stack, ELVES)["requests"] == []  # demande terminée
    state["tracks"] = {t["version"]: t for t in tracks}


# ---------------------------------------------------------------- critère 2 : écouter, garder, redemander
def test_3_le_createur_ecoute_garde_la_deuxieme_et_en_redemande(stack):
    heard = {}
    for version, track in state["tracks"].items():
        file = codex(stack, "GET", f"/music/{track['id'].split('/', 1)[1]}/file")
        assert file.headers["content-type"].startswith("audio/wav"), file.headers
        rate, channels, seconds, _ = wav_info(file.content)
        assert (rate, channels) == (32000, 2) and 120 <= seconds <= 160, (rate, channels, seconds)
        heard[version] = file.content
    assert len(set(map(len, heard.values()))) > 1 or len(set(heard.values())) == 3  # trois versions différentes
    kept = state["tracks"][2]
    decided = codex(stack, "POST", f"/music/{kept['id'].split('/', 1)[1]}/decision",
                    json={"expected_revision": kept["revision"], "status": "kept"}).json()
    assert decided["status"] == "kept", decided
    every = {t["version"]: t["status"] for t in library(stack, ELVES, rejected=True)["items"]}
    assert every == {1: "rejected", 2: "kept", 3: "rejected"}, every
    # MG-4 : seul le gardé reste dans la bibliothèque de l'univers.
    assert [t["id"] for t in library(stack)["items"]] == [kept["id"]]
    state["kept"] = kept
    # La préparation place le morceau gardé dans la scène, à la place de la bibliothèque libre.
    element = prepare(stack, ELVES, lambda e: e["origin"] == "generated", "morceau gardé jamais placé dans la scène")
    assert element["status"] == "ready" and element["data"]["music_id"] == kept["id"], element
    assert element["media"]["assets"] == [kept["asset_ref"]], element
    # « Une autre version » : la même description, une autre graine.
    seeds = {c["seed"] for c in stack.music_generations()}
    again = codex(stack, "POST", "/music/requests", json={"description": kept["description"], "style": kept["style"],
                                                           "scene_id": ELVES, "versions": 2}, expect=(202,)).json()
    assert again["status"] == "pending", again
    fresh = wait("autre version", lambda: [t for t in library(stack, ELVES)["items"] if t["request_id"] == again["id"]]
                 if len([t for t in library(stack, ELVES)["items"] if t["request_id"] == again["id"]]) == 2 else None,
                 timeout=300)
    assert all(t["status"] == "to_review" for t in fresh), fresh
    assert {c["seed"] for c in stack.music_generations()} - seeds, "même graine : pas une autre version"


# ---------------------------------------------------------------- critère 3 : au pupitre, en boucle sans coupure
def test_4_le_morceau_garde_se_joue_en_boucle_sans_coupure_au_pupitre(stack):
    start_game(stack)
    offered = table(stack, "admin", "GET", "/ambiance/universe-music").json()
    offered = offered.get("items", offered)
    ids = {t["id"]: t["status"] for t in offered}
    kept = state["kept"]
    assert ids.get(kept["id"]) == "kept", offered
    rejected = [t["id"] for v, t in state["tracks"].items() if v != 2]
    assert not set(rejected) & set(ids), "morceau rejeté proposé au pupitre"
    # MG-10 : une nouvelle version « à écouter » est jouable aussi, marquée comme telle.
    assert sorted(ids.values()) == ["kept", "to_review", "to_review"], ids
    refused = write(stack, "POST", "/ambiance/audio", {"track": rejected[0]}, expect=None)
    assert refused.status_code == 422, refused.text
    write(stack, "POST", "/ambiance/audio", {"track": kept["id"]})
    heard = table(stack, "alice", "GET", "/state").json()["ambiance"]
    assert heard["track"] == kept["id"], heard
    file = table(stack, "alice", "GET", f"/ambiance/universe-music/{kept['id'].removeprefix('music/')}")
    rate, channels, seconds, _ = wav_info(file.content)
    assert (rate, channels) == (32000, 2) and 120 <= seconds <= 160, (rate, channels, seconds)
    junction = seam(file.content)
    measure("jointure du morceau gardé", junction)
    # MG-8 : même niveau de part et d'autre de la jointure (3 dB, le serveur en admet 6), pas de silence aux bords, et pas
    # de saut plus grand qu'un pas ordinaire du morceau.
    assert junction["jump_db"] <= 3 and junction["floor_dbfs"] >= -40 and junction["sample_step"] <= 1.0, junction
    other = [t for t in offered if t["status"] == "to_review"][0]["id"]
    assert table(stack, "alice", "GET", f"/ambiance/universe-music/{other.removeprefix('music/')}", expect=None).status_code == 404
    close_game(stack)


# ---------------------------------------------------------------- §7, §13 : génération indisponible
def test_5_pc_eteint_la_bibliotheque_libre_reste_la_source(stack):
    stack.stop_music_pc()
    before = len(stack.music_generations())
    element = prepare(stack, CAVE, lambda e: e["status"] == "ready", "scène bloquée sans PC de calcul")
    assert from_bank(element, MYSTERY), element

    def closed():  # la demande échoue (PC éteint) ou n'a pas été enregistrée (rpg-media l'a refusée d'emblée)
        requests = library(stack, CAVE)["requests"]
        return "non enregistrée" if not requests else requests[0].get("error_code") or "failed" \
            if requests[0]["status"] == "failed" else None
    measure("demande PC éteint", wait("demande close sans PC de calcul", closed, timeout=180))
    element = prepare(stack, CAVE, lambda e: e["status"] == "ready", "scène bloquée après l'échec")
    assert from_bank(element, MYSTERY), element
    assert library(stack, CAVE)["items"] == [] and len(stack.music_generations()) == before
