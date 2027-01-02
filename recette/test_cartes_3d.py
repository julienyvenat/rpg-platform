"""Recette des décors et cartes de combat en 3D (CDC « Décors et cartes de combat en 3D » v1.0, lot 5, §13 et §14).

Sur la vraie pile (support/stack.py), une partie de « Le Phare des Brumes » au MJ humain : l'hôte `admin` est le créateur et le
MJ, `alice` et `dave` jouent. Trois écrans écoutent la table : alice, dave et la vue télé. Seuls le modèle (fournisseur factice)
et les octets des images et des voix (`fake-*` de rpg-media) sont factices. Les tests se suivent : chacun reprend l'état laissé
par le précédent.

Ce qui vient de Blender est réel : la crypte (`fixtures/carte3d-crypte.zip`, construite par `fixtures/carte3d_crypte.py`), la
vallée et la clairière (`fixtures/carte3d-vallee.zip`, `carte3d-clairiere.zip`) sortent du kit d'export de rpg-gm-agents lancé
sous Blender 5.3 (module bpy) ; l'IA du créateur est remplacée par ce script, qui pose les murs avec les noms du guide sans en
dessiner un. Le zip est envoyé par l'adresse d'envoi à usage unique, comme le ferait la passerelle.

Crypte de 14 × 10 cases (1 case = 5 ft) : entrée au sud, sarcophage (calque fermé / ouvert), piège et trésor du MJ, deux torches,
chambre cachée à l'est derrière une porte secrète rendue comme un mur.

1. 2D de secours (§14-4) : deux lieux de scènes à rencontre n'ont aucune carte ; la préparation leur écrit une carte 2D avant la
   scène. La créatrice de la chapelle n'a pas Blender : sa carte reste en 2D et se joue comme avant.
2. Crypte en 3D (§14-1) : l'IA du créateur envoie le paquet par l'adresse d'envoi, il remplace la carte de secours ; murs, porte
   secrète, lumières viennent de la scène, aucun contrôle en défaut.
3. Région et clairière (§14-2) : la clairière découpée dans la vallée est cohérente avec sa carte de région.
4. Partie à la table (§13) : l'ambiance suit l'horloge (jour, crépuscule, nuit), le MJ voit les calques réservés.
5. Porte secrète (§14-3) : aucun joueur, ni la télé, ne reçoit son calque avant la découverte ; la découverte le fait partir, la
   porte s'ouvre par un calque, sans nouvelle image complète.
6. Séance suivante (§13, DC-17) : une carte reçue en cours de partie n'arrive qu'à la séance suivante.
7. Contrôle des fuites (§14-3) : tout ce que les joueurs et la télé ont reçu (WebSocket, table, codex) ; la scène 3D, le rendu de
   contrôle et les calques du MJ ne sortent jamais.
"""
import io
import json
import os
import threading
import time
import zipfile
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import ROOT, Stack, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, SLUG, UNIVERSE

FIXTURES = Path(__file__).parent / "fixtures"
W, H = 14, 10
MAP = "map/crypte"
CHAPEL = "map/chapelle"
START = {"alice": (10, 4), "dave": (3, 7)}
HOUR = 3600
PASSWORD = "A-private-long-password"  # comptes de la pile (support/hub.py, qu'on n'importe pas : il lance le hub)
HIDDEN = ("scene.blend", "controle.png", "gm:piege", "gm:tresor", "gm.piege", "gm.tresor")  # jamais chez un joueur
# Image et calques de la carte dans la page de la table (shadow DOM de la carte) : ce que le joueur voit vraiment.
SCENE = """() => { const host = document.querySelector('rpg-battlemap'), root = host.shadowRoot, board = root.querySelector('.board');
  return {background: board.style.backgroundImage, attribute: host.hasAttribute('scene3d'),
          layers: [...root.querySelectorAll('.scene3d img')].map(i => ({element: i.dataset.element, src: i.dataset.src,
              shown: i.complete && i.naturalWidth > 0}))}; }"""
# Le tutoriel de trois cartes est « déjà vu » (clé `rpg-table.help:…` du navigateur).
HELP_SEEN = ("const kept = Storage.prototype.getItem; Storage.prototype.getItem = function (key) "
             "{ return String(key).startsWith('rpg-table.help:') ? '{\"tutorial\": true}' : kept.call(this, key); };")
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("cartes-3d"), DATA["sounds"]).start()
    try:
        yield value
    finally:
        state["stop"] = True
        if state.get("playwright"):
            state["browser"].close()
            state["playwright"].stop()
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


