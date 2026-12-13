"""Recette du butin et du commerce (CDC « Butin, inventaire de groupe et commerce » v1.0, lot 5, §13 et §14 critères 1 à 4).

Une partie de « Le Phare des Brumes » au MJ IA, sur la vraie pile (support/stack.py) : seuls le modèle (fournisseur
factice réactif, quelques réponses écrites d'avance) et les octets des médias sont factices. L'hôte `admin` mène,
`alice` et `dave` jouent. Quatre écrans écoutent la table : alice, dave, l'hôte (vue MJ) et la télé (vue du groupe).
Les tests se suivent : chacun reprend l'état laissé par le précédent.

0. Butin préparé (BU-8) : l'agent de préparation propose le butin du phare, la créatrice le corrige au Studio : 45 po,
   une épée longue du SRD, une potion et un anneau inconnus, une caisse de lingots de 300 lb.
1. Combat puis butin (critère 1) : dave abat un naufrageur ; le MJ IA, à la fouille, donne le butin préparé (trouvé).
   L'hôte ouvre le partage : alice et dave réclament l'anneau, un d20 chacun, un seul gagnant ; rien de perdu ni de
   dupliqué ; ce que personne ne réclame va au sac commun, les pièces à la caisse.
2. Sac, caisse et poids (critère 2) : sac commun et caisse visibles des deux joueurs ; la caisse de lingots prévient
   avant le dépassement, puis réduit la Vitesse ; le journal retrace chaque mouvement (qui, quoi, quand).
3. Objets inconnus (critère 3, tests par rôle) : propriétés de l'anneau et de la potion jamais envoyées aux joueurs ni à
   la télé, ni par la table, ni par rpg-characters ; identifié par Arcanes, l'anneau montre ses propriétés à tous et
   garde qui l'a identifié.
4. Commerce (critère 4) : marchand de la scène (stock caché, difficulté de marchandage) ; marchandage réussi qui baisse
   le prix, difficulté jamais montrée ; achat sur la bourse et sur la caisse, rejoué sans doublon ; vente à moitié prix ;
   le marchand refuse, propose un autre prix, montre son stock caché ; étal généré par les règles.
"""
import json
import threading
import time
from uuid import uuid4

import pytest

from support.screen import Listener
from support.stack import Stack, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, SLUG, UNIVERSE

SCENE = "scene/le-phare"
SCREENS = ("alice", "dave", "admin", "tv")  # deux joueurs, l'hôte (vue MJ), la télé (vue du groupe, compte de l'hôte)
PLAYERS = ("alice", "dave", "tv")
BANDIT = ("npc/naufrageur-du-noroit", "Naufrageur du Noroît")
# Ce qui ne doit jamais atteindre un joueur ni la télé (§7, BU-12, BU-17) : propriétés des objets inconnus, stock caché.
RING_SECRET, POTION_SECRET, STOCK_SECRET = "ANNEAU-DE-PROTECTION-SECRET", "POTION-DE-SOINS-SECRETE", "RESERVE-SECRETE"
LOOT = {
    "title": {"fr": "Butin des naufrageurs", "en": "The wreckers' loot"},
    "discovery": {"fr": "Sur le corps du naufrageur", "en": "On the wrecker's body"},
    "coins": {"gp": 45},
    "items": [
        {"ref": "rules:equipment/longsword", "name": {"fr": "Épée longue", "en": "Longsword"}},
        {"name": {"fr": "Potion inconnue", "en": "Unknown potion"},
         "description": {"fr": "Une fiole au liquide bleu", "en": "A vial of blue liquid"}, "weight_lb": 0.5,
         "identified": False, "properties": {"secret": POTION_SECRET, "rarity": "common"}},
        {"name": {"fr": "Anneau étrange", "en": "Strange ring"},
         "description": {"fr": "Un anneau gravé de runes", "en": "A ring engraved with runes"}, "weight_lb": 0,
         "price": {"gp": 350}, "identified": False,
         "properties": {"secret": RING_SECRET, "rarity": "rare", "identify_dc": 12}},
        {"name": {"fr": "Caisse de lingots", "en": "Crate of ingots"}, "weight_lb": 300, "price": {"gp": 60}},
    ],
}
MERCHANT = {
    "name": {"fr": "Forge du phare", "en": "The lighthouse forge"},
    "stock": [
        {"ref": "rules:equipment/shield", "quantity": 2},
        {"ref": "rules:equipment/dagger", "quantity": 5},
        {"ref": "rules:equipment/handaxe", "quantity": 3},
        {"name": {"fr": "Lame runique", "en": "Runic blade"}, "description": {"fr": "Une lame qui luit"},
         "price": {"gp": 300}, "weight_lb": 3, "hidden": True},
        {"name": {"fr": "Réserve du forgeron", "en": "Smith's reserve"}, "description": {"fr": STOCK_SECRET},
         "price": {"gp": 900}, "weight_lb": 10, "hidden": True},
    ],
    # Difficulté du marchand, basse : les prétirés ont Charisme 8 (tableau standard), un 1 au dé peut encore échouer.
    "haggle_dc": 2,
    "buys": True,
}
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("butin-commerce"), DATA["sounds"]).start()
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


