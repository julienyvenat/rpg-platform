"""Recette de la hauteur et de l'altitude (CDC « Hauteur et altitude » v1.0, lot 4, §13 et §14 critères 1 à 3).

Une partie de « Le Phare des Brumes » au MJ humain, sur la vraie pile (support/stack.py) : l'hôte `admin` mène,
`alice` (magicienne humaine) et `dave` (guerrière naine) jouent. Quatre écrans écoutent la table : alice, dave, l'hôte
(vue MJ) et la vue télé. Les tests se suivent : chacun reprend l'état laissé par le précédent.

Les toits du Noroît (20 × 10 cases, une case = 1,5 m), dessinés dans le Studio du codex :

    x: 0      7  9 10        20
    y=0 +---------+P---------+      P : palissade de 1 m (y 0 à 5)
        |       TT|P  garde  |      M : mur de pierre de 6 m (y 5 à 10)
        |  alice TT|P         |     TT : toit de 3 m (zone d'altitude, cases 7-8 × 2-4)
        | caché   |M         |
        |   harpie|M sentinelle
    y=10+---------+M---------+

0. Sans zone d'altitude ni hauteur de mur, l'état n'a aucune altitude (fonctionnement identique à avant).
1. Studio (critère 3, HA-5, HA-7) : toit, palissade et mur de pierre ; la table copie la carte, un joueur n'en reçoit rien.
2. Archer sur le toit (HA-6, HA-12) : alice monte sur le toit par le moteur (escalade), prend son altitude, voit par-dessus
   la palissade le garde, jamais par-dessus le mur de pierre la sentinelle.
3. Créature volante (HA-1, HA-4, HA-9, HA-11) : le MJ fait voler la harpie à 9 m ; chacun lit sa pastille ; une sphère au
   sol ne la touche pas à 9 m, la touche à 3 m ; la règle d'alice jusqu'à elle compte la hauteur.
4. Chute (HA-10) : la harpie à terre en plein vol tombe ; dégâts, état à terre et dés viennent du moteur.
5. Ennemi non découvert (§7, §13) : son altitude ne quitte jamais le serveur (WebSocket et REST, joueurs et télé) ; la
   règle d'alice vers lui donne la distance d'une case vide.
6. Flèches d'un joueur (HA-3) : au-delà de ce que permettent les règles, refus ; sous le sol, refus.
"""
import json
import threading
import time
from uuid import uuid4

import pytest

from support.screen import Listener
from support.stack import Stack, missing_reason
from test_murs_vision import png
from test_phare_des_brumes import DATA, EDITION, SCENARIO, SLUG, UNIVERSE

W, H = 20, 10
MAP = "map/toits-du-noroit"
ROOF, PALISADE, STONE = 3, 1, 6  # mètres
# PNJ : identifiant, nom, bloc de stats du SRD, case, visibilité. La harpie vole (vitesse de vol, pas de vol stationnaire).
NPCS = {"garde": ("npc/garde-de-la-palissade", "Garde de la palissade", "monster/bandit", (13, 2), "public"),
        "sentinelle": ("npc/sentinelle-du-mur", "Sentinelle du mur", "monster/bandit", (13, 8), "public"),
        "harpie": ("npc/harpie-des-recifs", "Harpie des récifs", "monster/harpy", (4, 7), "public"),
        "cache": ("npc/guetteur-cache", "Guetteur caché", "monster/bandit", (2, 1), "gm")}
START = {"alice": (6, 3), "dave": (2, 8)}
SCREENS = ("alice", "dave", "admin", "tv")
PLAYERS = ("alice", "dave", "tv")  # écrans qui ne reçoivent que ce que voit le groupe
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("hauteur"), DATA["sounds"]).start()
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


def write(stack, method, path, body, user="admin", **kw):
    """Commande de table (hôte par défaut), à la version courante de l'état."""
    current = table(stack, "admin", "GET", "/state").json()["version"]
    return table(stack, user, method, path, json={"operation_id": str(uuid4()), "expected_version": current, **body}, **kw)


def token(name):
    """Identifiant `token/<uuid>` du pion d'un joueur (`alice`, `dave`) ou d'un PNJ (clé de NPCS)."""
    return state["tokens"][state["characters"][name] if name in state["characters"] else "codex:" + NPCS[name][0]]


def uuid_of(name):
    return token(name).split("/", 1)[1]


