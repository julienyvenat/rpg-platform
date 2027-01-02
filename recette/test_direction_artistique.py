"""Recette « Direction artistique par univers » (CDC v1.1, lot 7, §13 et §14 ; YVE-257) : deux univers de styles opposés,
les mêmes types de PNJ, des rendus et des interfaces distincts.

Tous les services sont réels (support/stack.py : hub, rules, characters, codex, media, table, gm-agents, chacun dans son
processus) ; seuls le modèle de langue (fournisseur factice) et les octets des images (fichiers `fake-image` de rpg-media,
couleur tirée de la consigne finale : une autre fiche donne une autre image) sont factices. Le PC de calcul est simulé :
les jobs d'images partent vers le fournisseur factice de rpg-media, jamais vers un vrai GPU (le jugement visuel sur le
vrai GPU est hors du lot). L'architecte `rpg-gm-agents identities` et la préparation sont ceux de production, lancés
une fois par passage.

Les tests se suivent : chacun reprend l'état laissé par le précédent.

1. Deux fiches opposées, les mêmes PNJ (critère 1) : la partie « images » de chaque fiche arrive dans les consignes du
   modèle d'image ; deux PNJ d'un même univers reçoivent la même, les deux univers des différentes.
2. Un nouvel univers (critère 2) : sans fiche de sa créatrice, l'architecte la propose et fait sa planche de référence.
3. Précision de style d'un PNJ (critère 3) : elle ne change que la consigne de ce PNJ, et ne lance rien d'elle-même.
4. Changement de fiche (critère 4) : seules les images choisies repartent ; une image corrigée à la main aussi, mais
   seulement cochée, jamais par « Tout regénérer ».
5. Portraits des joueurs (critère 5) : la MJ propose le portrait au nouveau style ; qui refuse garde le sien, qui
   accepte reçoit le nouveau.
6. Interfaces (critère 6, navigateur) : chaque partie affiche l'accent et la police de titres de son univers, les
   couleurs de sens sont celles de la charte. Captures dans `RECETTE_CAPTURES` (dossier temporaire sinon).
7. Fuites (critère 7, jdr-revue-fuites) : un joueur ne reçoit rien de ce que la fiche réserve au MJ.
"""
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

import pytest

from support.stack import Stack, missing_reason

HERE = Path(__file__).parent
SOUNDS = json.loads((HERE / "phare-des-brumes.json").read_text(encoding="utf-8"))["sounds"]
EDITION = "dnd5e-srd-5.2.1"
PASSWORD = "A-private-long-password"


def text(fr, en=None):
    return {"fr": fr, "en": en or fr}


# Deux univers aux fiches opposées. Les notes du MJ portent un repère qu'aucun joueur ne doit jamais lire.
GOTHIQUE = {
    "slug": "sombrelande", "name": "Sombrelande", "repere": "CRYPTE-SOUS-L-AUTEL-7421",
    "sheet": {"images": {"style": text("Gravure gothique sombre, vitraux, brume et pierre noire", "Dark gothic engraving, stained glass, mist"),
                         "palette": ["#2a1a2e", "#7b5ea7"], "avoid": text("Néons et couleurs vives", "Neon and bright colours")},
              "interface": {"accent": "#d6a8ff", "title_font": "Grenze Gotisch"},
              "gm_notes": text("CRYPTE-SOUS-L-AUTEL-7421 : le vrai visage du baron")}}
SCIFI = {
    "slug": "cyanide", "name": "Cyanide Station", "repere": "SOUTE-DU-RESEAU-5530",
    "sheet": {"images": {"style": text("Science-fiction cyan, chrome poli, hologrammes et néons froids", "Cyan science fiction, polished chrome, holograms"),
                         "palette": ["#0e7490", "#67e8f9"], "avoid": text("Pierre, vitraux et gothique", "Stone and gothic")},
              "interface": {"accent": "#22d3ee", "title_font": "Tektur"},
              "gm_notes": text("SOUTE-DU-RESEAU-5530 : l'IA de la station ment")}}
UNIVERSES = (GOTHIQUE, SCIFI)
# Les mêmes types de PNJ et de lieu dans chaque univers : seules la fiche et la description changent.
CAST = (("npc", "gardien", "Gardien", "Un gardien méfiant, au regard dur."), ("npc", "marchand", "Marchand", "Un marchand bavard aux doigts agiles."),
        ("location", "porte", "La porte", "Une porte ancienne, surveillée."))
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("direction-artistique"), SOUNDS).start()
    state["tmp"] = value.tmp
    try:
        yield value
    finally:
        value.stop()


