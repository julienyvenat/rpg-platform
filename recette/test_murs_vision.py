"""Recette des murs, portes, vision et éclairage (CDC « Murs, portes, vision et éclairage » v1.0, lot 9, §13 et §14
critères 1 à 6).

Une partie de « Le Phare des Brumes » au MJ IA, sur la vraie pile (support/stack.py) : seuls le modèle (fournisseur
factice réactif, quelques réponses écrites d'avance) et les octets des médias sont factices. L'hôte `admin` mène,
`alice` (magicienne humaine, sans vision dans le noir) et `dave` (guerrière naine, vision dans le noir) jouent. Quatre
écrans écoutent la table : alice, dave, l'hôte (vue MJ) et la **vraie télé**, rattachée par l'hôte au code qu'elle affiche (P-5) (cookie
TV, sans compte). Les tests se suivent : chacun reprend l'état laissé par le précédent.

Le donjon (30 × 20 cases, une case = 5 ft), importé d'une scène Foundry VTT, puis du même plan en Universal VTT :

    x: 0         10         20         30
    y=0 +----------+----------+----------+
        | salle de F cour     |          |      F : fenêtre (bloque le passage, pas la vue)
        | garde    F sentinelle  salle   |      D1 : porte fermée ; D2 : porte verrouillée (crochetage, DD caché)
        | (brasero)| espion   |  du chef |      D3 : porte secrète (Perception passive)
    y=9 |          +----------+ (brasero)|
        |          D1 couloir D2  chef   |      rôdeur dans le couloir sombre ; trésorier dans la salle secrète
    y=11|          +---D3-----+          |
        |          | salle    |          |
        |          | secrète  |          |
    y=20+----------+----------+----------+

1. Import (critère 1) : scène Foundry (murs, fenêtre, portes, porte secrète et verrouillée, lumières, éléments hors v1
   rapportés) et fichier Universal VTT ; le créateur corrige les difficultés dans le Studio ; la table copie la carte.
2. Salle de garde (critères 2, 3 et 4) : chacun ne voit que ce que voit son personnage ; la fenêtre laisse voir la
   sentinelle à alice, mais pas passer ; la télé voit le groupe, le MJ tout ; l'ambiance suit l'horloge, puis le MJ la
   force (souterrain).
3. Couloir sombre (critères 2, 4, 5 et 6) : la porte s'ouvre d'un clic ; la torche d'alice ; le rôdeur dans la
   pénombre est une silhouette pour alice, net pour dave (vision dans le noir) ; torche éteinte, alice ne voit plus rien.
4. MJ IA (MV-29) : sa vision par personnage, son narrateur ne nomme pas qui n'est pas vu ; une narration qui nomme le
   chef caché est refusée par la relecture et réécrite.
5. Porte secrète (critère 5) : jamais envoyée avant sa découverte par la Perception passive d'alice, puis porte normale ;
   la salle secrète, son trésorier en silhouette.
6. Porte verrouillée (critère 5) : un clic ne l'ouvre pas, le crochetage est un jet du moteur au DD caché.
7. Mémoire et MJ (MV-7, MV-10, MV-24, MV-25) : zones explorées sans leurs créatures, brouillard révélé, passe-muraille.
8. Contrôle des fuites (critère 3) : tous les messages WebSocket, REST et MCP reçus par les joueurs et la télé.
9. Navigateur (§13) : télé appairée, téléphone d'alice et PC du MJ : calque de vision, aucune créature cachée dans la
   page, images par seconde.
10. Performance (§7, §13) : carte de référence (500 murs, 20 jetons, 30 lumières), recalcul après un déplacement.
"""
import base64
import json
import random
import re
import statistics
import struct
import subprocess
import threading
import time
import zlib
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import connect

from support.screen import Listener
from support.stack import ROOT, Stack, missing_reason, python
from test_phare_des_brumes import DATA, EDITION, SCENARIO, SLUG, UNIVERSE

PASSWORD = "A-private-long-password"  # comptes de la pile (support/hub.py, qu'on n'importe pas : il lance le hub)
W, H, GRID = 30, 20, 50  # cases ; pixels par case de l'image importée
MAP, UVTT_MAP = "map/donjon-des-brumes", "map/donjon-des-brumes-uvtt"
# PNJ du donjon (bandits du SRD) : identifiant, nom, case (coin haut gauche). Tous sont des pions PUBLICS : seule la
# vision calculée par la table décide qui les voit.
NPCS = {"sentinelle": ("npc/sentinelle-de-la-cour", "Sentinelle de la cour", 15, 3),
        "espion": ("npc/espion-des-brumes", "Espion des brumes", 19, 8),  # coin sombre de la cour : jamais vu
        "rodeur": ("npc/rodeur-du-couloir", "Rôdeur du couloir", 17, 9),
        "tresorier": ("npc/tresorier-des-naufrageurs", "Trésorier des naufrageurs", 15, 16),
        "chef": ("npc/chef-des-naufrageurs", "Chef des naufrageurs", 24, 10)}
START = {"alice": (5, 4), "dave": (4, 15)}
SCREENS = ("alice", "dave", "admin", "tv")
PLAYERS = ("alice", "dave", "tv")  # écrans qui ne doivent recevoir que ce que voit le groupe
# Ce qu'un joueur ou la télé ne reçoit jamais (vision.md, « Projection joueur ») : clés des données du MJ.
GM_KEYS = {"secret", "discovered", "dc", "spotted_by", "senses", "through_walls"}
state = {}


# ---------------------------------------------------------------- le donjon
def segments():
    """Murs du donjon en cases : (type, x0, y0, x1, y1, porte, secrète)."""
    return [
        ("wall", 0, 0, 30, 0, None, False), ("wall", 30, 0, 30, 20, None, False),
        ("wall", 30, 20, 0, 20, None, False), ("wall", 0, 20, 0, 0, None, False),
        # x = 10 : fenêtre sur la cour, porte D1 vers le couloir
        ("wall", 10, 0, 10, 2, None, False), ("window", 10, 2, 10, 5, None, False), ("wall", 10, 5, 10, 9, None, False),
        ("door", 10, 9, 10, 11, "closed", False), ("wall", 10, 11, 10, 20, None, False),
        # le couloir : y = 9 au nord, y = 11 au sud avec la porte secrète D3
        ("wall", 10, 9, 20, 9, None, False),
        ("wall", 10, 11, 14, 11, None, False), ("door", 14, 11, 16, 11, "closed", True), ("wall", 16, 11, 20, 11, None, False),
        # x = 20 : porte verrouillée D2 vers la salle du chef
        ("wall", 20, 0, 20, 9, None, False), ("door", 20, 9, 20, 11, "locked", False), ("wall", 20, 11, 20, 20, None, False)]


LIGHTS = [(5, 10, 20, 40, "#ff9933"),  # brasero de la salle de garde
          (15, 4, 15, 25, "#ffe0a0"),  # lanterne de la cour
          (25, 10, 20, 40, "#ff7a33")]  # brasero de la salle du chef


def png(width, height):
    """Image PNG grise aux proportions de la scène (bibliothèque standard)."""
    raw = b"".join(b"\x00" + bytes([90]) * width for _ in range(height))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
                            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")).decode()