def view(stack, user):
    """État projeté pour cet écran : REST pour un joueur ou l'hôte ; pour la télé, le dernier état reçu sur son WebSocket
    (la vue télé n'a pas de lecture REST), une fois arrivé à la version courante."""
    if user != "tv":
        return table(stack, user, "GET", "/state").json()
    target, end = view(stack, "admin")["version"], time.monotonic() + 20
    while time.monotonic() < end:
        for _, event in reversed(state["screens"]["tv"].since(0, "state.snapshot", "state.updated")):
            payload = event.get("payload") or {}
            value = payload.get("state") if isinstance(payload.get("state"), dict) else payload
            if isinstance(value, dict) and "tokens" in value:
                if (payload.get("version") or value.get("version") or 0) >= target:
                    return value
                break
        time.sleep(0.1)
    pytest.fail(f"la télé n'a pas reçu l'état {target}")


def tokens_of(value):
    tokens = value.get("tokens") or []
    return {t["id"]: t for t in (tokens.values() if isinstance(tokens, dict) else tokens)}


def altitude(value, name):
    """Altitude du pion `name` dans cet état projeté ; None s'il n'y est pas, 0 au sol."""
    found = tokens_of(value).get(token(name))
    return None if found is None else found.get("altitude_m", 0)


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


def error_code(response):
    return (response.json().get("error") or {}).get("code")


def check_zone(stack, origin):
    """Sphère de 6 m (20 pieds) posée par le MJ, origine au sol : créatures touchées selon le moteur de règles."""
    result = table(stack, "admin", "POST", "/zones/check", json={"placement_id": str(uuid4()), "label": "Boule de feu",
        "template": {"shape": "sphere", "size_feet": 20, "origin": {"x": origin[0], "y": origin[1]}}, "lang": "fr"}).json()
    assert result["status"] == "checked", result
    return set(result["touched"])


def bricks(value):
    """Briques du moteur de règles (`{"brick": …}`) d'un document JSON, à toute profondeur."""
    if isinstance(value, dict):
        return ([value] if "brick" in value else []) + [b for item in value.values() for b in bricks(item)]
    if isinstance(value, list):
        return [b for item in value for b in bricks(item)]
    return []


def ruler(stack, user, start, end):
    return table(stack, user, "POST", "/measures", json={"measure_id": str(uuid4()), "lang": "fr", "points": [
        {"x": start[0], "y": start[1]}, {"x": end[0], "y": end[1]}]}).json()


# ---------------------------------------------------------------- 0. mise en place, carte à plat
def test_0_carte_sans_zone_d_altitude_rien_ne_change(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    for npc, name, monster, *_ in NPCS.values():
        codex(stack, "POST", "/entities", json={
            "universe_id": UNIVERSE, "id": npc, "type": "npc", "visibility": "gm", "name": {"fr": name, "en": None},
            "data": {"stat_block": {"base": {"ref": "rules:" + monster, "edition_id": EDITION}}}})
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": "human", "expected_players": 2,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr"}).json()
    state.update(session=lobby["session_id"].removeprefix("session/"), campaign=lobby["campaign_id"], characters={})
    stack.refresh_membership_tokens()
    for user, pregen in (("alice", "magicien-humain"), ("dave", "guerriere-naine")):
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        state["characters"][user] = hub(stack, user, "PUT", f"/api/v1/games/{state['session']}/seat",
                                        json={"pregen": pregen}).json()["character_ref"]
    hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/start")
    threading.Thread(target=present, args=(stack,), daemon=True).start()
    state["screens"] = {name: Listener(stack, name, state["session"]) for name in ("alice", "dave", "admin")} | {
        "tv": Listener(stack, "admin", state["session"], view="tv")}
    write(stack, "PATCH", "/map", {"map": {"width": W, "height": H}})
    for user, (x, y) in START.items():
        write(stack, "POST", "/tokens", {"source_ref": state["characters"][user], "name": {"fr": user}, "x": x, "y": y,
                                         "visibility": "public"})
    for npc, name, _, (x, y), visibility in NPCS.values():
        write(stack, "POST", "/tokens", {"source_ref": "codex:" + npc, "name": {"fr": name}, "x": x, "y": y,
                                         "visibility": visibility})
    state["tokens"] = {t["source_ref"]: t["id"] for t in tokens_of(view(stack, "admin")).values()}
    # Robustesse (§7) : sans zone d'altitude ni jeton en l'air, aucun état ne porte d'altitude.
    for user in SCREENS:
        assert "altitude_m" not in json.dumps(view(stack, user)), user