# ---------------------------------------------------------------- appels
def codex(stack, method, path, universe, user="admin", **kw):
    return stack.api("codex", method, f"/api/v1/universes/{universe['slug']}{path}", stack.user_token(user, "codex"), **kw)


def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def media_jobs(stack):
    """Les jobs d'images de rpg-media, lus dans sa base : {id: demande, actifs, priorité}."""
    with sqlite3.connect(stack.tmp / "media.sqlite") as db:
        return {ident: {"request": json.loads(request), "assets": json.loads(assets or "[]"), "priority": priority, "status": status}
                for ident, request, assets, priority, status in db.execute("select id, request, asset_ids, priority, status from job")
                if json.loads(request).get("kind") == "image"}


def settled(stack, seconds=90):
    """Attend que rpg-media ait fini tous les jobs d'images (assets rangés) : le PC simulé répond tout de suite."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if all(job["status"] in ("done", "failed") for job in media_jobs(stack).values()):
            return
        time.sleep(0.5)
    pytest.fail("jobs d'images inachevés : " + json.dumps({k: v["status"] for k, v in media_jobs(stack).items()}))


def holders(stack, universe):
    """Élément de l'univers qui tient chaque asset d'image (portrait de PNJ, image de lieu), lu par la créatrice."""
    held = {}
    for _, slug, *_ in (c for c in CAST if c[0] == "npc"):
        portrait = codex(stack, "GET", f"/identities/npc/{slug}", universe).json()["portrait"]
        for value in [*(portrait.get("candidates") or []), *([portrait["confirmed"]] if portrait.get("confirmed") else [])]:
            held[value["asset_ref"].removeprefix("media:")] = f"npc_portrait:npc/{slug}"
    for task in codex(stack, "GET", "/tasks", universe, params={"kind": "location_image"}).json()["items"]:
        for ref in (task.get("result") or {}).get("assets") or []:
            held[ref.removeprefix("media:")] = "location_image:" + task["target_id"]
    return held


def image_jobs(stack, universe, before=()):
    """Jobs d'images créés depuis `before` pour cet univers : {élément: [job]}."""
    held, found = holders(stack, universe), {}
    for ident, job in media_jobs(stack).items():
        request = job["request"]
        if ident in before or request.get("universe_ref") != "codex:universe/" + universe["slug"]:
            continue
        element = next((held[a] for a in job["assets"] if a in held), None)
        found.setdefault(element, []).append({"id": ident, "prompt": request["image"]["prompt"], "priority": job["priority"],
                                              "revision": (request.get("art_direction") or {}).get("revision")})
    return found


def art_parts(universe, extra=""):
    """Partie « images » de la fiche telle que rpg-media la compose en tête de chaque consigne, dans chaque langue."""
    images = universe["sheet"]["images"]
    return [f"Art direction: {images['style'][lang].rstrip('.')}. Color palette: {', '.join(images['palette'])}. "
            f"Avoid: {images['avoid'][lang].rstrip('.')}." + extra for lang in ("fr", "en")]


def art_of(universe, prompt):
    """La partie « images » au début de la consigne (fr ou en), ou None."""
    return next((part for part in art_parts(universe) if prompt.startswith(part)), None)


# ---------------------------------------------------------------- mise en place, critère 1
def test_1_deux_univers_aux_fiches_opposees_les_memes_pnj_des_consignes_distinctes(stack):
    for universe in UNIVERSES:
        stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
            "id": "universe/" + universe["slug"], "owner_sub": stack.hub["admin"], "edition_id": EDITION,
            "name": text(universe["name"]), "description": text("Un univers de la recette de direction artistique.")})
        for kind, slug, name, body in CAST:
            codex(stack, "POST", "/entities", universe, json={
                "id": f"{kind}/{slug}", "universe_id": "universe/" + universe["slug"], "type": kind, "name": text(name),
                "body": text(body), "data": {}})
        written = codex(stack, "PUT", "/art-direction", universe, json=universe["sheet"]).json()
        assert written["revision"] == 1 and written["status"] == "modified", written
        state[universe["slug"]] = {"theme": written.get("theme"), "adjusted": written.get("adjusted")}
        stack.identities("universe/" + universe["slug"], until_done=True)
    settled(stack)
    for universe in UNIVERSES:
        stack.identities("universe/" + universe["slug"], until_done=True)  # rattache les images finies à leurs tâches
    prompts = {}
    for universe in UNIVERSES:
        jobs = image_jobs(stack, universe)
        portraits = {element: items for element, items in jobs.items() if element and element.startswith("npc_portrait:")}
        assert set(portraits) == {"npc_portrait:npc/gardien", "npc_portrait:npc/marchand"}, jobs
        prompts[universe["slug"]] = {e.split("/")[1]: [j["prompt"] for j in items] for e, items in portraits.items()}
        for items in portraits.values():
            assert all(job["revision"] == 1 for job in items), items
        gardien, marchand = prompts[universe["slug"]]["gardien"][0], prompts[universe["slug"]]["marchand"][0]
        # La même partie « images » pour deux PNJ du même univers : la fiche, en tête, avant le sujet de chacun.
        assert art_of(universe, gardien) and art_of(universe, gardien) == art_of(universe, marchand), (gardien, marchand)
        assert gardien != marchand  # le sujet, lui, reste celui de chaque PNJ
    other = {GOTHIQUE["slug"]: SCIFI, SCIFI["slug"]: GOTHIQUE}
    for universe in UNIVERSES:  # les deux univers ne partagent rien : chaque consigne porte sa fiche, jamais l'autre
        for prompt in (p for v in prompts[universe["slug"]].values() for p in v):
            assert art_of(universe, prompt) and not art_of(other[universe["slug"]], prompt), prompt
    state["prompts"] = prompts