def mcp(stack, user, name, arguments):
    response = httpx.post(stack.urls["codex"] + "/mcp", timeout=60, trust_env=False, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}},
        headers={"Authorization": "Bearer " + stack.user_token(user, "codex"), "Accept": "application/json, text/event-stream"})
    assert response.status_code == 200, response.text
    body = response.json()
    return body.get("result") or body.get("error")


def write(stack, method, path, body, user="admin", **kw):
    """Commande de table (hôte par défaut), à la version courante de l'état."""
    current = table(stack, "admin", "GET", "/state").json()["version"]
    return table(stack, user, method, path, json={"operation_id": str(uuid4()), "expected_version": current, **body}, **kw)


def fixture(name):
    return (FIXTURES / name).read_bytes()


def repack(name, change):
    """Le même paquet dont `carte.json` est modifié (les empreintes des images restent justes)."""
    archive = zipfile.ZipFile(io.BytesIO(fixture(name)))
    files = {item: archive.read(item) for item in archive.namelist()}
    manifest = json.loads(files["carte.json"])
    change(manifest)
    files["carte.json"] = json.dumps(manifest).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
        for item, content in files.items():
            out.writestr(item, content)
    return buffer.getvalue()


def package(name):
    """Manifeste et fichiers d'un paquet de fixture."""
    archive = zipfile.ZipFile(io.BytesIO(fixture(name)))
    return json.loads(archive.read("carte.json")), {item: archive.read(item) for item in archive.namelist()}


def send_package(stack, data, **options):
    """Ce que fait la passerelle du créateur : une adresse d'envoi à usage unique (MCP), puis le zip brut à cette adresse,
    sans jeton, puis le résultat relu par MCP."""
    asked = mcp(stack, "admin", "request_map_3d_upload", {"universe_id": UNIVERSE, **({"options": options} if options else {})})
    assert not asked.get("isError"), asked
    upload = asked["structuredContent"]
    path = "/" + upload["upload_url"].split("/", 3)[3]  # l'origine publique n'est pas celle de la pile de recette
    sent = httpx.put(stack.urls["codex"] + path, content=data, timeout=120, trust_env=False,
                     headers={"Content-Type": "application/zip"})
    again = httpx.put(stack.urls["codex"] + path, content=data, timeout=30, trust_env=False,
                      headers={"Content-Type": "application/zip"})
    assert again.status_code == 404, "l'adresse d'envoi ne sert qu'une fois"
    read = mcp(stack, "admin", "get_map_3d_upload", {"universe_id": UNIVERSE, "upload_id": upload["upload_id"]})
    return sent, read["structuredContent"]


def controls(map_view):
    return [(item["code"], item["element"]) for item in map_view["scene3d"]["report"]["controls"]]


def view(stack, user):
    """État projeté pour cet écran : REST pour un joueur ou l'hôte ; pour la télé, le dernier état reçu sur son WebSocket."""
    if user != "tv":
        return table(stack, user, "GET", "/state").json()
    target, end = view(stack, "admin")["version"], time.monotonic() + 20
    while time.monotonic() < end:
        for _, event in reversed(state["screens"]["tv"].since(0, "state.snapshot", "state.updated")):
            payload = event.get("payload") or {}
            value = payload.get("state") if isinstance(payload.get("state"), dict) else payload
            if isinstance(value, dict) and "tokens" in value and (payload.get("version") or value.get("version") or 0) >= target:
                return value
        time.sleep(0.1)
    pytest.fail(f"la télé n'a pas reçu l'état {target}")


def scene(stack, user):
    return view(stack, user).get("scene3d")


def elements(stack, user):
    return {layer["element"]: layer for layer in (scene(stack, user) or {}).get("layers", [])}


def file_of(stack, user, kind, query):
    """Fichier de la scène 3D de la table, pour cet écran."""
    extra = "&view=tv" if user == "tv" else ""
    return table(stack, "admin" if user == "tv" else user, "GET", f"/scene3d/{kind}?{query}{extra}", expect=None)