# ---------------------------------------------------------------- 1. le Studio (critère 3)
def test_1_toit_palissade_et_mur_dessines_dans_le_studio_puis_copies_par_la_table(stack):
    imported = codex(stack, "POST", "/maps/import", json={
        "id": MAP, "name": {"fr": "Les toits du Noroît"}, "visibility": "players", "image_base64": png(W * 10, H * 10)}).json()
    f = lambda x, y: [round(x / W, 6), round(y / H, 6)]  # noqa: E731 (cases → fractions de l'image)
    saved = codex(stack, "PUT", f"/maps/{MAP.split('/')[1]}/walls", json={
        "expected_revision": imported["revision"], "wall_height": 3,
        "walls": [{"id": "palissade", "kind": "wall", "c": f(10, 0) + f(10, 5), "height": PALISADE},
                  {"id": "mur-de-pierre", "kind": "wall", "c": f(10, 5) + f(10, 10), "height": STONE}],
        "elevation_zones": [{"id": "toit", "c": f(7, 2) + f(9, 2) + f(9, 5) + f(7, 5), "height": ROOF}]}).json()
    assert [z["height"] for z in saved["elevation_zones"]] == [ROOF], saved
    assert {w["id"]: w["height"] for w in saved["walls"]} == {"palissade": PALISADE, "mur-de-pierre": STONE}
    # Un joueur ne reçoit ni mur, ni zone d'altitude, ni hauteur (codex, docs/walls.md).
    seen = codex(stack, "GET", f"/maps/{MAP.split('/')[1]}", user="alice", params={"campaign_ref": state["campaign"]}).json()
    assert not {"walls", "elevation_zones", "wall_height"} & set(seen), sorted(seen)
    write(stack, "PUT", "/walls", {"source": "codex:" + MAP})
    write(stack, "POST", "/ambiance", {"ambiance": "day"})
    copied = table(stack, "admin", "GET", "/walls").json()
    assert {w.get("height") for w in copied["walls"]} == {PALISADE, STONE}, copied["walls"]
    assert [z["height"] for z in copied["elevation_zones"]] == [ROOF], copied
    for user in PLAYERS:
        text = json.dumps(view(stack, user))
        assert "elevation_zones" not in text and "toit" not in text, user


# ---------------------------------------------------------------- 2. l'archer sur le toit
def test_2_alice_monte_sur_le_toit_et_voit_par_dessus_la_palissade_pas_par_dessus_le_mur(stack):
    ground = view(stack, "alice")
    assert altitude(ground, "garde") is None and altitude(ground, "sentinelle") is None  # la palissade cache au sol
    mark = state["screens"]["alice"].mark()
    moved = write(stack, "POST", f"/tokens/{uuid_of('alice')}/move", {"x": 7, "y": 3}, user="alice")
    assert moved.status_code == 200, moved.text
    roof = view(stack, "alice")
    assert altitude(roof, "alice") == ROOF, tokens_of(roof).get(token("alice"))  # HA-6 : altitude du toit, prise seule
    assert altitude(roof, "garde") == 0, "alice ne voit pas le garde par-dessus la palissade de 1 m"
    assert altitude(roof, "sentinelle") is None, "alice voit la sentinelle par-dessus le mur de 6 m"
    assert altitude(view(stack, "tv"), "alice") == ROOF  # pastille et ombre sur la télé
    # La montée est passée par le moteur de règles (escalade) : la table la lui a demandée, rien n'est en dur.
    state["screens"]["alice"].wait(mark, "state.updated", where=lambda e: (
        tokens_of(e["payload"].get("state") or e["payload"]).get(token("alice"), {}).get("altitude_m") == ROOF))


# ---------------------------------------------------------------- 3. la créature volante
def test_3_la_harpie_vole_a_9_m_la_sphere_au_sol_ne_la_touche_pas_et_la_regle_compte_la_hauteur(stack):
    harpy = token("harpie")
    origin = NPCS["harpie"][3]
    assert harpy in check_zone(stack, origin) and token("dave") in check_zone(stack, origin)  # au sol : touchée
    response = table(stack, "admin", "PATCH", f"/tokens/{uuid_of('harpie')}", json={
        "operation_id": str(uuid4()), "expected_version": view(stack, "admin")["version"], "altitude_m": 9})
    assert response.status_code == 200, response.text
    for user in SCREENS:  # HA-1 : pastille « 9 m » pour qui la voit
        assert altitude(view(stack, user), "harpie") == 9, user
    touched = check_zone(stack, origin)
    assert harpy not in touched and token("dave") in touched, touched  # HA-9 : 6 cases au-dessus d'une sphère de 4
    write(stack, "PATCH", f"/tokens/{uuid_of('harpie')}", {"altitude_m": 3})
    assert harpy in check_zone(stack, origin)  # à 3 m, dans le rayon
    write(stack, "PATCH", f"/tokens/{uuid_of('harpie')}", {"altitude_m": 9})
    # HA-11 : la règle de dave, au sol à deux cases de la harpie, compte ses 9 m (6 cases) de hauteur.
    measure = ruler(stack, "dave", START["dave"], origin)
    assert measure.get("altitudes_m") == [0, 9], measure
    assert (measure["distance"]["cells"], measure["distance"]["meters"]) == (6, 9), measure["distance"]
    assert ruler(stack, "admin", START["dave"], (4, 6))["distance"]["cells"] == 2  # même écart, sans hauteur
    state["harpy_measure"] = measure["distance"]