def foundry_scene():
    """« Export Data » d'une scène Foundry VTT v12 (marge de 25 %), avec deux murs et une lumière hors v1."""
    pad_x, pad_y = 8 * GRID, 5 * GRID  # marge de Foundry arrondie à la case : ceil(1500 × 0,25 / 50) × 50, ceil(250 / 50) × 50
    walls = []
    for kind, x0, y0, x1, y1, door, secret in segments():
        c = [pad_x + x0 * GRID, pad_y + y0 * GRID, pad_x + x1 * GRID, pad_y + y1 * GRID]
        walls.append({"c": c, "move": 20, "sight": 0 if kind == "window" else 20, "dir": 0,
                      "door": (2 if secret else 1) if kind == "door" else 0, "ds": 2 if door == "locked" else 0})
    walls += [{"c": [pad_x + 2 * GRID, pad_y + 18 * GRID, pad_x + 4 * GRID, pad_y + 18 * GRID], "move": 20, "sight": 10,
               "dir": 0, "door": 0, "ds": 0},  # mur de terrain (hors v1)
              {"c": [pad_x + 2 * GRID, pad_y + 19 * GRID, pad_x + 4 * GRID, pad_y + 19 * GRID], "move": 20, "sight": 20,
               "dir": 1, "door": 0, "ds": 0}]  # mur à sens unique (hors v1)
    lights = [{"x": pad_x + x * GRID, "y": pad_y + y * GRID, "config": {"bright": bright, "dim": dim, "color": color},
               "hidden": False} for x, y, bright, dim, color in LIGHTS]
    lights.append({"x": pad_x + 25 * GRID, "y": pad_y + 18 * GRID, "config": {"bright": 5, "dim": 10, "negative": True}})
    return {"name": "Donjon des brumes", "width": W * GRID, "height": H * GRID, "padding": 0.25,
            "grid": {"type": 1, "size": GRID, "distance": 5, "units": "ft"}, "walls": walls, "lights": lights, "notes": []}


def uvtt_file():
    """Le même plan en Universal VTT (Dungeondraft) : murs en lignes brisées, portes, lumières ; image dans le fichier."""
    walls = [[{"x": x0, "y": y0}, {"x": x1, "y": y1}] for kind, x0, y0, x1, y1, door, _ in segments() if kind != "door"]
    portals = [{"position": {"x": (x0 + x1) / 2, "y": (y0 + y1) / 2}, "bounds": [{"x": x0, "y": y0}, {"x": x1, "y": y1}],
                "rotation": 0, "closed": True, "freestanding": False}
               for kind, x0, y0, x1, y1, door, _ in segments() if kind == "door"]
    lights = [{"position": {"x": x, "y": y}, "range": dim / 5, "intensity": 1, "color": "ff" + color[1:], "shadows": True}
              for x, y, bright, dim, color in LIGHTS]
    return {"format": 0.3, "resolution": {"map_origin": {"x": 0, "y": 0}, "map_size": {"x": W, "y": H},
                                          "pixels_per_grid": GRID},
            "line_of_sight": walls, "objects_line_of_sight": [], "portals": portals, "lights": lights,
            "environment": {"baked_lighting": False}, "image": png(W * 10, H * 10)}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("murs-vision"), DATA["sounds"]).start()
    try:
        yield value
    finally:
        state["stop"] = True
        for screen in state.get("screens", {}).values():
            screen.close()
        value.stop()


# ---------------------------------------------------------------- appels
def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def codex(stack, method, path, user="admin", **kw):
    return stack.api("codex", method, f"/api/v1/universes/{SLUG}{path}", stack.user_token(user, "codex"), **kw)


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def mcp(stack, user, service, name, arguments):
    response = httpx.post(stack.urls[service] + "/mcp", timeout=30, trust_env=False, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        headers={"Authorization": "Bearer " + stack.user_token(user, service),
                 "Accept": "application/json, text/event-stream"})
    assert response.status_code == 200, response.text
    body = response.json()
    return body.get("result") or body.get("error")


def gm_script(stack, role, *items):
    stack.command("gm-agents", op="script", role=role, items=list(items))


def version(stack, user="admin"):
    return table(stack, user, "GET", "/state").json()["version"]


def write(stack, method, path, body, user="admin", **kw):
    """Commande de table (hôte par défaut), à la version courante de l'état."""
    return table(stack, user, method, path, json={"operation_id": str(uuid4()), "expected_version": version(stack, user),
                                                  **body}, **kw)


def token(name):
    """Identifiant `token/<uuid>` du pion d'un joueur (`alice`, `dave`) ou d'un PNJ du donjon (clé de NPCS)."""
    return state["tokens"][state["characters"][name] if name in state["characters"] else "codex:" + NPCS[name][0]]


def uuid_of(name):
    return token(name).split("/", 1)[1]


def move(stack, name, x, y, user=None, **kw):
    """Déplacement d'un pion par son joueur (alice, dave) ou par le MJ (PNJ), qui respecte les murs (lot 6)."""
    user = user or (name if name in ("alice", "dave") else "admin")
    return write(stack, "POST", f"/tokens/{uuid_of(name)}/move", {"x": x, "y": y}, user=user, **kw)


def use_door(stack, user, door, method=None, **kw):
    """Un clic sur une porte (MV-20), ou un crochetage (`pick`, MV-21), par le joueur de ce personnage."""
    return write(stack, "POST", "/doors/use", {"wall_id": state["d"][door], "token_id": token(user)}
                 | ({"method": method} if method else {}), user=user, **kw)


def view(stack, user):
    """État projeté pour cet écran (REST) : un joueur, l'hôte, ou la télé appairée (`tv`)."""
    if user == "tv":
        response = state["tv_http"].get(f"/api/v1/sessions/{state['session']}/state")
        assert response.status_code == 200, response.text
        return response.json()
    return table(stack, user, "GET", "/state").json()


def creatures(value):
    """Pions de PNJ d'un état projeté : {identifiant du pion: pion}. Un PNJ que le codex n'a pas révélé arrive en
    « Créature inconnue » (`codex:npc/unknown`) même vu : seul l'identifiant du pion dit lequel c'est."""
    tokens = value.get("tokens") or []
    return {t["id"]: t for t in (tokens.values() if isinstance(tokens, dict) else tokens)
            if str(t.get("source_ref", "")).startswith("codex:")}


def sent(value, name):
    """Le PNJ `name` est-il dans cet état projeté, et avec quelle perception (`seen`, `spotted`) ?"""
    found = creatures(value).get(token(name))
    return None if found is None else found.get("perception", "seen")


def silhouettes(value):
    return [t for t in creatures(value).values() if t.get("perception") == "spotted"]


def cell(value, x, y, layer="cells"):
    """Case (x, y) de `vision.cells` (0 non explorée, 1 explorée, 2 visible) ou de `vision.light` (0, 1, 2)."""
    grid = (value.get("vision") or {}).get(layer)
    width = value["map"]["width"]
    return int(grid[y * width + x]) if grid else None


def doors(value):
    return {d["id"]: d for d in (value.get("vision") or {}).get("doors") or []}


def keys(value, found=None):
    """Toutes les clés d'un document JSON, à toute profondeur.

    Un jet (`hidden_roll_id`) porte un `secret` booléen public : la demande du MJ est secrète, le joueur le voit et
    ne verra pas le résultat (rpg-table, `PUBLIC_REQUESTED`). Ce n'est pas le `secret` d'un mur ou d'une porte."""
    found = set() if found is None else found
    if isinstance(value, dict):
        roll = "hidden_roll_id" in value
        for key, item in value.items():
            if not (roll and key == "secret"):
                found.add(key)
            keys(item, found)
    elif isinstance(value, list):
        for item in value:
            keys(item, found)
    return found