def set_hour(stack, hour):
    """L'horloge de la partie ne fait qu'avancer : avance jusqu'à cette heure (0 à 23)."""
    now = view(stack, "admin")["clock"]["seconds"]
    write(stack, "POST", "/clock", {"seconds": (hour * HOUR - now) % (24 * HOUR)})
    assert view(stack, "admin")["clock"]["seconds"] % (24 * HOUR) == hour * HOUR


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


def map_tasks(stack, state_name):
    """Cibles des tâches « carte à construire » de l'univers dans cet état (DC-15)."""
    items = codex(stack, "GET", "/tasks", params={"kind": "map_3d"}).json()["items"]
    return [item["target_id"] for item in items if item["state"] == state_name]


def entity(kind, slug, name, data=None, **fields):
    return {"id": f"{kind}/{slug}", "universe_id": UNIVERSE, "type": kind, "name": {"fr": name, "en": None}, "data": data or {},
            **fields}


# ---------------------------------------------------------------- 1. la carte 2D de secours (critère 4)
def test_1_deux_scenes_sans_carte_recoivent_une_carte_2d_avant_la_scene(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for item in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **item}})
    bandits = [{"rules_ref": {"ref": "rules:monster/bandit", "edition_id": EDITION}, "count": 2}]
    for slug, name, position in (("crypte", "Crypte du phare", 2), ("chapelle", "Chapelle du quai", 3)):
        codex(stack, "POST", "/entities", json=entity("location", slug, name, visibility="gm"))
        codex(stack, "POST", "/entities", json=entity("scene", f"la-{slug}", name, {
            "act_id": "act/la-baie", "position": position, "location_id": f"location/{slug}", "npc_ids": []}, visibility="gm"))
        codex(stack, "POST", "/entities", json=entity("encounter", f"{slug}-gardee", "Gardes", {
            "scene_id": f"scene/la-{slug}", "position": 0, "creatures": bandits}, visibility="gm"))
    # Avant la préparation : aucun lieu n'est sur une carte, les deux cartes sont à faire (DC-15).
    assert [item for item in codex(stack, "GET", "/maps").json()["items"] if item["id"] in (MAP, CHAPEL)] == []
    assert {"location/crypte", "location/chapelle"} <= set(map_tasks(stack, "todo"))
    for _ in range(12):  # la préparation repasse jusqu'à ce que les images des rencontres soient rattachées
        stack.prepare()
        found = {item["id"]: item for item in codex(stack, "GET", "/maps").json()["items"]}
        if MAP in found and CHAPEL in found:
            break
        time.sleep(1)
    assert MAP in found and CHAPEL in found, sorted(found)
    for slug, map_id in (("crypte", MAP), ("chapelle", CHAPEL)):
        carte = codex(stack, "GET", "/maps/" + map_id.split("/")[1]).json()
        assert carte["way"] == "2d" and carte["origin"]["fallback"] is True and carte["source"] == "generated", carte
        assert codex(stack, "GET", f"/maps/{slug}/image").status_code == 200
    assert {MAP, CHAPEL} <= set(map_tasks(stack, "todo"))  # cartes 2D de secours : encore à construire en 3D
    assert "location/crypte" not in map_tasks(stack, "todo")
    state["fallback_revision"] = codex(stack, "GET", "/maps/crypte").json()["revision"]