def redo(stack, universe, **body):
    """Le créateur regénère des images au Studio (`POST …/art-direction/regenerate`), puis l'architecte les refait ; rend
    la réponse et les jobs d'images créés depuis, par élément."""
    before = set(media_jobs(stack))
    answer = codex(stack, "POST", "/art-direction/regenerate", universe, json=body).json()
    stack.identities("universe/" + universe["slug"], until_done=True)
    stack.prepare()
    settled(stack)
    stack.identities("universe/" + universe["slug"], until_done=True)
    return answer, image_jobs(stack, universe, before)


# ---------------------------------------------------------------- critère 2
def test_2_un_nouvel_univers_recoit_sa_fiche_et_sa_planche_de_reference(stack):
    aurore = {"slug": "aurore", "name": "Aurore"}
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": "universe/aurore", "owner_sub": stack.hub["admin"], "edition_id": EDITION, "name": text("Aurore"),
        "description": text("Une cité flottante de verre et de vent.")})
    codex(stack, "POST", "/entities", aurore, json={"id": "npc/guetteuse", "universe_id": "universe/aurore", "type": "npc",
                                                    "name": text("Guetteuse"), "body": text("Une guetteuse des nuages."), "data": {}})
    assert codex(stack, "GET", "/art-direction", aurore).json()["status"] == "none"  # aucune fiche au départ
    stack.identities("universe/aurore", until_done=True)
    settled(stack)
    stack.identities("universe/aurore", until_done=True)
    sheet = codex(stack, "GET", "/art-direction", aurore).json()
    assert sheet["status"] == "proposed" and sheet["revision"] >= 1, sheet  # la fiche vient de l'architecte (IA)
    assert sheet["images"]["style"]["fr"] or sheet["images"]["style"]["en"], sheet
    board = sheet["board"]
    assert board["state"] == "ready", board
    result = board["result"]
    assert {"npc", "place", "item"} <= set(result) and result["applied_revision"] == sheet["revision"], result  # planche faite avec la fiche
    for kind in ("npc", "place", "item"):
        image = codex(stack, "GET", f"/art-direction/board/{kind}", aurore)
        assert image.status_code == 200 and image.headers["content-type"].startswith("image/") and image.content, kind
    state["aurore"] = {"revision": sheet["revision"], "board": sorted(result)}


# ---------------------------------------------------------------- critère 3
def test_3_une_precision_de_style_sur_un_pnj_ne_change_que_sa_consigne(stack):
    universe = SCIFI
    before = set(media_jobs(stack))
    precision = "Armure rouillée, visage couvert de cendres"
    written = codex(stack, "PUT", "/style-precisions/npc/gardien", universe,
                    json={"mode": "complete", "text": text(precision)}).json()
    assert written["mode"] == "complete"
    assert set(media_jobs(stack)) == before  # écrire une précision ne lance rien d'elle-même
    answer, jobs = redo(stack, universe, ids=["npc_portrait:npc/gardien", "npc_portrait:npc/marchand"])
    assert {item if isinstance(item, str) else item["id"] for item in answer["launched"]} == {
        "npc_portrait:npc/gardien", "npc_portrait:npc/marchand"} and not answer["skipped"], answer
    old = state["prompts"][universe["slug"]]
    new = {element.split("/")[1]: [job["prompt"] for job in items] for element, items in jobs.items()
           if element and element.startswith("npc_portrait:")}
    assert set(new) == {"gardien", "marchand"}, jobs
    assert all(job["revision"] == 1 for items in jobs.values() for job in items)  # même fiche : seule la précision change
    # Le PNJ sans précision garde la seule fiche ; l'autre reçoit sa précision juste après, rien d'autre ne change en tête.
    assert all(art_of(universe, prompt) and "Subject style" not in prompt for prompt in new["marchand"]), new["marchand"]
    head = art_parts(universe, f" Subject style: {precision}.")
    assert all(any(prompt.startswith(h) for h in head) for prompt in new["gardien"]), new["gardien"]
    assert all(art_of(universe, prompt) for prompt in old["gardien"] + old["marchand"]) and not any(
        "Subject style" in prompt for prompt in old["gardien"] + old["marchand"])  # avant : la fiche seule, pour les deux
    state["precision"] = precision