def characters(stack, user, method, path, **kw):
    campaign = state["campaign"].removeprefix("campaign/")
    return stack.api("characters", method, f"/api/v1/campaigns/{campaign}{path}", stack.user_token(user, "characters"),
                     **kw)


def inventory(stack, user):
    return characters(stack, user, "GET", "/inventory").json()


def gm_script(stack, role, *items):
    stack.command("gm-agents", op="script", role=role, items=list(items))


def write(stack, method, path, body, user="admin", **kw):
    """Commande de table de l'hôte, à la version courante de l'état."""
    version = table(stack, user, "GET", "/state").json()["version"]
    return table(stack, user, method, path, json={"operation_id": str(uuid4()), "expected_version": version, **body},
                 **kw).json()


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


def resolve(stack, action, d20=15):
    """L'hôte résout une action par les règles, dés saisis à la main (`d20` sur chaque d20, la moyenne haute ailleurs)."""
    rolls = []
    for _ in range(6):
        answer = write(stack, "POST", "/resolve", {"action": action, "lang": "fr", "dice": "manual", "rolls": rolls})
        wanted = [r for place in (answer, answer.get("rules") or {}, answer.get("result") or {})
                  if place.get("outcome") == "roll_required" for r in place.get("rolls") or []]
        wanted = [r for r in wanted if r["id"] not in {x["id"] for x in rolls}]
        if not wanted:
            assert answer.get("outcome") == "effects", json.dumps(answer)[:800]
            return answer
        for item in wanted:
            spec = item.get("dice") or {}
            faces = int(spec.get("faces") or 20)
            rolls.append({"id": item["id"], "dice": [d20 if faces == 20 else faces // 2 + 1] * int(spec.get("count") or 1)})
    pytest.fail("dés toujours demandés")


def marks():
    return {name: screen.mark() for name, screen in state["screens"].items()}


def wait_for(screen, mark, kind, where, timeout=20.0):
    return screen.wait(mark, kind, timeout=timeout, where=where)[1]["payload"]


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


def character_id(user):
    return state["characters"][user].removeprefix("characters:")


def items_by_name(view):
    """Objets du groupe d'une vue d'inventaire (sac commun, personnages, butins) : {nom: [objet]}."""
    found = {}

    def walk(value):
        if isinstance(value, dict):
            if isinstance(value.get("id"), str) and value["id"].startswith("party-item/"):
                found.setdefault(value.get("name"), []).append(value)
                return
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(view)
    return found


def leaks(text, secrets):
    return [secret for secret in secrets if secret in text]


def player_traffic(secrets):
    """Ce que chaque joueur et la télé ont reçu de la table par le WebSocket, secrets cherchés dedans."""
    return {name: leaks(json.dumps([event for _, event in state["screens"][name].events], ensure_ascii=False), secrets)
            for name in PLAYERS}


# ---------------------------------------------------------------- mise en place : butin préparé (BU-8)
def test_0_le_butin_propose_a_la_preparation_est_corrige_par_la_creatrice(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    codex(stack, "POST", "/entities", json={
        "universe_id": UNIVERSE, "id": BANDIT[0], "type": "npc", "visibility": "gm", "name": {"fr": BANDIT[1], "en": None},
        "data": {"stat_block": {"base": {"ref": "rules:monster/bandit", "edition_id": EDITION}}}})
    stack.prepare([f"{UNIVERSE}:{SCENE}"])
    proposed = codex(stack, "GET", "/prepared", params={"owner_id": SCENE, "kind": "loot"}).json()["items"]
    assert len(proposed) == 1 and proposed[0]["status"] == "ready" and proposed[0]["data"]["items"], proposed
    element = proposed[0]
    corrected = codex(stack, "PATCH", "/prepared/" + element["id"].split("/", 1)[1],
                      json={"expected_revision": element["revision"], "data": LOOT}).json()
    assert corrected["corrected"] and corrected["data"]["coins"] == {"gp": 45}, corrected
    state["loot_element"] = element["id"]


def test_0_partie_au_mj_ia_et_ecrans(stack):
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
    state["screens"] = {name: Listener(stack, "admin" if name == "tv" else name, state["session"],
                                       view="tv" if name == "tv" else None) for name in SCREENS}


# ---------------------------------------------------------------- critère 1 : combat puis butin
def test_1_combat_puis_le_mj_ia_donne_le_butin_prepare(stack):
    write(stack, "PATCH", "/map", {"map": {"width": 12, "height": 8}})
    for index, user in enumerate(("alice", "dave")):
        write(stack, "POST", "/tokens", {"source_ref": state["characters"][user], "name": {"fr": user}, "x": 2,
                                         "y": 3 + index, "visibility": "public"})
    write(stack, "POST", "/tokens", {"source_ref": "codex:" + BANDIT[0], "name": {"fr": BANDIT[1]}, "x": 3, "y": 4,
                                     "visibility": "public"})
    tokens = {t["source_ref"]: t["id"] for t in table(stack, "admin", "GET", "/state").json()["tokens"]}
    write(stack, "POST", "/combat/start", {"token_ids": list(tokens.values())})
    resolve(stack, {"kind": "damage", "user": tokens[state["characters"]["dave"]],
                    "targets": [tokens["codex:" + BANDIT[0]]], "check": {"test": "attack_roll", "bonus": 5},
                    "damage": [{"dice": "1d8", "bonus": 40, "damage_type": "slashing"}]}, d20=18)
    write(stack, "POST", "/combat/end", {})
    # La fouille : le MJ IA (narrateur) donne le butin préparé du phare ; il devient trouvé, visible du groupe.
    gm_script(stack, "router", {"intent": "roleplay", "summary": "fouille le corps du naufrageur", "target": None,
                                "action_type": "other"})
    gm_script(stack, "narrator",
              {"tool_calls": [{"tool": "give_prepared_loot",
                               "arguments": {"element_id": state["loot_element"], "scene_id": SCENE}}]},
              "Sur le corps du naufrageur, une bourse, une épée, une fiole bleue et un anneau gravé.")
    act(stack, "Je fouille le corps du naufrageur.", user="dave")
    loots = inventory(stack, "admin")["loots"]
    assert [loot["status"] for loot in loots] == ["found"], loots
    assert loots[0]["source_ref"] == "codex:" + state["loot_element"], loots
    state["loot_id"] = loots[0]["id"]
    # Trouvé, il est visible des joueurs : nom et description seulement pour les objets inconnus.
    seen = items_by_name(inventory(stack, "alice"))
    assert {"Épée longue", "Potion inconnue", "Anneau étrange", "Caisse de lingots"} <= set(seen), sorted(seen)


def test_1_le_butin_se_partage_en_quelques_clics_avec_un_de_en_cas_de_conflit(stack):
    mark = marks()
    begin = time.monotonic()
    opened = table(stack, "admin", "POST", "/loot-shares", json={
        "operation_id": str(uuid4()), "loot_id": state["loot_id"], "lang": "fr"}).json()
    share = opened["share_id"].removeprefix("loot-share/")
    for name in SCREENS:  # BU-4 : le butin s'affiche sur les écrans des joueurs présents
        wait_for(state["screens"][name], mark[name], "loot.updated", lambda e: e["payload"]["share_id"] == opened["share_id"])
    ids = {item["name"]: item["item_id"] for item in opened["items"]}
    clicks = {"alice": 0, "dave": 0}

    def click(user, path, body):
        clicks[user] += 1
        return table(stack, user, "POST", f"/loot-shares/{share}{path}", json=body).json()
    # Deux joueurs veulent l'anneau ; alice prend la potion, dave l'épée ; personne ne veut la caisse de lingots.
    for user, wanted in (("alice", ("Anneau étrange", "Potion inconnue")), ("dave", ("Anneau étrange", "Épée longue"))):
        for name in wanted:
            click(user, "/claims", {"item_id": ids[name], "claimed": True})
    click("alice", "/ready", {"ready": True})
    done = click("dave", "/ready", {"ready": True})  # tous prêts : le partage se fait seul
    if done.get("status") != "shared":
        done = wait_for(state["screens"]["alice"], mark["alice"], "loot.updated",
                        lambda e: e["payload"]["share_id"] == opened["share_id"] and e["payload"]["status"] == "shared")
    took = time.monotonic() - begin
    outcome = done["outcome"]
    ring = outcome[ids["Anneau étrange"]]
    alice_ref, dave_ref = state["characters"]["alice"], state["characters"]["dave"]
    # BU-6 : un d20 par réclamant, le plus haut l'emporte (les ex aequo relancent), un seul gagnant.
    last = ring["rounds"][-1]
    assert {roll["character_ref"] for roll in ring["rounds"][0]} == {alice_ref, dave_ref}, ring
    assert all(1 <= roll["total"] <= 20 for round_ in ring["rounds"] for roll in round_), ring
    best = max(roll["total"] for roll in last)
    assert [roll["character_ref"] for roll in last if roll["total"] == best] == [ring["to"]], ring
    assert outcome[ids["Potion inconnue"]]["to"] == alice_ref and outcome[ids["Épée longue"]]["to"] == dave_ref, outcome
    assert all(value["status"] == "done" for value in outcome.values()), outcome
    # Chaque dé est au journal de la partie, public, avec le nom des personnages (lu par alice).
    end, entries = time.monotonic() + 20, []
    while time.monotonic() < end and not entries:
        entries = [entry for entry in hub(stack, "alice", "GET", f"/api/v1/sessions/{state['session']}/journal",
                                          params={"limit": 200}).json()["items"]
                   if (entry.get("text") or "").startswith("Butin · Anneau étrange")]
        time.sleep(0.5)
    assert entries and "Elarion" in entries[0]["text"] and "Brunhild" in entries[0]["text"], entries
    # Rien de perdu ni de dupliqué : chaque objet une fois, chez son gagnant ; le reste au sac, l'or à la caisse.
    view = inventory(stack, "admin")
    seen = items_by_name(view)
    for name in ("Épée longue", "Potion inconnue", "Anneau étrange", "Caisse de lingots"):
        assert len(seen[name]) == 1, (name, seen.get(name))
    assert seen["Caisse de lingots"][0]["holder"] == "party"
    assert seen["Anneau étrange"][0]["holder"] == ring["to"].removeprefix("characters:"), (seen["Anneau étrange"], ring)
    assert [loot["status"] for loot in view["loots"]] == ["shared"], view["loots"]
    assert view["purse"].get("gp") == 45, view["stash"]
    # Un renvoi du partage (coupure) ne rejoue rien.
    again = table(stack, "alice", "POST", f"/loot-shares/{share}/resolve", expect=(200, 409)).json()
    assert again.get("status", "shared") == "shared" or again.get("code") == "loot_already_shared", again
    assert {name: len(value) for name, value in items_by_name(inventory(stack, "admin")).items()} == \
        {name: len(value) for name, value in seen.items()}
    state.update(ring_holder=ring["to"], share_s=round(took, 1), clicks=clicks)
    assert took < 60, took  # §7 : moins d'une minute


# ---------------------------------------------------------------- critère 2 : sac, caisse, poids, journal
def test_2_sac_commun_et_caisse_visibles_de_tous_les_joueurs(stack):
    for user in ("alice", "dave"):
        view = inventory(stack, user)
        assert view["purse"].get("gp") == 45, (user, view["purse"])
        bag = [item["name"] for item in view["stash"]["items"]]
        assert bag == ["Caisse de lingots"], (user, bag)


def test_2_le_poids_previent_avant_le_depassement_puis_reduit_la_vitesse(stack):
    crate = items_by_name(inventory(stack, "alice"))["Caisse de lingots"][0]
    alice = character_id("alice")
    before = stack.api("characters", "GET", f"/api/v1/characters/{alice.removeprefix('character/')}/load",
                       stack.user_token("alice", "characters")).json()
    move = {"item_id": crate["id"], "to": alice}
    warned = characters(stack, "alice", "POST", "/inventory/moves", json={"operation_id": str(uuid4()), **move}).json()
    assert warned["applied"] is False and warned["warning"] is True, warned
    assert warned["encumbrance"]["after_status"] == "over_capacity", warned  # BU-11 : rien ne bouge sans confirmation
    assert items_by_name(inventory(stack, "alice"))["Caisse de lingots"][0]["holder"] == "party"
    moved = characters(stack, "alice", "POST", "/inventory/moves", json={
        "operation_id": str(uuid4()), "confirm_over_capacity": True, **move}).json()
    assert moved.get("applied", True) is not False, moved
    after = stack.api("characters", "GET", f"/api/v1/characters/{alice.removeprefix('character/')}/load",
                      stack.user_token("alice", "characters")).json()
    # BU-10 : la charge vient du moteur de règles ; au-delà de la capacité, Vitesse réduite.
    assert before["status"] == "within" and before["speed_ft"] is None, before
    assert after["status"] == "over_capacity" and after["speed_ft"] == 5, after
    state["load"] = (before, after)
    characters(stack, "alice", "POST", "/inventory/moves", json={"operation_id": str(uuid4()), "item_id": crate["id"],
                                                                  "to": "party"})


# ---------------------------------------------------------------- critère 3 : objets inconnus (par rôle)
def test_3_les_proprietes_des_objets_inconnus_n_arrivent_sur_aucun_ecran_joueur(stack):
    for user in ("alice", "dave"):
        text = json.dumps(inventory(stack, user), ensure_ascii=False)
        assert not leaks(text, (RING_SECRET, POTION_SECRET)), user
        unknown = items_by_name(json.loads(text))["Anneau étrange"][0]
        assert unknown["identified"] is False and "properties" not in unknown and "ref" not in unknown, unknown
    assert player_traffic((RING_SECRET, POTION_SECRET)) == {name: [] for name in PLAYERS}
    # Le MJ voit tout.
    assert RING_SECRET in json.dumps(inventory(stack, "admin"))


def test_3_identifie_par_arcanes_l_anneau_montre_ses_proprietes_et_garde_qui(stack):
    holder = state["ring_holder"]
    user = next(name for name, ref in state["characters"].items() if ref == holder or ref.endswith(holder))
    ring = items_by_name(inventory(stack, user))["Anneau étrange"][0]
    body = {"operation_id": str(uuid4()), "method": "arcana_check", "character_id": character_id(user)}
    path = f"/party-items/{ring['id'].removeprefix('party-item/')}/identification"
    answer = characters(stack, user, "POST", path, json=body).json()
    if answer.get("outcome") == "roll_required":
        assert all("target" not in roll for roll in answer["rolls"]), answer  # le joueur ne voit pas le DD
        answer = characters(stack, user, "POST", path, json={**body, "operation_id": str(uuid4()), "rolls": [
            {"id": roll["id"], "dice": [18]} for roll in answer["rolls"]]}).json()
    assert answer["identified"] is True, answer
    for other in ("alice", "dave"):
        shown = items_by_name(inventory(stack, other))["Anneau étrange"][0]
        assert shown["identified"] is True and RING_SECRET in json.dumps(shown), (other, shown)
        assert shown["identified_by"] == character_id(user) and shown["identified_method"] == "arcana_check", shown
    state["identifier"] = user


# ---------------------------------------------------------------- critère 4 : commerce
def stall_view(stack, user):
    return table(stack, user, "GET", "/market-stalls").json()["items"][-1]


def test_4_le_marchand_de_la_scene_ouvre_son_etal_sans_rien_de_cache_pour_les_joueurs(stack):
    # Marchand de la scène, noté par l'hôte dans la version de la campagne (le Studio ne prépare pas encore de marchand).
    element = codex(stack, "POST", "/prepared", params={"campaign_ref": state["campaign"]}, json={
        "owner_id": SCENE, "kind": "merchant", "data": MERCHANT, "session_ref": "session/" + state["session"],
        "author_kind": "human_gm"}).json()
    candidates = table(stack, "admin", "GET", "/market-stalls/candidates").json()["items"]
    assert element["id"] in [c["element_id"] for c in candidates], candidates
    table(stack, "alice", "GET", "/market-stalls/candidates", expect=(403,))
    mark = marks()
    opened = table(stack, "admin", "POST", "/market-stalls", json={
        "operation_id": str(uuid4()), "element_id": element["id"], "lang": "fr"}).json()
    state["stall"] = opened["stall_id"].removeprefix("market-stall/")
    assert opened["haggle_dc"] == 2 and sum(line["hidden"] for line in opened["stock"]) == 2, opened
    for name in PLAYERS:
        shown = wait_for(state["screens"][name], mark[name], "market.updated",
                         lambda e: e["payload"]["stall_id"] == opened["stall_id"])
        assert "haggle_dc" not in shown and len(shown["stock"]) == 3, (name, shown)
        assert not leaks(json.dumps(shown, ensure_ascii=False), (STOCK_SECRET, "Lame runique")), name
    # Prix et noms du moteur de règles (SRD), dans la langue de la partie : bouclier 10 po, dague 2 po, hachette 5 po.
    prices = {line["name"]: line["price_cp"] for line in stall_view(stack, "alice")["stock"]}
    assert prices == {"Bouclier": 1000, "Dague": 200, "Hachette": 500}, prices


def purse_of(view, user):
    ref = character_id(user)
    for character in view["characters"]:
        if character["id"] == ref:
            return character["purse"]
    pytest.fail(f"bourse de {user} introuvable")


def cp(purse):
    rates = {"cp": 1, "sp": 10, "ep": 50, "gp": 100, "pp": 1000}
    return sum(rates[cur] * amount for cur, amount in purse.items())


def test_4_un_marchandage_reussi_baisse_le_prix_et_la_difficulte_reste_cachee(stack):
    stock = {line["name"]: line for line in stall_view(stack, "dave")["stock"]}
    attempts = []
    for user in ("dave", "alice"):
        for name in stock:
            entry = table(stack, user, "POST", f"/market-stalls/{state['stall']}/haggles", json={
                "side": "buy", "line_id": stock[name]["line_id"], "skill": "persuasion"}).json()
            assert not {"dc", "haggle_dc", "target_dc"} & set(entry), entry  # la difficulté reste cachée
            attempts.append((user, name, entry))
            if entry["success"]:
                break
            assert entry["new_price_cp"] == entry["price_cp"], entry  # un échec ne change rien
        if attempts[-1][2]["success"]:
            break
    user, name, entry = attempts[-1]
    assert entry["success"] and entry["new_price_cp"] < entry["price_cp"], attempts
    # Une seule tentative par personnage et par objet.
    again = table(stack, user, "POST", f"/market-stalls/{state['stall']}/haggles", expect=(409,), json={
        "side": "buy", "line_id": stock[name]["line_id"], "skill": "intimidation"}).json()
    assert "market_already_haggled" in json.dumps(again), again
    state["haggle"] = (user, name, entry)


def test_4_achat_sur_la_bourse_puis_sur_la_caisse_rejoue_sans_doublon(stack):
    user, name, entry = state["haggle"]
    line = next(line for line in stall_view(stack, user)["stock"] if line["name"] == name)
    before = cp(purse_of(inventory(stack, "admin"), user))
    body = {"operation_id": str(uuid4()), "side": "buy", "line_id": line["line_id"], "quantity": 1, "payer": "character"}
    bought = table(stack, user, "POST", f"/market-stalls/{state['stall']}/trades", json=body).json()
    replay = table(stack, user, "POST", f"/market-stalls/{state['stall']}/trades", json=body).json()  # coupure : renvoi
    assert replay["trade"]["operation_id"] == bought["trade"]["operation_id"]
    view = inventory(stack, "admin")
    assert before - cp(purse_of(view, user)) == entry["new_price_cp"], (before, purse_of(view, user), entry)
    held = [item for item in items_by_name(view).get(name, []) if item["holder"] == character_id(user)]
    # Payé et reçu une fois, sous le nom de l'étal (langue de la partie).
    assert len(held) == 1 and held[0]["quantity"] == 1, sorted(items_by_name(view))
    # L'autre joueur paie avec la caisse commune, au prix du moteur (son marchandage à lui n'a pas eu lieu).
    other = "alice" if user == "dave" else "dave"
    dagger = next(line for line in stall_view(stack, other)["stock"] if line["name"] != name and line["quantity"] > 0)
    purse = cp(view["purse"])
    table(stack, other, "POST", f"/market-stalls/{state['stall']}/trades", json={
        "operation_id": str(uuid4()), "side": "buy", "line_id": dagger["line_id"], "quantity": 1, "payer": "party"})
    after = inventory(stack, "admin")
    assert purse - cp(after["purse"]) == dagger["price_cp"], (purse, after["purse"])
    state["bought"] = {user: name, other: dagger["name"]}


def test_4_vente_a_moitie_prix_et_le_marchand_joue_par_le_mj(stack):
    sword = items_by_name(inventory(stack, "dave"))["Épée longue"][0]
    stall = stall_view(stack, "dave")
    quote = stall["quotes"][sword["id"]]
    offer = table(stack, "admin", "GET", "/market-stalls").json()["items"][-1]["quotes"][sword["id"]]
    assert quote["price_cp"] == offer["price_cp"] == 750, quote  # BU-18 : épée longue 15 po, rachetée 7 po 5 pa
    # Un objet inconnu n'a pas de prix de rachat tant que le marchand n'en donne pas (sa valeur dirait ce qu'il est).
    potion = items_by_name(inventory(stack, "alice"))["Potion inconnue"][0]
    assert stall["quotes"][potion["id"]]["price_cp"] is None, stall["quotes"][potion["id"]]
    table(stack, "alice", "POST", f"/market-stalls/{state['stall']}/trades", expect=(409,), json={
        "operation_id": str(uuid4()), "side": "sell", "item_id": potion["id"], "quantity": 1, "payer": "character"})
    # BU-19 : le marchand refuse la caisse de lingots, propose 4 po pour la potion, sort sa lame runique.
    crate = items_by_name(inventory(stack, "alice"))["Caisse de lingots"][0]
    table(stack, "admin", "POST", f"/market-stalls/{state['stall']}/answers", json={"item_id": crate["id"], "refused": True})
    table(stack, "admin", "POST", f"/market-stalls/{state['stall']}/answers", json={"item_id": potion["id"], "price_cp": 400})
    blade = next(line for line in table(stack, "admin", "GET", "/market-stalls").json()["items"][-1]["stock"]
                 if line["name"] == "Lame runique")
    table(stack, "admin", "POST", f"/market-stalls/{state['stall']}/answers", json={"line_id": blade["line_id"], "hidden": False})
    stall = stall_view(stack, "alice")
    assert stall["quotes"][crate["id"]]["refused"] and stall["quotes"][potion["id"]]["price_cp"] == 400
    assert "Lame runique" in [line["name"] for line in stall["stock"]]
    assert not leaks(json.dumps(stall, ensure_ascii=False), (STOCK_SECRET,))
    table(stack, "alice", "POST", f"/market-stalls/{state['stall']}/trades", expect=(409,), json={
        "operation_id": str(uuid4()), "side": "sell", "item_id": crate["id"], "quantity": 1, "payer": "character"})
    # dave vend l'épée : sa bourse prend le prix de rachat, l'épée quitte l'inventaire.
    before = cp(purse_of(inventory(stack, "admin"), "dave"))
    table(stack, "dave", "POST", f"/market-stalls/{state['stall']}/trades", json={
        "operation_id": str(uuid4()), "side": "sell", "item_id": sword["id"], "quantity": 1, "payer": "character"})
    view = inventory(stack, "admin")
    assert cp(purse_of(view, "dave")) - before == 750
    assert "Épée longue" not in items_by_name(view)
    table(stack, "admin", "POST", f"/market-stalls/{state['stall']}/close")


def test_4_un_etal_sans_stock_prepare_est_genere_par_les_regles(stack):
    opened = table(stack, "admin", "POST", "/market-stalls", json={
        "operation_id": str(uuid4()), "merchant": {"name": "Échoppe du port", "kind": "general_store",
                                                   "settlement": "village"}, "seed": 42, "lang": "fr"}).json()
    assert opened["stock"] and all(type(line["price_cp"]) is int for line in opened["stock"]), opened["stock"]
    table(stack, "admin", "POST", f"/market-stalls/{opened['stall_id'].removeprefix('market-stall/')}/close")


# ---------------------------------------------------------------- §13 : journal et rôles, sur toute la partie
def test_5_le_journal_retrace_chaque_mouvement(stack):
    view = inventory(stack, "alice")
    journal = view["journal"]
    kinds = {entry["kind"] for entry in journal}
    assert {"loot_found", "loot_shared", "move", "buy", "sell", "identify"} <= kinds, sorted(kinds)
    assert all(entry.get("created_at") and entry.get("actor_role") for entry in journal), journal[:3]
    for kind in ("buy", "sell", "identify"):  # qui (le personnage), quoi (l'objet), quand
        assert all(entry["character_id"] and entry["item_name"] for entry in journal if entry["kind"] == kind), kind
    # Prise de la caisse par alice (personnage nommé), puis dépôt au sac (l'auteur et son rôle suffisent).
    moves = [entry for entry in journal if entry["kind"] == "move"]
    assert all(entry["item_name"] for entry in moves), moves
    assert any(entry["character_id"] == character_id("alice") and entry["item_name"] == "Caisse de lingots"
               for entry in moves), moves
    state["journal"] = sorted(kinds)


def test_5_rien_de_cache_n_a_atteint_un_joueur_ni_la_tele(stack):
    assert player_traffic((POTION_SECRET, STOCK_SECRET, "Réserve du forgeron", "haggle_dc")) == {name: [] for name in PLAYERS}
    for user in ("alice", "dave"):
        assert not leaks(json.dumps(inventory(stack, user), ensure_ascii=False), (POTION_SECRET,)), user
    print("\nrecette butin et commerce : partage en", state.get("share_s"), "s ; clics", state.get("clicks"),
          "; anneau à", state.get("ring_holder"), "; marchandage", state.get("haggle"), "; journal", state.get("journal"))