# ---------------------------------------------------------------- 2. la crypte en 3D (critère 1)
def test_2_la_crypte_du_kit_remplace_la_carte_de_secours_sans_un_mur_dessine(stack):
    sent, read = send_package(stack, fixture("carte3d-crypte.zip"), expected_revision=state["fallback_revision"])
    assert sent.status_code == 200, sent.text  # carte présente (2D de secours) : remplacée
    assert read["state"] == "done", read
    carte = read["map"]
    assert carte["way"] == "3d" and carte["version"] == 2 and carte["id"] == MAP, carte
    assert carte["scene3d"]["rights"]["declared"] is True
    assert controls(carte) == [], controls(carte)  # échelle, murs fermés, portes alignées, calques : rien à signaler
    assert carte["scene3d"]["report"]["total"] == 0
    # Murs, portes, lumières viennent de la scène 3D : la 4e source de murs, sans détection ni dessin (DC-7).
    manifest, files = package("carte3d-crypte.zip")
    kinds = sorted(wall["kind"] for wall in carte["walls"])
    assert kinds.count("door") == 2 and kinds.count("wall") == len(manifest["walls"]) - 2, kinds
    secret = [wall for wall in carte["walls"] if wall.get("secret")]
    assert len(secret) == 1 and secret[0]["discovered"] is False and secret[0]["dc"] == 15, secret
    assert len(carte["lights"]) == 2
    assert sorted(layer["element"] for layer in manifest["layers"] if layer["visibility"] == "gm") == ["gm:piege", "gm:tresor"]
    assert {item["name"] for item in carte["scene3d"]["ambiances"]} == {"jour", "crepuscule", "nuit"}
    assert carte["scene3d"]["grid"]["cells"] == [W, H]
    state["secret_wall"] = secret[0]["id"]
    # La créatrice publie la crypte aux joueurs de la campagne : la carte de secours remplacée était réservée au MJ.
    published = codex(stack, "PATCH", "/maps/crypte", json={"expected_revision": carte["revision"], "visibility": "players"})
    assert published.json()["visibility"] == "players" and published.json()["way"] == "3d"
    state["manifest"] = manifest
    # La carte de la chapelle, créée sans Blender, reste en 2D : la 3D n'est pas obligatoire (DC-1).
    assert codex(stack, "GET", "/maps/chapelle").json()["way"] == "2d"
    assert MAP in map_tasks(stack, "ready") and CHAPEL in map_tasks(stack, "todo")  # la crypte est reçue, la chapelle reste à faire


# ---------------------------------------------------------------- 3. la région et la clairière (critère 2)
def test_3_la_clairiere_decoupee_dans_la_vallee_est_coherente_avec_la_carte_de_region(stack):
    sent, read = send_package(stack, fixture("carte3d-vallee.zip"), visibility="players")
    assert sent.status_code == 201 and read["state"] == "done", (sent.text, read)
    region = read["map"]
    assert region["level"] == "region" and region["way"] == "3d" and region["id"] == "map/vallee", region
    assert [item for item in controls(region) if item[0] in ("aucun_mur", "ambiance_manquante")] == []  # pas un combat
    sent, read = send_package(stack, fixture("carte3d-clairiere.zip"), visibility="players")
    assert sent.status_code == 201 and read["state"] == "done", (sent.text, read)
    glade = read["map"]
    assert glade["level"] == "place" and glade["scene3d"]["region"]["map_id"] == "map/vallee", glade["scene3d"].get("region")
    assert [item for item in controls(glade) if item[0].startswith(("region", "decoupe"))] == [], controls(glade)
    # Cohérence, recalculée ici sans le codex : l'emprise de la clairière sur la vallée, en mètres, est la taille de sa grille.
    valley, glade_manifest = package("carte3d-vallee.zip")[0], package("carte3d-clairiere.zip")[0]
    bbox = glade["scene3d"]["region"]["bbox"]
    assert bbox == glade_manifest["region"]["bbox"]
    extent = (valley["grid"]["cells"][0] * valley["grid"]["cell_m"], valley["grid"]["cells"][1] * valley["grid"]["cell_m"])
    cut = (glade_manifest["grid"]["cells"][0] * glade_manifest["grid"]["cell_m"],
           glade_manifest["grid"]["cells"][1] * glade_manifest["grid"]["cell_m"])
    cell = glade_manifest["grid"]["cell_m"]
    assert abs((bbox[2] - bbox[0]) * extent[0] - cut[0]) <= cell and abs((bbox[3] - bbox[1]) * extent[1] - cut[1]) <= cell, (
        bbox, extent, cut)
    assert 0 <= bbox[0] < bbox[2] <= 1 and 0 <= bbox[1] < bbox[3] <= 1
    # L'emprise deux fois trop large est signalée au bilan sans bloquer : la carte est reçue, le manque est écrit.
    wide = repack("carte3d-clairiere.zip", lambda d: d["region"].update(
        bbox=[bbox[0], bbox[1], bbox[0] + 2 * (bbox[2] - bbox[0]), bbox[1] + 2 * (bbox[3] - bbox[1])]))
    current = codex(stack, "GET", "/maps/clairiere").json()["revision"]
    sent, read = send_package(stack, wide, expected_revision=current)
    assert sent.status_code == 200 and read["state"] == "done", (sent.text, read)
    assert "decoupe_incoherente" in [code for code, _ in controls(read["map"])], controls(read["map"])
    gaps = [item["code"] for item in codex(stack, "GET", "/dashboard").json().get("gaps", [])]
    assert "map.decoupe_incoherente" in gaps, gaps
    # Le paquet corrigé remplace le défaut : le bilan n'a plus le manque.
    current = codex(stack, "GET", "/maps/clairiere").json()["revision"]
    sent, read = send_package(stack, fixture("carte3d-clairiere.zip"), expected_revision=current)
    assert sent.status_code == 200 and not [c for c in controls(read["map"]) if c[0] == "decoupe_incoherente"]