# ---------------------------------------------------------------- critère 4
def png():
    import io

    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (64, 64), (200, 30, 30)).save(out, format="PNG")
    return out.getvalue()


def launched_ids(answer):
    return {item if isinstance(item, str) else item["id"] for item in answer["launched"]}


def test_4_apres_un_changement_de_fiche_seules_les_images_choisies_repartent(stack):
    universe = GOTHIQUE
    # Le marchand a un portrait importé par la créatrice (corrigé à la main) ; le gardien, un portrait confirmé.
    gardien = codex(stack, "GET", "/identities/npc/gardien", universe).json()
    codex(stack, "POST", "/identities/npc/gardien/confirm", universe, json={
        "facet": "portrait", "candidate_id": gardien["portrait"]["candidates"][0]["id"], "expected_revision": gardien["revision"]})
    uploaded = codex(stack, "POST", "/identities/npc/marchand/upload", universe, params={"facet": "portrait"}, content=png(),
                     headers={"Content-Type": "image/png"}).json()
    imported = [c for c in uploaded["portrait"]["candidates"] if not c.get("prompt")][0]
    codex(stack, "POST", "/identities/npc/marchand/confirm", universe, json={
        "facet": "portrait", "candidate_id": imported["id"], "expected_revision": uploaded["revision"]})
    # La créatrice change la fiche : révision 2, un autre style.
    current = codex(stack, "GET", "/art-direction", universe).json()
    renewed = json.loads(json.dumps(universe["sheet"]))
    renewed["images"]["style"] = text("Aquarelle pâle, lavis et lumière d'aube", "Pale watercolour, washes and dawn light")
    renewed["expected_revision"] = current["revision"]
    assert codex(stack, "PUT", "/art-direction", universe, json=renewed).json()["revision"] == 2
    stack.identities("universe/" + universe["slug"], until_done=True)  # la planche se refait d'elle-même : aucun job de la liste
    state["gothique2"] = {**universe, "sheet": {**universe["sheet"], "images": renewed["images"]}}
    listing = codex(stack, "GET", "/art-direction/images", universe).json()
    items = {item["id"]: item for item in listing["items"]}
    assert listing["revision"] == 2 and listing["revisions_known"], listing
    assert set(items) == {"npc_portrait:npc/gardien", "npc_portrait:npc/marchand", "location_image:location/porte"}, set(items)
    assert items["npc_portrait:npc/gardien"]["previous_style"] and items["location_image:location/porte"]["previous_style"]
    assert items["npc_portrait:npc/marchand"]["corrected"] and not items["npc_portrait:npc/gardien"]["corrected"]
    assert listing["all_previous"]["count"] == 2, listing["all_previous"]  # tout sauf l'image corrigée à la main
    # Seule l'image cochée repart : le gardien, en priorité « background », avec la révision 2 ; ni le lieu ni le marchand.
    scifi_before = {ident for ident, job in media_jobs(stack).items() if job["request"].get("universe_ref") == "codex:universe/cyanide"}
    answer, jobs = redo(stack, universe, ids=["npc_portrait:npc/gardien"])
    assert launched_ids(answer) == {"npc_portrait:npc/gardien"}, answer
    assert set(jobs) == {"npc_portrait:npc/gardien"}, jobs
    assert all(job["priority"] == -1 and job["revision"] == 2 and art_of(state["gothique2"], job["prompt"]) for job in jobs["npc_portrait:npc/gardien"])
    # « Tout regénérer » : le lieu repart ; ni le portrait importé (corrigé à la main) ni le gardien (nouveaux candidats à confirmer).
    answer, jobs = redo(stack, universe, all_previous=True)
    assert launched_ids(answer) == {"location_image:location/porte"}, answer
    assert set(jobs) == {"location_image:location/porte"}, jobs
    assert all(job["revision"] == 2 and job["priority"] == -1 for job in jobs["location_image:location/porte"])
    # Cochée, l'image corrigée à la main repart, elle seule.
    answer, jobs = redo(stack, universe, ids=["npc_portrait:npc/marchand"])
    assert launched_ids(answer) == {"npc_portrait:npc/marchand"} and set(jobs) == {"npc_portrait:npc/marchand"}, (answer, jobs)
    # Le changement de fiche d'un univers ne touche pas l'autre : aucun job de l'univers science-fiction depuis.
    assert {ident for ident, job in media_jobs(stack).items()
            if job["request"].get("universe_ref") == "codex:universe/cyanide"} == scifi_before
    listing = codex(stack, "GET", "/art-direction/images", universe).json()
    assert {i["id"]: i["previous_style"] for i in listing["items"]}["location_image:location/porte"] is False