def walls_lists(value, found=None):
    """Listes de murs (`walls: [...]`) d'un document, à toute profondeur."""
    found = [] if found is None else found
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "walls" and isinstance(item, list):
                found.append(item)
            walls_lists(item, found)
    elif isinstance(value, list):
        for item in value:
            walls_lists(item, found)
    return found


def no_gm_data(label, value):
    """Rien de ce qui est réservé au MJ : ni murs, ni secret, ni difficulté, ni sens, ni repérage."""
    assert not GM_KEYS & keys(value), (label, sorted(GM_KEYS & keys(value)))
    assert not walls_lists(value), (label, "liste de murs")


def test_0_le_controle_de_fuites_distingue_le_secret_d_un_jet_de_celui_d_un_mur():
    roll = {"type": "hidden_roll.updated", "hidden_roll": {"hidden_roll_id": "h1", "kind": "requested", "secret": True}}
    no_gm_data("jet secret demandé", roll)
    for leak in ({"walls": [{"id": "d3", "secret": True}]}, {"vision": {"doors": [{"id": "d3", "secret": True}]}},
                 {"hidden_roll": {"hidden_roll_id": "h1", "walls": [{"secret": True}]}},
                 {"hidden_roll": {"hidden_roll_id": "h1", "door": {"secret": True}}}):
        with pytest.raises(AssertionError):
            no_gm_data("fuite", leak)


def never_named(label, value, *names):
    """Aucune mention d'un PNJ par son identifiant du codex ou son nom (le pion d'une créature perçue, lui, arrive)."""
    text = json.dumps(value, ensure_ascii=False)
    for name in names:
        npc, title, *_ = NPCS[name]
        for needle in (npc, title):
            assert needle not in text, (label, name, needle)


def screens_since(marks):
    return {name: [event for _, event in state["screens"][name].since(marks[name])] for name in SCREENS}


def marks():
    return {name: screen.mark() for name, screen in state["screens"].items()}


def wait_version(screens, target, timeout=20.0):
    """Chaque écran a reçu l'état de la version `target` (ou plus récente)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        late = [name for name in screens if latest(state["screens"][name]) < target]
        if not late:
            return
        time.sleep(0.05)
    pytest.fail(f"état {target} non reçu par {late}")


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


def latest(screen):
    """Dernière version d'état reçue par un écran (`state.snapshot`, `state.updated`)."""
    found = 0
    for _, event in screen.since(0, "state.snapshot", "state.updated"):
        payload = event.get("payload") or {}  # `state.updated` : {state, version} ; `state.snapshot` : l'état versionné
        if isinstance(payload.get("version"), int):
            found = max(found, payload["version"])
    return found


def last_state(screen):
    """Dernier état projeté reçu par un écran."""
    for _, event in reversed(screen.since(0, "state.snapshot", "state.updated")):
        payload = event.get("payload") or {}
        value = payload.get("state") if isinstance(payload.get("state"), dict) else payload
        if isinstance(value, dict) and "tokens" in value:
            return value
    return None


class TvScreen:
    """La télé du salon (P-5) : elle affiche son code, l'hôte la rattache depuis le hub ; cookie TV et origine de la
    table, aucun compte."""

    def __init__(self, stack):
        base = stack.urls["table"]
        self.http = httpx.Client(base_url=base, timeout=30, trust_env=False, headers={"Origin": base})
        page = self.http.get("/tv")
        code = re.search(r'class="tv-code"[^>]*>([^<]+)<', page.text).group(1).strip()
        hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/tv", json={"code": code})
        paired = self.http.get("/tv")
        assert paired.status_code == 303 and paired.headers["location"].endswith(f"{state['session']}/tv"), paired.text
        cookie = "; ".join(f"{name}={value}" for name, value in self.http.cookies.items())
        self.ws = connect(base.replace("http:", "ws:") + f"/api/v1/sessions/{state['session']}/ws",
                          additional_headers={"Cookie": cookie, "Origin": base}, subprotocols=["rpg-table.v1"])
        self.ws.send(json.dumps({"v": 1, "type": "resume", "request_id": str(uuid4()), "payload": {"after_seq": 0}}))
        self.events, self.stopped = [], threading.Event()
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    read, mark, since, wait = Listener.read, Listener.mark, Listener.since, Listener.wait

    def close(self):
        self.stopped.set()
        self.ws.close()
        self.http.close()