# ---------------------------------------------------------------- 4. la partie : ambiance et calques
def test_4_la_table_joue_la_crypte_l_ambiance_suit_l_horloge_et_le_mj_voit_les_calques_reserves(stack):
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
    state["screens"] = {name: Listener(stack, name, state["session"]) for name in ("alice", "dave")} | {
        "tv": Listener(stack, "admin", state["session"], view="tv")}
    write(stack, "PATCH", "/map", {"map": {"width": W, "height": H}})
    for user, (x, y) in START.items():
        write(stack, "POST", "/tokens", {"source_ref": state["characters"][user], "name": {"fr": user}, "x": x, "y": y,
                                         "visibility": "public"})
    assert scene(stack, "alice") is None  # carte sans scène 3D : rien, comme avant
    write(stack, "PUT", "/walls", {"source": "codex:" + MAP})
    state["start_mark"] = {name: screen.mark() for name, screen in state["screens"].items()}
    # L'ambiance de l'horloge (DC-4) : minuit, midi, dix-huit heures, pour chaque écran ; la télé suit la même horloge.
    for hour, name in ((0, "nuit"), (12, "jour"), (18, "crepuscule"), (23, "nuit")):
        set_hour(stack, hour)
        for user in ("alice", "dave", "tv", "admin"):
            assert scene(stack, user)["ambiance"] == name, (hour, user, scene(stack, user))
    # L'image de l'ambiance nuit : celle du paquet pour le MJ, une autre image que le jour (bascule, pas une teinte).
    night = file_of(stack, "admin", "base", "ambiance=nuit")
    day = file_of(stack, "admin", "base", "ambiance=jour")
    manifest, files = package("carte3d-crypte.zip")
    assert night.status_code == 200 and night.content == files["ambiances/nuit.webp"], night.status_code
    assert day.status_code == 200 and day.content == files["ambiances/jour.webp"] and day.content != night.content
    for user in ("alice", "dave", "tv"):
        shown = file_of(stack, user, "base", "ambiance=nuit")
        assert shown.status_code == 200 and shown.headers["content-type"].startswith("image/"), user
        assert shown.headers["cache-control"] == "no-store"
    # Le MJ reçoit tous les calques : porte secrète (version secrète), piège et trésor (éléments du MJ).
    gm = elements(stack, "admin")
    assert {"door:entree", "door:secrete", "prop:sarcophage", "gm:piege", "gm:tresor"} <= set(gm), sorted(gm)
    assert gm["door:secrete"]["secret"] is True and gm["gm:piege"]["visibility"] == "gm"
    assert file_of(stack, "admin", "layer", "ambiance=nuit&element=gm:piege").status_code == 200
    # Le sarcophage, élément mobile : un seul calque change d'état, jamais une image complète par combinaison (DC-5).
    assert gm["prop:sarcophage"]["state"] == "closed"
    mark = state["screens"]["alice"].mark()
    write(stack, "POST", "/scene3d/props", {"element": "prop:sarcophage", "state": "open"})
    assert elements(stack, "admin")["prop:sarcophage"]["state"] == "open"
    state["screens"]["alice"].wait(mark, "state.updated")
    for event in (event for _, event in state["screens"]["alice"].since(mark, "state.updated")):
        assert "base64" not in json.dumps(event) and len(json.dumps(event)) < 60_000, "un message ne porte jamais d'image"
    write(stack, "POST", "/scene3d/props", {"element": "prop:sarcophage", "state": "closed"})


# ---------------------------------------------------------------- 5. la porte secrète (critère 3)
def sign_in(stack, user, viewport, frames=None, **device):
    """Page de la table d'un compte, ouverte comme sur son écran : connexion au hub, puis la séance. Les messages WebSocket
    reçus par la page sont notés dans `frames`."""
    page = state["browser"].new_context(viewport=viewport, locale="fr-FR", **device).new_page()
    page.add_init_script(HELP_SEEN)
    if frames is not None:
        page.on("websocket", lambda ws: ws.on("framereceived", lambda payload: frames.append(str(payload))))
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
    return page