# ---------------------------------------------------------------- critère 5
PROMPT = "Gardienne de phare <b>\"l'œil gris\"</b>, manteau ciré"


def characters(stack, user, method, path, **kw):
    return stack.api("characters", method, "/api/v1" + path, stack.user_token(user, "characters"), **kw)


def open_game(stack, universe, players, gm_type="human"):
    """Une partie dans l'univers : l'hôte la crée, chaque joueur la rejoint et prend un personnage prêt-à-jouer."""
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:universe/" + universe["slug"], "edition_id": EDITION, "gm_type": gm_type,
        "expected_players": len(players), "lang": "fr"}).json()
    session = lobby["session_id"].removeprefix("session/")
    stack.refresh_membership_tokens()
    heroes = {}
    for user, pregen in players.items():
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        heroes[user] = hub(stack, user, "PUT", f"/api/v1/games/{session}/seat", json={"pregen": pregen}).json()["character_ref"]
    stack.refresh_membership_tokens()
    return {"session": session, "campaign": lobby["campaign_id"], "heroes": heroes,
            "ids": {user: ref.split("character/")[1] for user, ref in heroes.items()}}


def portrait_of(stack, user, game):
    return characters(stack, user, "GET", "/characters/" + game["ids"][user]).json()


def test_5_le_joueur_qui_refuse_garde_son_portrait_celui_qui_accepte_recoit_le_nouveau(stack):
    universe = state["gothique2"]
    game = open_game(stack, universe, {"alice": "magicien-humain", "bob": "guerriere-naine"})
    state["gothique_game"] = game
    old = {}
    for user in ("alice", "bob"):  # chacun fait son portrait, au style de l'univers, et le garde sur sa fiche
        ident = game["ids"][user]
        job = characters(stack, user, "POST", f"/characters/{ident}/portrait-jobs", params={"lang": "fr"}, expect=(202,),
                         json={"prompt": PROMPT}).json()
        end = time.monotonic() + 90
        while time.monotonic() < end:
            done = characters(stack, user, "GET", f"/characters/{ident}/portrait-jobs/{job['id'].removeprefix('job/')}").json()
            if done["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert done["status"] == "done", done
        asset = "media:" + done["asset_ids"][0]
        characters(stack, user, "PATCH", f"/characters/{ident}/portrait", json={
            "asset_ref": asset, "expected_version": portrait_of(stack, user, game)["version"], "operation_id": str(uuid4())})
        old[user] = {"asset": asset, "bytes": characters(stack, user, "GET", f"/characters/{ident}/portrait-image").content}
        first = media_jobs(stack)[job["id"]]
        assert first["request"]["image"]["prompt"].startswith("Art direction: "), first  # au style de la fiche de la partie
    assert old["alice"]["bytes"] != b"" and portrait_of(stack, "alice", game)["portrait_asset"] == old["alice"]["asset"]
    # La MJ change la fiche de sa campagne (copie indépendante de l'univers, DAU-4), puis propose à tous les joueurs.
    current = codex(stack, "GET", "/art-direction", universe, params={"campaign_ref": game["campaign"]}).json()
    restyled = {key: current[key] for key in ("images", "sound", "voice", "interface", "gm_notes")} | {
        "expected_revision": current["revision"]}
    restyled["images"] = restyled["images"] | {"style": text("Néon froid et chrome", "Cold neon and chrome")}
    codex(stack, "PUT", "/art-direction", universe, params={"campaign_ref": game["campaign"]}, json=restyled)
    before = set(media_jobs(stack))
    everyone = characters(stack, "admin", "POST", "/campaigns/" + game["campaign"].removeprefix("campaign/") + "/portrait-proposals",
                          json={"operation_id": str(uuid4())}).json()
    assert len(everyone["proposed"]) == 2 and everyone["skipped"] == [], everyone
    settled(stack)
    fresh = {ident: job for ident, job in media_jobs(stack).items() if ident not in before}
    assert len(fresh) == 2 and all(job["priority"] == -1 and job["request"]["art_direction"]["revision"] == current["revision"] + 1
                                   and "Cold neon" in job["request"]["image"]["prompt"] for job in fresh.values()), fresh
    # Alice prend le nouveau portrait, Bob garde l'ancien.
    for user, decision in (("alice", "accept"), ("bob", "reject")):
        ident = game["ids"][user]
        proposals = characters(stack, user, "GET", f"/characters/{ident}/proposals", params={"status": "pending"}).json()["items"]
        assert len(proposals) == 1 and proposals[0]["change"]["kind"] == "portrait", proposals
        # Le joueur ouvre sa fiche : la carte « ancien / nouveau » se complète du portrait que media vient de finir.
        card = characters(stack, user, "GET", f"/characters/{ident}/portrait-proposal").json()["proposal"]
        assert card and card["change"]["asset"] and card["change"]["previous_asset"] == old[user]["asset"], card
        assert characters(stack, user, "GET", f"/characters/{ident}/portrait-proposal/image").content != old[user]["bytes"]
        body = {"operation_id": str(uuid4()), "decision": decision}
        if decision == "accept":
            body["expected_version"] = portrait_of(stack, user, game)["version"]
        characters(stack, user, "POST", f"/characters/{ident}/proposals/{proposals[0]['id'].split('/')[-1]}/decision", json=body)
    alice, bob = (portrait_of(stack, user, game) for user in ("alice", "bob"))
    assert alice["portrait_asset"] != old["alice"]["asset"], alice  # elle a accepté : le nouveau portrait
    assert characters(stack, "alice", "GET", f"/characters/{game['ids']['alice']}/portrait-image").content != old["alice"]["bytes"]
    assert bob["portrait_asset"] == old["bob"]["asset"], bob  # il a refusé : son portrait n'a pas bougé
    assert characters(stack, "bob", "GET", f"/characters/{game['ids']['bob']}/portrait-image").content == old["bob"]["bytes"]
    assert not characters(stack, "bob", "GET", f"/characters/{game['ids']['bob']}/proposals", params={"status": "pending"}).json()["items"]


# ---------------------------------------------------------------- critère 6 : interfaces de deux parties
# Couleurs de sens, polices et mesures de la charte : communes à tous les univers (DAU-18).
KEPT = ("--da-bg", "--da-surface", "--da-text", "--da-muted", "--da-danger", "--da-move", "--da-bonus", "--da-reaction",
        "--da-private", "--da-font-story", "--da-font-ui", "--da-touch")
READ = """names => { const root = getComputedStyle(document.documentElement);
  return Object.fromEntries(names.map(name => [name, root.getPropertyValue(name).trim()])); }"""
PROBE = """() => { const h = document.createElement('h2'); h.className = 'da-title'; h.textContent = 'Éclat'; const b = document.createElement('button');
  b.className = 'da-button da-primary'; b.textContent = 'Agir'; document.body.append(h, b);
  const out = {title: getComputedStyle(h).fontFamily, fill: getComputedStyle(b).backgroundColor}; h.remove(); b.remove(); return out; }"""


def rgb(hex_color):
    return "rgb(" + ", ".join(str(int(hex_color[i:i + 2], 16)) for i in (1, 3, 5)) + ")"


def theme_of(stack, universe, campaign, user="alice"):
    return codex(stack, "GET", "/art-direction/theme", universe, user=user, params={"campaign_ref": campaign}).json()["theme"]


def captures(stack):
    folder = Path(os.environ.get("RECETTE_CAPTURES") or stack.tmp / "captures")
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def test_6_les_deux_parties_affichent_l_accent_et_la_police_de_leur_univers(stack):
    sync_api = pytest.importorskip("playwright.sync_api")
    gothique = state["gothique_game"]
    scifi = open_game(stack, SCIFI, {"alice": "magicien-humain"})
    state["scifi_game"] = scifi
    expected = {"gothique": (gothique, theme_of(stack, state["gothique2"], gothique["campaign"])),
                "scifi": (scifi, theme_of(stack, SCIFI, scifi["campaign"]))}
    assert expected["gothique"][1]["title_font"] == "Grenze Gotisch" and expected["scifi"][1]["title_font"] == "Tektur"
    assert expected["gothique"][1]["accent"] != expected["scifi"][1]["accent"]
    assert expected["scifi"][1]["accent"] != SCIFI["sheet"]["interface"]["accent"]  # le cyan demandé est trop proche du « bonus » : corrigé
    seen, errors = {}, []
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, chromium_sandbox=False)
        try:
            context = browser.new_context(locale="fr-FR", viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(stack.urls["hub"] + "/login")
            page.get_by_label("Identifiant", exact=True).fill("alice")
            page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
            page.get_by_role("button", name="Se connecter", exact=True).click()
            page.get_by_role("heading", name="Bonjour, alice.").wait_for()
            for name, (game, theme) in expected.items():
                # Un MJ humain ne mène qu'une partie active (hub, ART-10) : la première est mise en pause avant la seconde.
                hub(stack, "admin", "POST", f"/api/v1/games/{game['session']}/start")
                page.goto(f"{stack.urls['table']}/sessions/{game['session']}")
                try:
                    page.get_by_role("button", name="Rejoindre la session").click(timeout=15000)
                except Exception:  # noqa: BLE001 - déjà entrée : pas de consentement à donner
                    pass
                try:
                    page.wait_for_function("name => getComputedStyle(document.documentElement).getPropertyValue('--da-gold').trim() === name",
                                           arg=theme["accent"], timeout=30000)
                except sync_api.TimeoutError:
                    page.screenshot(path=str(captures(stack) / f"echec-{name}.png"))
                    pytest.fail(f"{name} : accent {page.evaluate(READ, ['--da-gold'])} au lieu de {theme['accent']} sur {page.url} : "
                                + page.inner_text("body")[:300])
                probe = page.evaluate(PROBE)
                font = probe["title"].split(",")[0].strip("\"' ")
                assert page.evaluate("font => document.fonts.load('600 20px \"' + font + '\"').then(found => found.length)",
                                     theme["title_font"]) >= 1  # servie par la table elle-même
                seen[name] = {"accent": page.evaluate(READ, ["--da-gold"])["--da-gold"], "titre": font, "bouton": probe["fill"],
                              "charte": page.evaluate(READ, list(KEPT))}
                page.screenshot(path=str(captures(stack) / f"partie-{name}-390.png"), full_page=True)
                assert seen[name]["accent"] == theme["accent"] and font == theme["title_font"], (name, seen[name], theme)
                assert seen[name]["bouton"] == rgb(theme["accent"]), (name, seen[name])
                hub(stack, "admin", "POST", f"/api/v1/games/{game['session']}/pause")
            # Couleurs de sens et reste de la charte : celles de la charte dans les deux parties.
            assert seen["gothique"]["charte"] == seen["scifi"]["charte"], seen
            assert all(seen["gothique"]["charte"][name] for name in KEPT), seen["gothique"]["charte"]
            assert seen["gothique"]["accent"] != seen["scifi"]["accent"] and seen["gothique"]["titre"] != seen["scifi"]["titre"]
            assert not errors, errors
        finally:
            browser.close()
    print("\nrecette direction artistique : interfaces", json.dumps({k: {x: v[x] for x in ("accent", "titre")} for k, v in seen.items()}))


# ---------------------------------------------------------------- critère 7 : rien du MJ seul chez un joueur
def test_7_aucun_element_du_mj_seul_de_la_fiche_n_arrive_a_un_joueur(stack):
    from support.screen import Listener
    sheets = {GOTHIQUE["slug"]: state["gothique2"], SCIFI["slug"]: SCIFI}
    secrets = [GOTHIQUE["repere"], SCIFI["repere"], state["precision"]]
    for universe in sheets.values():  # le style, les couleurs et ce qu'il faut éviter trahissent un lieu secret : MJ seul
        images = universe["sheet"]["images"]
        secrets += [images["style"]["fr"], images["style"]["en"], images["avoid"]["fr"], images["avoid"]["en"], *images["palette"]]
    secrets += ["Cold neon and chrome", "Néon froid et chrome"]
    read = {}  # ce qu'un joueur a reçu, par lecture

    def reading(name, response, expected):
        assert response.status_code in expected, (name, response.status_code, response.text[:300])
        read[name] = response.text

    games = {GOTHIQUE["slug"]: state["gothique_game"], SCIFI["slug"]: state["scifi_game"]}
    screens = {slug: Listener(stack, "alice", game["session"]) for slug, game in games.items()}
    try:
        for slug, game in games.items():
            universe = sheets[slug]
            for user in ("alice", "bob") if slug == GOTHIQUE["slug"] else ("alice",):
                # Lectures ouvertes au joueur : la fiche réduite à son interface, le thème, ses fiches et son état de table.
                reading(f"{slug}/{user}/fiche", codex(stack, "GET", "/art-direction", universe, user=user, expect=None,
                                                      params={"campaign_ref": game["campaign"]}), (200, 403))
                reading(f"{slug}/{user}/thème", codex(stack, "GET", "/art-direction/theme", universe, user=user, expect=None,
                                                      params={"campaign_ref": game["campaign"]}), (200,))
                for refused in ("/style-precisions/npc/gardien", "/art-direction/images", "/art-direction/board/npc",
                                "/art-direction/generation"):
                    reading(f"{slug}/{user}/refus{refused}", codex(stack, "GET", refused, universe, user=user, expect=None,
                                                                   params={"campaign_ref": game["campaign"]}), (403, 404))
                reading(f"{slug}/{user}/relance", codex(stack, "POST", "/art-direction/regenerate", universe, user=user, expect=None,
                                                        params={"campaign_ref": game["campaign"]}, json={"all_previous": True}), (403, 404))
                reading(f"{slug}/{user}/précision écrite", codex(stack, "PUT", "/style-precisions/npc/gardien", universe, user=user,
                                                                 expect=None, json={"mode": "complete", "text": text("x")}), (403, 404))
                reading(f"{slug}/{user}/thème au hub", hub(stack, user, "GET", f"/api/v1/sessions/{game['session']}/theme", expect=None), (200,))
                reading(f"{slug}/{user}/contexte de la partie", hub(stack, user, "GET", f"/api/v1/sessions/{game['session']}/context",
                                                                     expect=None), (200, 403))
                reading(f"{slug}/{user}/partie", hub(stack, user, "GET", f"/api/v1/games/{game['session']}", expect=None), (200, 403, 404))
                reading(f"{slug}/{user}/état de la table", stack.api("table", "GET", f"/api/v1/sessions/{game['session']}/state",
                                                                    stack.user_token(user, "table"), expect=None), (200,))
                if user in game["ids"]:
                    reading(f"{slug}/{user}/fiche de personnage", characters(stack, user, "GET", "/characters/" + game["ids"][user], expect=None), (200,))
                    reading(f"{slug}/{user}/propositions", characters(stack, user, "GET", f"/characters/{game['ids'][user]}/proposals",
                                                                      expect=None), (200,))
        # Un compte sans rôle dans l'univers n'en apprend même pas l'existence.
        for slug, universe in sheets.items():
            assert codex(stack, "GET", "/art-direction", universe, user="carol", expect=None).status_code == 404, slug
        events = {slug: json.dumps([event for _, event in screen.events]) for slug, screen in screens.items()}
        assert all(events.values())
        read |= {f"{slug}/événements de la table": value for slug, value in events.items()}
    finally:
        for screen in screens.values():
            screen.close()
    leaks = {name: [secret for secret in secrets if secret.lower() in body.lower()] for name, body in read.items()}
    assert not {name: found for name, found in leaks.items() if found}, {n: f for n, f in leaks.items() if f}
    for name, body in read.items():
        assert "gm_notes" not in body, name
    # La MJ, elle, lit la fiche entière (le contrôle n'est pas un refus de tout).
    sheet = codex(stack, "GET", "/art-direction", GOTHIQUE).json()
    assert GOTHIQUE["repere"] in json.dumps(sheet["gm_notes"]), sheet


# ---------------------------------------------------------------- démo de recette (PRS-14)
class Member:
    """Un compte de la pile, vu comme un membre de la démo (`scripts/recette-demo.py`)."""

    def __init__(self, stack, user):
        self.stack, self.user, self.sub = stack, user, stack.hub[user]

    def api(self, method, service, path, body=None, headers=None):
        response = self.stack.api(service, method, path, self.stack.user_token(self.user, service), expect=None,
                                  **({"json": body} if body is not None else {}))
        try:
            return response.status_code, response.json()
        except ValueError:
            return response.status_code, response.text

    def forget(self):
        """Le jeton de la pile est émis à chaque appel : rien à oublier."""


def test_8_les_etapes_direction_artistique_de_la_demo_de_recette_passent_sur_la_vraie_pile(stack):
    import importlib.util
    script = Path(__file__).parents[1] / "scripts" / "recette-demo.py"
    spec = importlib.util.spec_from_file_location("recette_demo_da", script)
    sys_path = __import__("sys").path
    sys_path.insert(0, str(script.parent))
    try:
        demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(demo)
    finally:
        sys_path.remove(str(script.parent))

    class Team:  # `createur` et `ami` de la démo : le compte admin et un compte sans rôle dans l'univers
        team = {"createur": Member(stack, "admin"), "ami": Member(stack, "carol")}
        games = {}

        def call(self, role, method, service, path, body=None, accepted=(200, 201), what=None, headers=None):
            status, value = self.team[role].api(method, service, path, body)
            if status not in accepted:
                raise demo.Failed(f"{what or path} : HTTP {status} {value}")
            return value

    team = Team()
    demo.setup_art_direction(team)
    steps = {step["id"] for step in demo.checklist() if step["passage"] == "direction-artistique"}
    assert steps == {"direction-artistique-fiche", "direction-artistique-changement"} == {
        key for key, (setup, _, _) in demo.CHECKS.items() if setup == "art"}
    for step in ("direction-artistique-fiche", "direction-artistique-changement"):
        seen = demo.CHECKS[step][2](team)
        assert seen, step