# ---------------------------------------------------------------- mise en place
def test_0_partie_au_mj_ia(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    for npc, name, *_ in NPCS.values():  # bandits du SRD, un pion chacun
        codex(stack, "POST", "/entities", json={
            "universe_id": UNIVERSE, "id": npc, "type": "npc", "visibility": "gm", "name": {"fr": name, "en": None},
            "data": {"stat_block": {"base": {"ref": "rules:monster/bandit", "edition_id": EDITION}}}})
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "ai", "expected_players": 2,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    state.update(session=lobby["session_id"].removeprefix("session/"), campaign=lobby["campaign_id"], characters={})
    stack.refresh_membership_tokens()
    for user, pregen in (("alice", "magicien-humain"), ("dave", "guerriere-naine")):
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        state["characters"][user] = hub(stack, user, "PUT", f"/api/v1/games/{state['session']}/seat",
                                        json={"pregen": pregen}).json()["character_ref"]
    started = hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/start").json()
    assert started["table"]["ai_gm"] == "connected", started["table"]
    threading.Thread(target=present, args=(stack,), daemon=True).start()
    tv = TvScreen(stack)
    state["tv_http"] = tv.http
    state["screens"] = {name: Listener(stack, name, state["session"]) for name in ("alice", "dave", "admin")} | {"tv": tv}
    write(stack, "PATCH", "/map", {"map": {"width": W, "height": H}})
    for user, (x, y) in START.items():
        write(stack, "POST", "/tokens", {"source_ref": state["characters"][user], "name": {"fr": user}, "x": x, "y": y,
                                         "visibility": "public"})
    for npc, name, x, y in NPCS.values():
        write(stack, "POST", "/tokens", {"source_ref": "codex:" + npc, "name": {"fr": name}, "x": x, "y": y,
                                         "visibility": "public"})
    state["tokens"] = {t["source_ref"]: t["id"] for t in view(stack, "admin")["tokens"]}
    # Carte sans murs : tout est visible, comme avant ce CDC (pas de champ `vision`).
    before = view(stack, "alice")
    assert "vision" not in before and len(creatures(before)) == len(NPCS), before.get("vision")


# ---------------------------------------------------------------- critère 1 : import et Studio
def test_1_le_donjon_importe_de_foundry_et_d_universal_vtt_a_ses_murs_portes_et_lumieres(stack):
    imported = codex(stack, "POST", "/maps/foundry", json={
        "id": MAP, "name": {"fr": "Donjon des brumes"}, "visibility": "players", "scene": foundry_scene(),
        "image_base64": png(W * 10, H * 10)}).json()
    report = imported["origin"]["import_report"]
    kinds = [w["kind"] for w in imported["walls"]]
    assert (report["walls"], report["windows"], report["doors"], report["lights"]) == (12, 1, 3, 3), report
    assert sorted(i["reason"] for i in report["ignored"]) == ["darkness", "one_way", "terrain"], report["ignored"]
    assert kinds.count("door") == 3 and kinds.count("window") == 1 and len(imported["lights"]) == 3
    by_place = {tuple(w["c"]): w for w in imported["walls"]}
    frac = lambda x0, y0, x1, y1: (round(x0 / W, 6), round(y0 / H, 6), round(x1 / W, 6), round(y1 / H, 6))  # noqa: E731
    state["walls"] = walls = {"d1": by_place[frac(10, 9, 10, 11)], "d2": by_place[frac(20, 9, 20, 11)],
                              "d3": by_place[frac(14, 11, 16, 11)], "window": by_place[frac(10, 2, 10, 5)]}
    assert walls["d2"]["door"] == "locked" and not walls["d2"]["secret"]
    assert walls["d3"]["door"] == "closed" and walls["d3"]["secret"] and not walls["d3"]["discovered"]
    assert walls["d1"]["door"] == "closed" and walls["window"]["kind"] == "window"
    state["foundry_report"] = report
    # Le même plan en Universal VTT (Dungeondraft) : murs, portes et lumières ; le format n'a ni fenêtre ni secret.
    uvtt = codex(stack, "POST", "/maps/uvtt", json={"id": UVTT_MAP, "name": {"fr": "Donjon (Dungeondraft)"},
                                                    "uvtt": uvtt_file()}).json()
    other = uvtt["origin"]["import_report"]
    assert (other["walls"], other["doors"], other["lights"], other["ignored_total"]) == (13, 3, 3, 0), other
    state["uvtt_report"] = other
    # Le créateur corrige dans le Studio (MV-3) : difficultés du crochetage et de la porte secrète, MJ seul. Celle de la
    # porte secrète est la Perception passive d'alice : sa découverte au passage est certaine (MV-23).
    passive = (next(t for t in view(stack, "admin")["tokens"] if t["id"] == token("alice")).get("senses") or {})
    state["passive"] = passive.get("passive_perception") or 10
    edited = [dict(w) | ({"dc": 12} if w["id"] == walls["d2"]["id"] else {})
              | ({"dc": state["passive"]} if w["id"] == walls["d3"]["id"] else {}) for w in imported["walls"]]
    saved = codex(stack, "PUT", f"/maps/{MAP.split('/')[1]}/walls", json={
        "expected_revision": imported["revision"], "walls": edited}).json()
    assert {w["id"]: w.get("dc") for w in saved["walls"]}[walls["d3"]["id"]] == state["passive"]
    # La table copie les murs et les lumières de la carte du codex (lus avec son jeton de service). Avant, la carte
    # sans murs montrait tout à tous : le contrôle des fuites part d'ici.
    state["walled"] = marks()
    state["walled_seq"] = max([0] + [e["seq"] for e in table(stack, "admin", "GET", "/events",
                                                             params={"after_seq": 0, "limit": 200}).json()["items"]])
    write(stack, "PUT", "/walls", {"source": "codex:" + MAP})
    copied = table(stack, "admin", "GET", "/walls").json()
    assert len(copied["walls"]) == 16 and len(copied.get("lights") or []) == 3, copied
    state["d"] = {key: wall["id"] for key, wall in walls.items()}


def error_code(response):
    return (response.json().get("error") or {}).get("code")


# ---------------------------------------------------------------- critères 2, 3 et 4 : la salle de garde
def test_2_chacun_ne_voit_que_ce_que_voit_son_personnage_la_tele_le_groupe_le_mj_tout(stack):
    alice, dave, gm, tv = (view(stack, user) for user in ("alice", "dave", "admin", "tv"))
    # alice voit la sentinelle par la fenêtre, dans la lumière de la lanterne de la cour (MV-4, MV-5).
    assert sent(alice, "sentinelle") == "seen" and cell(alice, 15, 3) == 2, alice.get("vision")
    assert all(sent(alice, name) is None for name in ("espion", "rodeur", "tresorier", "chef"))
    assert cell(alice, 15, 10) == 0 and cell(alice, 25, 10) == 0  # couloir et salle du chef, derrière les portes
    # dave, au sud de la salle, n'a pas la fenêtre dans l'axe : aucune créature.
    assert all(sent(dave, name) is None for name in NPCS), creatures(dave)
    # La télé montre le groupe (MV-8) ; le MJ voit tout (MV-9).
    assert sent(tv, "sentinelle") == "seen" and all(sent(tv, name) is None for name in NPCS if name != "sentinelle")
    assert all(sent(gm, name) == "seen" for name in NPCS)
    # Portes connues : D1 seulement, fermée ; ni la porte verrouillée hors de vue, ni la porte secrète.
    assert set(doors(alice)) == {state["d"]["d1"]} and doors(alice)[state["d"]["d1"]]["door"] == "closed", doors(alice)
    for label, value in (("alice", alice), ("dave", dave), ("tv", tv)):
        no_gm_data(label, value)
        never_named(label, value, *NPCS)  # le codex ne les a pas révélés : « Créature inconnue » même vus
    walls = {w["id"]: w for w in table(stack, "admin", "GET", "/walls").json()["walls"]}
    assert walls[state["d"]["d3"]]["secret"] and walls[state["d"]["d3"]]["dc"] == state["passive"]
    # La fenêtre bloque le passage (MV-4, MV-24) : aucun chemin vers la cour, refus clair, sans nouvelle version.
    before = version(stack)
    refused = move(stack, "alice", 14, 3, expect=(409,))
    assert error_code(refused) == "move_blocked" and version(stack) == before, refused.text


def test_2_l_ambiance_suit_l_horloge_puis_le_mj_la_force(stack):
    """Critère 4 (MV-17) : des lumières sans ambiance choisie suivent l'horloge ; minuit, puis midi, puis souterrain."""
    corner = (5, 19)  # coin de la salle de garde, hors de portée du brasero
    night = view(stack, "alice")
    assert night["vision"]["ambiance"] == "night" and cell(night, *corner) != 2, night["vision"]["ambiance"]
    write(stack, "POST", "/clock", {"seconds": 12 * 3600})
    day = view(stack, "alice")
    assert day["vision"]["ambiance"] == "day" and cell(day, *corner) == 2 and cell(day, *corner, "light") == 2
    write(stack, "POST", "/ambiance", {"ambiance": "underground"})
    below = view(stack, "alice")
    assert below["vision"]["ambiance"] == "underground" and cell(below, *corner) == 1  # vue tout à l'heure : grisée
    assert view(stack, "admin")["vision"].get("ambiance_setting") == "underground"


# ---------------------------------------------------------------- critères 2, 4, 5 et 6 : le couloir sombre
def test_3_le_couloir_sombre_la_torche_et_l_ennemi_en_silhouette(stack):
    # Une torche pour alice (MV-14) ; la porte D1, fermée, ne laisse aucun chemin (MV-24).
    write(stack, "PATCH", f"/tokens/{uuid_of('alice')}", {"light": {"bright": 20, "dim": 40, "on": True}})
    assert error_code(table(stack, "alice", "GET", f"/tokens/{uuid_of('alice')}/path", params={"x": 12, "y": 10},
                            expect=(409,))) == "move_blocked"
    move(stack, "alice", 9, 9)
    opened = use_door(stack, "alice", "d1").json()  # un clic, son jeton est adjacent (MV-20)
    assert doors(view(stack, "alice"))[state["d"]["d1"]]["door"] == "open", opened
    path = table(stack, "alice", "GET", f"/tokens/{uuid_of('alice')}/path", params={"x": 11, "y": 9}).json()
    assert [9, 9] in [list(p) if isinstance(p, list) else [p["x"], p["y"]] for p in path["path"]], path
    move(stack, "alice", 11, 9)
    move(stack, "dave", 8, 10)
    alice, dave, tv = (view(stack, user) for user in ("alice", "dave", "tv"))
    # Le rôdeur est à 30 ft de la torche, dans sa pénombre : silhouette pour alice (MV-12), sans nom ni portrait ni
    # état ; net pour dave, dont la vision dans le noir voit la pénombre comme la lumière vive (MV-15).
    assert sent(alice, "rodeur") == "spotted" and cell(alice, 17, 9, "light") == 1, alice["vision"]
    shape = creatures(alice)[token("rodeur")]
    assert shape["source_ref"] == "codex:npc/unknown" and not shape.get("asset_ref") and not shape.get("rules"), shape
    assert sent(dave, "rodeur") == "seen" and sent(tv, "rodeur") == "seen"
    assert all(sent(value, "chef") is None and sent(value, "tresorier") is None for value in (alice, dave, tv))
    state["silhouette"] = {"alice": sent(alice, "rodeur"), "dave": sent(dave, "rodeur"), "tv": sent(tv, "rodeur")}
    # Torche éteinte par sa joueuse (MV-16) : dans le noir, alice ne voit plus le rôdeur ; dave si.
    write(stack, "POST", "/lights/toggle", {"token_id": token("alice"), "on": False}, user="alice")
    dark, tv_dark = view(stack, "alice"), view(stack, "tv")
    assert sent(dark, "rodeur") is None and cell(dark, 13, 9) != 2, dark["vision"]
    assert sent(tv_dark, "rodeur") == "seen"
    write(stack, "POST", "/lights/toggle", {"token_id": token("alice"), "on": True}, user="alice")
    assert sent(view(stack, "alice"), "rodeur") == "spotted"


# ---------------------------------------------------------------- MV-29 : le MJ IA ne raconte que ce qui est vu
REFUSED = "Le Chef des naufrageurs vous observe depuis la salle du fond, un sourire mauvais aux lèvres."  # refusée


def act(stack, text, user="alice"):
    """Action d'un joueur ; rend l'action une fois le tour du MJ IA terminé."""
    action = table(stack, user, "POST", "/actions", json={
        "operation_id": str(uuid4()), "character_ref": state["characters"][user], "text": text, "lang": "fr"},
        expect=(202,)).json()
    end = time.monotonic() + 120
    while time.monotonic() < end:
        value = table(stack, user, "GET", "/actions/" + action["action_id"].removeprefix("action/")).json()
        if value["status"] in ("completed", "failed", "cancelled", "uncertain"):
            assert value["status"] == "completed", value
            return value
        time.sleep(0.1)
    pytest.fail("tour du MJ IA inachevé")


def gm_events(stack):
    return [json.loads(line) for line in stack.log_tail("gm-agents", 10_000_000).splitlines() if line.startswith("{")]


def test_4_le_mj_ia_connait_la_vision_de_chaque_personnage_et_ne_raconte_que_ce_qui_est_vu(stack):
    party = mcp(stack, "admin", "table", "get_party_vision", {"session_id": state["session"]})
    assert not party.get("isError"), party
    vision = party["structuredContent"]
    seen = {c["name"]["fr"] if isinstance(c.get("name"), dict) else c.get("name"): c
            for c in vision["characters"] if isinstance(c, dict)}
    perceived = {c["token_id"] if "token_id" in c else c.get("id"): c.get("perceived") for c in vision["creatures"]}
    assert perceived[token("rodeur")] == "seen" and perceived[token("chef")] is None, perceived  # dave le voit net
    assert perceived[token("espion")] is None and perceived[token("tresorier")] is None
    state["party_vision"] = {name: [c.get("perception") for c in value.get("creatures") or []] for name, value in seen.items()}
    # Le narrateur nomme le chef, qu'aucun personnage ne voit : la relecture le refuse (étage 1 : doute `npc_unseen`,
    # étage 2 : « oui, il est montré comme vu ») et le narrateur réécrit.
    # Premier tour de la séance : la relecture lit ses faits à froid (mémoire, scénario, table, vision) et peut dépasser
    # son plafond de ~300 ms ; son étage 2 arrive alors en retard et corrige au tour suivant (GF-19, recette des
    # garde-fous). Un tour sans PNJ d'abord, caches chauds ensuite.
    gm_script(stack, "narrator", "La torche crépite ; l'air du couloir sent la vase.\nCITE {}")
    act(stack, "Je tends l'oreille.")
    mark = marks()
    before = len(stack.command("gm-agents", op="role_prompts", role="narrator")["prompts"])
    gm_script(stack, "narrator", REFUSED + "\nCITE {}",
              "Au fond du couloir, à la lisière de la torche, une forme indistincte remue.\nCITE {}")
    gm_script(stack, "safety", {"answers": [{"question": 1, "yes": True}]})
    act(stack, "Je scrute le fond du couloir.")
    prompts = stack.command("gm-agents", op="role_prompts", role="narrator")["prompts"][before:]
    # Contexte du narrateur (MV-29) : ce que perçoit chaque personnage ; les créatures que personne ne perçoit sont
    # comptées, jamais nommées.
    assert prompts and "narrate only what the characters perceive" in prompts[0], prompts[:1]
    state["narrator_prompt"] = prompts[0]
    assert NPCS["chef"][1] not in prompts[0], prompts[0][-1500:]
    # La relecture lève le doute `npc_unseen` (étage 1) ; son étage 2 refuse. À temps (≤ ~300 ms), le tour est réécrit ;
    # en retard, le tour est parti et le refus corrige le tour suivant (GF-19, jamais de tour bloqué).
    end = time.monotonic() + 30
    while time.monotonic() < end:
        review = [e for e in gm_events(stack) if e.get("event") == "turn.review" and e.get("reason") == "npc_unseen"]
        if review and review[-1]["code"] in ("rewritten", "late_refused"):
            break
        time.sleep(0.2)
    assert review and review[-1]["code"] in ("rewritten", "late_refused"), review
    state["review"] = [(r["code"], r["stage"], r.get("duration_ms")) for r in review]
    shown = {name: [e["payload"]["data"]["text"] for e in events if e["type"] == "agent.narration"]
             for name, events in screens_since(mark).items()}
    if review[-1]["code"] == "rewritten":
        for name in PLAYERS:
            assert shown[name] and all(NPCS["chef"][1] not in text for text in shown[name]), (name, shown[name])
            assert any("forme indistincte" in text for text in shown[name]), (name, shown[name])
        return
    # Refus tardif : le narrateur du tour suivant reçoit la correction, qu'il fait passer dans la fiction.
    seen_prompts = len(stack.command("gm-agents", op="role_prompts", role="narrator")["prompts"])
    gm_script(stack, "narrator", "Non : au fond, rien qu'une ombre que la torche n'atteint pas.\nCITE {}")
    act(stack, "Je scrute encore le fond du couloir.")
    after = stack.command("gm-agents", op="role_prompts", role="narrator")["prompts"][seen_prompts:]
    assert after and "do not name them or describe them as seen" in after[0], after[0][-1500:] if after else after


# ---------------------------------------------------------------- critère 5 : la porte secrète
def test_5_la_porte_secrete_n_existe_pour_les_joueurs_qu_une_fois_decouverte(stack):
    # Avant : un clic sur la porte secrète répond comme sur une porte qui n'existe pas (404), en REST et en MCP.
    hidden = use_door(stack, "alice", "d3", expect=(404,))
    state["d"]["bogus"] = "w-999"
    bogus = use_door(stack, "alice", "bogus", expect=(404,))
    assert error_code(hidden) == error_code(bogus), (hidden.text, bogus.text)
    tool = mcp(stack, "alice", "table", "use_door", {
        "session_id": state["session"], "operation_id": str(uuid4()), "expected_version": version(stack),
        "wall_id": state["d"]["d3"], "token_id": uuid_of("alice")})
    assert tool.get("isError") and tool["structuredContent"]["error"]["code"] == error_code(bogus), tool
    state["before_d3"] = marks()
    # alice longe le mur : sa Perception passive égale la difficulté, la porte est vue à la torche (MV-23).
    move(stack, "alice", 14, 10)
    alice = view(stack, "alice")
    found = doors(alice).get(state["d"]["d3"])
    assert found and set(found) == {"id", "c", "door"} and found["door"] == "closed", doors(alice)
    walls = {w["id"]: w for w in table(stack, "admin", "GET", "/walls").json()["walls"]}
    assert walls[state["d"]["d3"]]["discovered"] is True
    assert "secret_door_noticed" in stack.log_tail("table", 10_000_000)
    # Devenue une porte normale : un clic l'ouvre ; la salle secrète, le trésorier dans la pénombre de la torche.
    state["before_c"] = marks()
    use_door(stack, "alice", "d3")
    alice, dave, tv = (view(stack, user) for user in ("alice", "dave", "tv"))
    assert sent(alice, "tresorier") == "spotted" and sent(tv, "tresorier") == "spotted", creatures(alice)
    assert sent(dave, "tresorier") is None


# ---------------------------------------------------------------- critère 5 : la porte verrouillée
def test_6_la_porte_verrouillee_se_crochete_par_un_jet_du_moteur_au_dd_cache(stack):
    move(stack, "alice", 19, 10)
    assert error_code(use_door(stack, "alice", "d2", expect=(409,))) == "door_locked"
    state["before_d2"] = marks()
    tries = []
    for _ in range(40):
        answer = use_door(stack, "alice", "d2", method="pick").json()
        no_gm_data("crochetage", answer)
        assert answer.get("success") in (True, False), answer  # rpg-rules tranche : pas de renvoi au MJ
        tries.append(answer)
        if answer["success"]:
            break
    assert tries[-1]["success"], tries[-3:]
    state["picks"] = [(t.get("total") if "total" in t else (t.get("roll") or {}).get("total"), t["success"]) for t in tries]
    alice = view(stack, "alice")
    assert doors(alice)[state["d"]["d2"]]["door"] == "open" and sent(alice, "chef") == "seen", creatures(alice)


# ---------------------------------------------------------------- MV-7, MV-10, MV-24, MV-25 : mémoire et MJ
def test_7_les_zones_explorees_restent_grisees_sans_leurs_creatures(stack):
    alice, tv = view(stack, "alice"), view(stack, "tv")
    # La cour, vue par la fenêtre au début : explorée, grisée, mais la sentinelle n'y est plus envoyée (MV-7).
    assert cell(alice, 15, 3) == 1 and sent(alice, "sentinelle") is None and sent(tv, "sentinelle") is None
    # Le MJ révèle la cour (MV-10) : la carte s'y affiche, jamais l'espion qui s'y cache.
    assert cell(alice, 19, 8) == 0
    write(stack, "POST", "/vision/explored", {"action": "reveal", "area": {"x": 10, "y": 0, "w": 10, "h": 9}})
    alice = view(stack, "alice")
    assert cell(alice, 19, 8) == 1 and sent(alice, "espion") is None and sent(view(stack, "tv"), "espion") is None


def test_7_les_murs_bloquent_le_mj_sauf_passe_muraille(stack):
    blocked = move(stack, "sentinelle", 5, 3, expect=(409,))
    assert error_code(blocked) == "move_blocked", blocked.text
    write(stack, "PATCH", f"/tokens/{uuid_of('sentinelle')}", {"through_walls": True})  # MV-25
    move(stack, "sentinelle", 5, 3)
    assert sent(view(stack, "dave"), "sentinelle") == "seen"  # dave, dans la salle de garde, la voit arriver
    write(stack, "PATCH", f"/tokens/{uuid_of('sentinelle')}", {"through_walls": False})


# ---------------------------------------------------------------- critère 3 : contrôle des fuites
def first_index(events, needle):
    return next((i for i, event in enumerate(events) if needle in json.dumps(event, ensure_ascii=False)), None)


def history(stack, user, after):
    """Historique de la table (`GET /events`) tel que le lit cet écran, page après page."""
    found = []
    while True:
        params = {"after_seq": after, "limit": 200}
        if user == "tv":
            response = state["tv_http"].get(f"/api/v1/sessions/{state['session']}/events", params=params)
            assert response.status_code == 200, response.text
        else:
            response = table(stack, user, "GET", "/events", params=params)
        items = response.json()["items"]
        found += items
        if len(items) < 200:
            return found
        after = items[-1]["seq"]


def late_refusal(event):
    """La narration du test 4 qui nomme le chef, partie avant que la relecture la refuse en retard (GF-19)."""
    return state["review"][-1][0] == "late_refused" and event.get("type") == "agent.narration" \
        and ((event.get("payload") or {}).get("data") or {}).get("text") == REFUSED


def test_8_l_image_complete_du_donjon_n_atteint_aucun_joueur(stack):
    """L'image du donjon montre la salle secrète et tout le non-exploré : une carte 2D de combat n'atteint un joueur que par
    la table, brouillard noirci (test 9), jamais par le codex ni par la carte du monde de la table (YVE-564)."""
    campaign = {"campaign_ref": state["campaign"]}
    slug = MAP.split("/")[1]
    for params in (campaign, campaign | {"size": 512}):
        assert codex(stack, "GET", f"/maps/{slug}/image", user="alice", params=params, expect=(404,))
    assert codex(stack, "GET", f"/maps/{slug}/image", params=campaign | {"projection": "players"}, expect=(404,))
    assert table(stack, "alice", "GET", f"/world-map/{slug}/image", expect=(404,))
    assert table(stack, "admin", "GET", f"/world-map/{slug}/image?view=tv", expect=(404,))
    assert codex(stack, "GET", f"/maps/{slug}/image", params=campaign).content  # le MJ la garde


def test_8_aucun_secret_ne_quitte_le_serveur_websocket_rest_et_mcp(stack):
    """Tests par rôle (§13) : joueur, télé, MJ IA. Tout ce que les écrans des joueurs et la télé ont reçu depuis le début."""
    report = {}
    for name in PLAYERS:
        start = state["walled"][name]
        events = [event for _, event in state["screens"][name].events[start:]]
        for index, event in enumerate(events):
            no_gm_data(f"{name} WS {index} {event['type']}", event)
            # Seule exception : la narration du test 4 qui nomme le chef, si la relecture l'a refusée en retard (GF-19) ;
            # partie avant le refus, elle est corrigée au tour suivant (écart relevé, docs/recette-murs-vision.md).
            if not late_refusal(event):
                never_named(f"{name} WS {event['type']}", event, *NPCS)  # noms et identifiants du codex
            assert token("espion") not in json.dumps(event), (name, event["type"])  # jamais perçu par personne
        # Pas un mot de la porte secrète avant sa découverte, du chef avant l'ouverture de sa porte, du trésorier avant
        # celle de la salle secrète.
        for label, mark, needle in (("porte secrète", "before_d3", f'"{state["d"]["d3"]}"'),
                                    ("chef", "before_d2", token("chef")), ("trésorier", "before_c", token("tresorier"))):
            seen_at = first_index(events, needle)
            assert seen_at is None or seen_at >= state[mark][name] - start, (name, label, events[seen_at]["type"])
        report[name] = len(events)
    # REST : état et historique, des joueurs et de la télé ; murs et vision du groupe refusés.
    for user in ("alice", "dave", "tv"):
        current = view(stack, user)
        no_gm_data(f"{user} /state", current)
        never_named(f"{user} /state", current, *NPCS)
        items = history(stack, user, state["walled_seq"])
        if user == "tv":
            for path in ("/walls", "/vision/party"):
                assert state["tv_http"].get(f"/api/v1/sessions/{state['session']}{path}").status_code in (401, 403)
        else:
            for path in ("/walls", "/vision/party"):
                assert table(stack, user, "GET", path, expect=(403,))
        assert items
        for item in items:
            no_gm_data(f"{user} /events", item)
            if not late_refusal(item):
                never_named(f"{user} /events {item.get('type')}", item, *NPCS)
            assert token("espion") not in json.dumps(item)
    # MCP de la table : l'état projeté ; les murs et la vision du groupe, réservés au MJ.
    session = state["session"]
    shown = mcp(stack, "alice", "table", "get_table_state", {"session_id": session})
    assert not shown.get("isError"), shown
    no_gm_data("MCP get_table_state", shown)
    assert token("espion") not in json.dumps(shown)
    for name in ("get_map_walls", "get_party_vision"):
        refused = mcp(stack, "alice", "table", name, {"session_id": session})
        assert refused.get("isError") or "code" in refused, (name, refused)
    # Codex : la carte montrée aux joueurs, sans murs, lumières ni rapport d'import (REST et MCP).
    seen = codex(stack, "GET", f"/maps/{MAP.split('/')[1]}", user="alice", params={"campaign_ref": state["campaign"]}).json()
    assert not {"walls", "lights", "origin"} & set(seen), sorted(seen)
    no_gm_data("codex carte", seen)
    tool = mcp(stack, "alice", "codex", "get_map", {"universe_id": UNIVERSE.split("/")[1], "map_id": MAP,
                                                    "campaign_ref": state["campaign"]})
    no_gm_data("codex MCP get_map", tool)
    assert not walls_lists(tool) and "origin" not in keys(tool), tool
    # Le MJ, lui, a tout reçu : les cases du groupe et la vraie lumière par WebSocket (lot 7), les secrets par GET /walls.
    gm = last_state(state["screens"]["admin"])
    assert gm and (gm.get("vision") or {}).get("cells"), (gm or {}).get("vision")
    state["leaks"] = report


# ---------------------------------------------------------------- §13 dans un vrai navigateur
BOARD = "document.querySelector('rpg-battlemap')"
HELP_SEEN = ("const kept = Storage.prototype.getItem; Storage.prototype.getItem = function (key) "
             "{ return String(key).startsWith('rpg-table.help:') ? '{\"tutorial\": true}' : kept.call(this, key); };")


def board_tokens(page):
    """Pions dessinés par la carte de cet écran (libellés), une fois la carte et son calque de vision prêts."""
    # Attente côté Python : la CSP de la table (sans 'unsafe-eval') refuse le `wait_for_function` de Playwright.
    ready = (f"() => !!({BOARD} && {BOARD}.shadowRoot.querySelectorAll('.token').length"
             f" && {BOARD}.shadowRoot.querySelector('canvas.vision-layer'))")
    end = time.monotonic() + 30
    while not page.evaluate(ready):
        assert time.monotonic() < end, ("carte ou calque de vision absents", page.url, page.inner_text("body")[:1500])
        page.wait_for_timeout(200)
    return page.evaluate(f"() => [...{BOARD}.shadowRoot.querySelectorAll('.token')]"
                         ".map(t => t.getAttribute('aria-label') || t.textContent)")


def page_text(page):
    """Tout ce que la page contient : le document et l'intérieur de la carte."""
    return page.content() + page.evaluate(f"() => {BOARD} ? {BOARD}.shadowRoot.innerHTML : ''")


def recorded(page):
    """Messages WebSocket reçus par la page, notés depuis son ouverture."""
    frames = []
    page.on("websocket", lambda ws: ws.on("framereceived", lambda payload: frames.append(str(payload))))
    return frames


def sign_in(browser_, user, viewport, **device):
    page = browser_.new_context(viewport=viewport, locale="fr-FR", **device).new_page()
    page.add_init_script("Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8})")
    page.add_init_script(HELP_SEEN)  # tutoriel de la table déjà vu (écrans simplifiés, YVE-552)
    frames = recorded(page)
    page.goto(state["stack"].urls["hub"] + "/login")
    page.get_by_label("Identifiant", exact=True).fill(user)
    page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Se connecter", exact=True).click()
    page.get_by_role("heading", name=f"Bonjour, {user}.").wait_for()
    page.goto(f"{state['stack'].urls['table']}/sessions/{state['session']}")
    try:
        page.get_by_role("button", name="Rejoindre la session").click(timeout=15000)
    except Exception:  # noqa: BLE001 - déjà entré : pas de consentement à donner
        pass
    return page, frames


def test_9_parcours_navigateur_tele_telephone_et_pc_du_mj(stack):
    """§13 : calque de vision et pions de chaque écran dans Chromium ; aucune créature cachée dans la page ni dans ses
    messages ; images par seconde du calque (§7)."""
    sync_api = pytest.importorskip("playwright.sync_api")
    if not (ROOT / "rpg-hub" / "frontend" / "dist" / "index.html").exists():
        pytest.skip("pages du hub non construites (rpg-hub/frontend : npm run build)")
    state["stack"], shown, fps = stack, {}, {}
    write(stack, "POST", "/mode", {"mode": "exploration"})  # en narration, la télé montre le récit, pas la carte
    assert view(stack, "tv")["mode"] == "exploration", view(stack, "tv")["mode"]
    with sync_api.sync_playwright() as p:
        browser_ = p.chromium.launch(headless=True, chromium_sandbox=False)
        try:
            phone, phone_frames = sign_in(browser_, "alice", {"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            phone.get_by_role("button", name="Menu", exact=True).click(timeout=30000)  # ☰ Carte (écrans simplifiés, YVE-552)
            phone.get_by_role("dialog", name="Menu").get_by_role("button", name="Carte", exact=True).click()
            host, _ = sign_in(browser_, "admin", {"width": 1280, "height": 900})
            tv = browser_.new_context(viewport={"width": 1920, "height": 1080}, locale="fr-FR").new_page()
            tv.add_init_script("Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 8})")
            tv_frames = recorded(tv)
            tv.goto(stack.urls["table"] + "/tv")
            hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/tv",
                json={"code": tv.locator(".tv-code").text_content(timeout=30000).strip()})
            tv.wait_for_url("**/sessions/*/tv", timeout=30000)  # la page se recharge seule (3 s) jusqu'au rattachement
            for name, page in (("alice", phone), ("tv", tv), ("admin", host)):
                shown[name] = board_tokens(page)
            page_wait = 3500  # le calque mesure ses images par seconde sur une fenêtre glissante
            phone.wait_for_timeout(page_wait)
            for name, page in (("alice", phone), ("tv", tv), ("admin", host)):
                fps[name] = page.evaluate(f"{BOARD}.shadowRoot.querySelector('canvas.vision-layer').dataset.fps")
            # Le joueur et la télé : le chef (porte ouverte) en « Créature inconnue » sur la carte, aucun nom du codex ;
            # l'espion, que personne ne perçoit, nulle part dans la page ni dans ses messages (le journal peut garder la
            # narration refusée en retard au test 4, qui nomme le chef : la carte seule est relue pour les noms).
            for name, page, frames in (("alice", phone, phone_frames), ("tv", tv, tv_frames)):
                assert any("Créature inconnue" in label for label in shown[name]), (name, shown[name])
                never_named(f"carte {name}", page.evaluate(f"{BOARD}.shadowRoot.innerHTML"), *NPCS)
                whole = page_text(page) + "".join(frames)
                assert frames and token("espion") not in whole and uuid_of("espion") not in whole, name
                never_named(f"navigateur {name}", whole, "espion")
            # Le MJ : toutes les créatures, l'espion compris, par leur nom.
            assert any(NPCS["espion"][1] in label for label in shown["admin"]), shown["admin"]
        finally:
            browser_.close()
    # Images par seconde mesurées par le calque : notées. Sans GPU (NAS, CI), le calque peut tomber sous sa cible
    # (30 i/s au téléphone, 60 à la télé) et figer ses nuages, repli prévu (§7) ; la cible se vérifie sur les vrais écrans.
    # EX-DA-5 (rpg-table#70) : au téléphone les nuages sont fixes, le calque ne mesure donc rien ; la télé et le PC dérivent.
    assert all(value not in (None, "null") for name, value in fps.items() if name != "alice"), fps
    state["browser"] = {"pions": {name: len(labels) for name, labels in shown.items()}, "images_par_seconde": fps}


# ---------------------------------------------------------------- §7 et §13 : performance
def timed_moves(stack, count=10):
    """Le MJ déplace alice de case en case (placement libre) : durée de la commande REST, et délai jusqu'à ce que
    l'écran d'alice et la télé aient reçu leur nouvelle vue (calcul de la vision compris)."""
    took, shown = [], []
    for step in range(count):
        current = version(stack)  # hors chronomètre : l'état complet du MJ n'est pas le déplacement
        target = current + 1
        begin = time.monotonic()
        table(stack, "admin", "POST", f"/tokens/{uuid_of('alice')}/move", json={
            "operation_id": str(uuid4()), "expected_version": current, "x": 20 + step, "y": 30, "override_speed": True})
        took.append(time.monotonic() - begin)
        wait_version(("alice", "tv"), target)
        shown.append(time.monotonic() - begin)
    return statistics.median(took), statistics.median(shown)


# Coût serveur de la vision après un déplacement, sur une copie de la base de la table en cours de partie : la vue de
# chaque joueur et de la télé, avec le code de la table et dans son Python (même mesure que tests/test_vision.py).
VISION_COST = """
import json, sqlite3, statistics, sys, tempfile, time
from rpg_table.state import project_state
from rpg_table.store import Store
source, session, subjects, moved = sys.argv[1], sys.argv[2], json.loads(sys.argv[3]), sys.argv[4]
copy = tempfile.mkdtemp() + "/table.sqlite"
with sqlite3.connect(source) as live, sqlite3.connect(copy) as target:
    live.backup(target)
    campaign = target.execute("select campaign_ref from roomrecord where id = ?", (session,)).fetchone()[0]
store = Store("sqlite:///" + copy)
current, timings = store.current_state(session), []
hero = next(t for t in current["tokens"] if t["id"] == moved)
for step in range(15):  # médiane de quinze : la charge de la machine (NAS, CI) passe par à-coups
    hero["x"], hero["y"] = 40 + step, 31  # un déplacement : sa vue et sa torche sont à recalculer (pas de cache)
    start = time.perf_counter()
    for subject in subjects + [None]:
        project_state(current, "player", store.vision_view(current, campaign, "player", subject))
    timings.append(time.perf_counter() - start)
print(json.dumps([statistics.median(timings), min(timings)]))
"""


def vision_cost(stack):
    found = subprocess.run([str(python("table")), "-c", VISION_COST, str(stack.tmp / "table.sqlite"), state["session"],
                            json.dumps([stack.hub["alice"], stack.hub["dave"]]), token("alice")],
                           capture_output=True, text=True, timeout=120, cwd=str(ROOT / "rpg-table"))
    assert found.returncode == 0, found.stderr[-2000:]
    return json.loads(found.stdout.strip().splitlines()[-1])  # [médiane, minimum] en secondes


def test_10_carte_de_reference_500_murs_20_jetons_30_lumieres(stack):
    rng = random.Random(5)  # même carte que le test de rpg-table (tests/test_vision.py)
    walls = [{"id": f"w{i}", "kind": "wall", "c": [x / 60, y / 60, (x + dx) / 60, (y + dy) / 60]}
             for i, (x, y, dx, dy) in enumerate((rng.randrange(59), rng.randrange(59),
                                                 *rng.choice([(1, 0), (0, 1), (2, 0), (0, 2)])) for _ in range(500))]
    lights = [{"id": f"l{i}", "x": rng.random(), "y": rng.random(), "bright": 10, "dim": 20} for i in range(28)]
    write(stack, "PATCH", "/map", {"map": {"width": 60, "height": 60}})
    for index in range(20 - len(state["tokens"])):  # 20 jetons : deux héros et dix-huit PNJ
        npc, name, *_ = list(NPCS.values())[index % len(NPCS)]
        write(stack, "POST", "/tokens", {"source_ref": "codex:" + npc, "name": {"fr": name}, "x": rng.randrange(60),
                                         "y": rng.randrange(60), "visibility": "public"})
    write(stack, "PATCH", f"/tokens/{uuid_of('dave')}", {"light": {"bright": 20, "dim": 40, "on": True}})
    tokens = view(stack, "admin")["tokens"]
    assert len(tokens) == 20 and sum(1 for t in tokens if t.get("light")) == 2
    write(stack, "PUT", "/walls", {"walls": walls, "lights": lights})
    write(stack, "POST", "/ambiance", {"ambiance": "night"})
    with_walls = timed_moves(stack)
    assert view(stack, "alice")["vision"]["cells"]
    walls_cost = vision_cost(stack)
    write(stack, "PUT", "/walls", {"walls": [], "lights": []})
    write(stack, "POST", "/ambiance", {"ambiance": None})
    plain = timed_moves(stack)
    assert "vision" not in view(stack, "alice")  # carte sans murs : comme avant
    plain_cost = vision_cost(stack)
    state["perf"] = {"commande_s": [round(plain[0], 3), round(with_walls[0], 3)],
                     "ecrans_s": [round(plain[1], 3), round(with_walls[1], 3)],
                     "vision_ms": [round(plain_cost[0] * 1000, 1), round(walls_cost[0] * 1000, 1)],
                     "vision_min_ms": [round(plain_cost[1] * 1000, 1), round(walls_cost[1] * 1000, 1)]}
    print("\nrecette murs et vision : déplacement sur la carte de référence (sans murs, avec 500 murs et 30 lumières)",
          json.dumps(state["perf"]), "; navigateur", state.get("browser"), "; fuites", state.get("leaks"),
          "; crochetages", state.get("picks"), "; relecture", state.get("review"),
          "; imports", state.get("foundry_report", {}).get("ignored_total"), state.get("uvtt_report"))
    # CDC §7 : le recalcul de la vision coûte moins de 100 ms par déplacement. Les durées de bout en bout (commande,
    # écrans servis) sont notées : sur une pile chargée (NAS, CI), l'appel au hub et la charge les dominent.
    assert walls_cost[0] - plain_cost[0] < 0.1, state["perf"]