def board(page, timeout=30.0):
    """Carte 3D de la page, une fois son image et ses calques chargés."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        found = page.evaluate("() => !!document.querySelector('rpg-battlemap')") and page.evaluate(SCENE)
        if found and found["attribute"] and all(item["shown"] for item in found["layers"]):
            return found
        page.wait_for_timeout(200)
    pytest.fail("carte 3D absente de la page : " + page.inner_text("body")[:600])


def capture(page, name):
    """Capture gardée si RECETTE_CAPTURES nomme un dossier."""
    if os.environ.get("RECETTE_CAPTURES"):
        page.screenshot(path=os.path.join(os.environ["RECETTE_CAPTURES"], name + ".png"))


def secret_words(value):
    text = json.dumps(value)
    return [word for word in ("secrete", "door:secrete", "door.secrete") if word in text]


def test_5_la_porte_secrete_n_existe_pour_aucun_joueur_avant_sa_decouverte(stack):
    night = file_of(stack, "admin", "base", "ambiance=nuit").content
    before = {name: screen.mark() for name, screen in state["screens"].items()}
    state["before_discovery"] = before
    for user in ("alice", "dave", "tv"):
        assert "door:entree" in elements(stack, user), (user, "les calques visibles arrivent bien aux joueurs")
        assert "door:secrete" not in elements(stack, user), user
        assert [name for name in elements(stack, user) if name.startswith("gm:")] == [], user
        for suffix in ("&state=closed", "&state=open", ""):
            found = file_of(stack, user, "layer", "ambiance=nuit&element=door:secrete" + suffix)
            assert found.status_code == 404, (user, suffix, found.status_code)
        for element in ("gm:piege", "gm:tresor"):  # les éléments du MJ : un joueur et la télé n'en demandent aucun calque
            found = file_of(stack, user, "layer", "ambiance=nuit&element=" + element)
            assert found.status_code == 404, (user, element, found.status_code)
        assert secret_words(view(stack, user)) == [], user
    # Sur l'image de base, la porte secrète est un mur : le MJ et le joueur ont la même image de la même ambiance (DC-18).
    assert night == package("carte3d-crypte.zip")[1]["ambiances/nuit.webp"]
    # Le mur du codex, lu par un joueur, ne dit rien de la porte secrète (l'IA et la table la gardent).
    seen = codex(stack, "GET", "/maps/crypte", user="alice", params={"campaign_ref": state["campaign"]}).json()
    assert not {"walls", "lights", "elevation_zones"} & set(seen), sorted(seen)
    assert "layers" not in seen["scene3d"] and "door.secrete" not in json.dumps(seen["scene3d"]), seen["scene3d"]
    # Dans un vrai navigateur : le téléphone d'alice et le PC du MJ. La page du joueur montre l'image de la nuit et les calques
    # qu'il connaît, ni la porte secrète, ni le piège ou le trésor du MJ, ni dans ses messages WebSocket.
    sync_api = pytest.importorskip("playwright.sync_api")
    if not (ROOT / "rpg-hub" / "frontend" / "dist" / "index.html").exists():
        pytest.skip("pages du hub non construites (rpg-hub/frontend : npm run build)")
    write(stack, "POST", "/mode", {"mode": "exploration"})  # en narration, l'écran du joueur montre le récit, pas la carte
    state["playwright"] = sync_api.sync_playwright().start()
    state["browser"] = state["playwright"].chromium.launch(headless=True, chromium_sandbox=False)
    frames = []
    phone = sign_in(stack, "alice", {"width": 390, "height": 844}, frames, is_mobile=True, has_touch=True)
    phone.get_by_role("button", name="Menu", exact=True).click(timeout=30000)  # ☰ Carte : l'entrée de la carte au téléphone
    phone.get_by_role("dialog", name="Menu").get_by_role("button", name="Carte", exact=True).click()
    host = sign_in(stack, "admin", {"width": 1280, "height": 900})
    shown, gm = board(phone), board(host)
    assert "ambiance=nuit" in shown["background"] and "ambiance=nuit" in gm["background"], (shown, gm)
    assert {item["element"] for item in shown["layers"]} == {"door:entree", "prop:sarcophage"}, shown["layers"]
    assert {"door:secrete", "gm:piege", "gm:tresor"} <= {item["element"] for item in gm["layers"]}, gm["layers"]
    text = phone.content() + phone.evaluate("() => document.querySelector('rpg-battlemap').shadowRoot.innerHTML")
    assert secret_words(text) == [] and not [word for word in HIDDEN if word in text], "secret dans la page du joueur"
    capture(phone, "crypte-joueur-nuit")
    host.locator("rpg-battlemap").scroll_into_view_if_needed()
    capture(host, "crypte-mj-nuit")
    state["pages"] = {"phone": phone, "frames": frames}


def test_5_la_decouverte_envoie_le_calque_de_la_porte_et_l_ouverture_change_le_calque_seulement(stack):
    wall = state["secret_wall"]
    mark = state["screens"]["alice"].mark()
    base_before = file_of(stack, "alice", "base", "ambiance=nuit").content
    write(stack, "POST", "/doors", {"wall_id": wall, "discovered": True})
    found = elements(stack, "alice")
    assert found["door:secrete"]["state"] == "closed", sorted(found)  # le calque « découvert » part avec la découverte
    assert "secret" not in found["door:secrete"] and "visibility" not in found["door:secrete"]
    assert file_of(stack, "alice", "layer", "ambiance=nuit&element=door:secrete&state=closed").status_code == 200
    assert "door:secrete" in elements(stack, "dave")  # découverte pour le groupe : dave la voit aussi de sa vue
    # Le joueur ouvre la porte d'un clic : le calque passe à « ouverte », l'image de base ne bouge pas (DC-5).
    token = {t["source_ref"]: t["id"] for t in view(stack, "admin")["tokens"]}[state["characters"]["alice"]]
    write(stack, "POST", "/doors/use", {"wall_id": wall, "token_id": token}, user="alice")
    assert elements(stack, "alice")["door:secrete"]["state"] == "open"
    opened = file_of(stack, "alice", "layer", "ambiance=nuit&element=door:secrete&state=open")
    assert opened.status_code == 200 and opened.content[:4] == b"\x89PNG"
    assert file_of(stack, "alice", "base", "ambiance=nuit").content == base_before
    state["screens"]["alice"].wait(mark, "state.updated")
    # La page du joueur : le calque de la porte secrète arrive à la découverte, puis passe à « ouverte » sans recharger l'image.
    phone = state["pages"]["phone"]
    end = time.monotonic() + 20
    while "door:secrete" not in {item["element"] for item in phone.evaluate(SCENE)["layers"]} and time.monotonic() < end:
        phone.wait_for_timeout(200)
    found = board(phone)
    secret = [item for item in found["layers"] if item["element"] == "door:secrete"]
    assert len(secret) == 1 and "state=open" in secret[0]["src"] and "ambiance=nuit" in found["background"], found
    assert not [item for item in found["layers"] if item["element"].startswith("gm:")]
    received = "".join(state["pages"]["frames"])
    assert received and not [word for word in HIDDEN if word in received], "secret dans les messages de la page"
    capture(phone, "crypte-joueur-porte-secrete-ouverte")
    state["discovered_mark"] = {name: screen.mark() for name, screen in state["screens"].items()}


# ---------------------------------------------------------------- 6. la séance suivante (DC-17)
def test_6_une_carte_recue_en_cours_de_partie_n_arrive_qu_a_la_seance_suivante(stack):
    campaign = {"campaign_ref": state["campaign"]}
    # Le joueur lit la clairière épinglée au lancement de la partie : son lien avec la région reste au créateur et au MJ.
    glade = codex(stack, "GET", "/maps/clairiere", user="alice", params=campaign).json()
    assert "region" not in json.dumps(glade.get("scene3d")), glade["scene3d"].keys()
    assert codex(stack, "GET", "/maps/clairiere").json()["scene3d"]["region"]["map_id"] == "map/vallee"
    # Pendant la partie, le créateur envoie une carte neuve et une nouvelle version de la crypte.
    refuge = repack("carte3d-crypte.zip", lambda d: d["map"].update(id="map/refuge", name={"fr": "Refuge", "en": "Refuge"}))
    sent, read = send_package(stack, refuge, visibility="players")
    assert sent.status_code == 201 and read["state"] == "done", (sent.text, read)
    current = codex(stack, "GET", "/maps/crypte").json()
    remade = repack("carte3d-crypte.zip", lambda d: d["map"].update(name={"fr": "Crypte remaniée", "en": "Remade crypt"}))
    sent, read = send_package(stack, remade, expected_revision=current["revision"])
    assert sent.status_code == 200 and read["map"]["version"] == current["version"] + 1, (sent.text, read)
    assert codex(stack, "GET", "/maps/refuge").json()["way"] == "3d"  # le créateur et le MJ la voient tout de suite
    assert codex(stack, "GET", "/maps/refuge", user="alice", params=campaign, expect=None).status_code == 404
    seen = codex(stack, "GET", "/maps/crypte", user="alice", params=campaign).json()
    assert not {"Remade", "remaniée"} & set(json.dumps(seen).replace('"', " ").split()), seen["name"]  # la version de la séance
    assert "Crypt" in json.dumps(seen) and seen["scene3d"]["ambiances"], seen["name"]
    assert "refuge" not in json.dumps(codex(stack, "GET", "/maps", user="alice", params=campaign).json())
    assert elements(stack, "alice")["door:secrete"]["state"] == "open"  # la table ne change pas non plus


# ---------------------------------------------------------------- 7. contrôle des fuites (critère 3)
def test_7_aucune_scene_aucun_calque_du_mj_aucun_secret_n_a_quitte_le_serveur(stack):
    # Côté codex : un joueur ne lit ni la scène, ni le rendu de contrôle, ni un calque du MJ ou d'une porte secrète.
    for path in ("scene.blend", "controle.png", "calques/nuit/gm.piege.png", "calques/nuit/gm.tresor.png",
                 "calques/nuit/door.secrete.closed.png", "calques/nuit/door.secrete.open.png", "../scene.blend"):
        found = codex(stack, "GET", f"/maps/crypte/files/{path}", user="alice", params={"campaign_ref": state["campaign"]},
                      expect=None)
        assert found.status_code in (404, 422), (path, found.status_code)
    # L'image de base complète montre la chambre derrière le mur est et tout le non-exploré : un joueur ne la reçoit que de la
    # table, brouillard noirci (test 5), jamais brute du codex ni par la carte du monde de la table (YVE-563).
    for path in ("files/ambiances/nuit.webp", "files/ambiances/jour.webp", "files/calques/nuit/door.entree.closed.png", "image"):
        found = codex(stack, "GET", f"/maps/crypte/{path}", user="alice", params={"campaign_ref": state["campaign"]}, expect=None)
        assert found.status_code == 404, (path, found.status_code)
    for user, extra in (("alice", ""), ("admin", "?view=tv")):  # le joueur, et la télé (vue publique du MJ)
        found = table(stack, user, "GET", "/world-map/crypte/image" + extra, expect=None)
        assert found.status_code == 404, (user, found.status_code)
    assert codex(stack, "GET", "/maps/crypte/files/scene.blend").status_code == 200  # le créateur et le MJ la lisent
    tool = mcp(stack, "alice", "get_map", {"universe_id": UNIVERSE, "map_id": MAP, "campaign_ref": state["campaign"]})
    assert "scene.blend" not in json.dumps(tool) and "controle.png" not in json.dumps(tool) and "piege" not in json.dumps(tool), tool
    # Côté table : tout ce que chaque joueur et la télé ont reçu depuis la mise en place de la carte.
    time.sleep(1)
    sweeps = {"scene.blend": "la scène 3D", "controle.png": "le rendu de contrôle", "gm:piege": "le piège", "gm:tresor": "le trésor",
              "gm.piege": "le piège", "gm.tresor": "le trésor"}
    for user in ("alice", "dave", "tv"):
        received = [event for _, event in state["screens"][user].since(state["start_mark"][user])]
        rest = [view(stack, user)] + ([] if user == "tv" else [table(stack, user, "GET", "/events", params={
            "after_seq": 0, "limit": 200}).json()])
        text = json.dumps([received, rest])
        for word, what in sweeps.items():
            assert word not in text, f"{user} a reçu {what} ({word})"
        # Jusqu'à la découverte, rien de la porte secrète, ni dans les événements ni dans l'état.
        early = state["screens"][user].since(state["start_mark"][user])[:state["before_discovery"][user] - state["start_mark"][user]]
        assert secret_words([event for _, event in early]) == [], user
    # Le MJ, lui, les a reçus : le balayage ne passe pas à côté de ce qu'il cherche.
    assert "gm:piege" in json.dumps(view(stack, "admin"))