# ---------------------------------------------------------------- 4. la chute
def test_4_la_harpie_a_terre_en_plein_vol_tombe_degats_du_moteur(stack):
    before = tokens_of(view(stack, "admin"))[token("harpie")]
    hp = (before.get("rules") or {}).get("hit_points") or {}
    rolls, answer = [], None
    for _ in range(4):
        answer = write(stack, "POST", "/resolve", {"lang": "fr", "dice": "manual", "rolls": rolls, "action": {
            "kind": "apply_condition", "target": token("harpie"), "condition": "condition/prone", "source": token("dave")}}).json()
        wanted = [r for r in answer.get("rolls") or [] if r["id"] not in {x["id"] for x in rolls}]
        if answer.get("outcome") != "roll_required" or not wanted:
            break
        rolls += [{"id": r["id"], "dice": [4] * int((r.get("dice") or {}).get("count") or 1)} for r in wanted]
    falls = answer.get("falls") or (answer.get("result") or {}).get("falls")
    assert falls, json.dumps(answer)[:800]
    after = tokens_of(view(stack, "admin"))[token("harpie")]
    assert not after.get("altitude_m"), after  # au sol
    left = (after.get("rules") or {}).get("hit_points") or {}
    start, new_hp = hp.get("current") or left.get("max"), left.get("current")  # avant tout dégât : PV pleins
    assert new_hp is not None and start is not None and new_hp < start, (hp, left)
    # Chute de 9 m (3d6, 1d6 par tranche de 3 m) : les briques du moteur (`outcome.fall`, puis les dégâts qui ont retiré
    # ces PV), notées aux événements de la table.
    events = table(stack, "admin", "GET", "/events", params={"after_seq": 0, "limit": 200}).json()["items"]
    found = bricks(events)
    fall = [b for b in found if b.get("brick") == "outcome.fall"]
    assert fall and fall[-1].get("fall_meters") == 9, fall
    damage = [b for b in found if b.get("brick") == "outcome.damage" and b.get("creature") == token("harpie")]
    assert damage and damage[-1].get("total") == start - new_hp, (damage, start, new_hp)
    state["fall"] = {"hp": [start, new_hp], "falls": falls}


# ---------------------------------------------------------------- 5. l'ennemi non découvert
def test_5_l_altitude_d_un_ennemi_non_decouvert_ne_quitte_jamais_le_serveur(stack):
    hidden = token("cache")
    write(stack, "PATCH", f"/tokens/{uuid_of('cache')}", {"altitude_m": 6})
    assert altitude(view(stack, "admin"), "cache") == 6
    # La règle d'alice vers sa case donne la distance d'une case vide ; celle du MJ, la vraie.
    mine, gm = ruler(stack, "alice", (7, 3), (2, 1)), ruler(stack, "admin", (7, 3), (2, 1))
    assert mine.get("altitudes_m") == [ROOF, 0] and gm.get("altitudes_m") == [ROOF, 6], (mine, gm)
    empty = ruler(stack, "alice", (7, 3), (2, 2))  # case vide voisine, à la même distance au sol
    assert mine["distance"] == empty["distance"], (mine["distance"], empty["distance"])
    time.sleep(1)
    for user in PLAYERS:
        received = [event for _, event in state["screens"][user].since(0)]
        rest = [view(stack, user)] + ([] if user == "tv" else [table(stack, user, "GET", "/events", params={
            "after_seq": 0, "limit": 200}).json()])  # la télé n'a que son WebSocket
        for label, value in (("WebSocket", received), ("REST", rest)):
            assert hidden not in json.dumps(value), (user, label)


# ---------------------------------------------------------------- 6. les flèches d'un joueur
def test_6_les_fleches_d_alice_restent_dans_les_regles(stack):
    up = write(stack, "POST", f"/tokens/{uuid_of('alice')}/move", {"x": 7, "y": 3, "altitude_m": 30}, user="alice",
               expect=None)
    assert up.status_code == 409 and error_code(up) == "altitude_out_of_reach", up.text  # elle ne vole pas
    down = write(stack, "POST", f"/tokens/{uuid_of('alice')}/move", {"x": 7, "y": 3, "altitude_m": -3}, user="alice",
                 expect=None)
    assert down.status_code == 422, down.text  # sous le sol : le MJ seul
    assert altitude(view(stack, "alice"), "alice") == ROOF
