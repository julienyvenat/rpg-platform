"""Recette de l'XP et de la montée de niveau (CDC « XP et montée de niveau » v1.0, lot 4, §13 et §14 critères 1 à 3).

Deux campagnes du « Phare des Brumes » sur la vraie pile (support/stack.py), aucun service simulé ; seul le Claude MJ est
un client MCP de test qui appelle les outils d'un vrai Claude (comme recette/test_claude_mj.py). L'hôte `admin` est le MJ
humain, le Claude de `carol` (co-MJ) mène la table ; `alice` (Elarion, magicien) et `dave` (Brunhild, guerrière) jouent,
`bob` (guerrier) a une place mais ne vient jamais. Les tests se suivent : chacun reprend l'état laissé par le précédent.

1. Campagne en XP, PV lancés (critère 1) : le Claude MJ termine un combat avec les créatures vaincues ; l'XP est
   calculée par le moteur de règles et partagée par trois, bob absent compris (réglage par défaut).
2. L'hôte exclut les absents entre deux séances : à la séance suivante, son XP ne va qu'aux présents ; il annule
   l'attribution, qui reste au journal. Un joueur ne peut ni attribuer ni annuler.
3. Montée au niveau 4 (critère 3) : dave monte pas à pas avec l'assistant (niveaux 2, 3 puis 4) ; au niveau 4, une
   amélioration de caractéristique interdite est refusée par le moteur, dave s'interrompt puis reprend sans relancer son
   dé de vie, puis valide une amélioration permise.
4. Annulation par le MJ (XP-12) : l'hôte annule la montée au niveau 4 ; elle redevient en attente, l'ancienne
   validation est refusée, dave la refait avec le même dé de vie.
5. Campagne en jalons (critère 2) : le Claude MJ propose un jalon, l'hôte le valide, tout le groupe (absent compris)
   peut monter ; un jalon rejeté ne donne rien ; une XP de rencontre est refusée ; alice monte au niveau 2.
"""
import json
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
import pytest

from support.stack import Stack, missing_reason
from test_claude_mj import Claude, profile
from test_phare_des_brumes import DATA, EDITION, SCENARIO, UNIVERSE

ENV = {"gm-agents": {"GM_AGENTS_CLAUDE_INTROSPECTION_TTL_S": "0"}}
PLAYERS = {"alice": "magicien-humain", "dave": "guerriere-naine", "bob": "guerriere-naine"}
DEFEATED = [{"cr": "9", "count": 2}]  # assez pour le niveau 4, pas pour le 5, partagé en trois (seuils du moteur)
BANDITS = [{"cr": "1", "count": 2}]  # rencontre de la séance où bob est exclu : ne fait monter personne au niveau 5
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("xp-montee"), DATA["sounds"], env=ENV).start()
    try:
        yield value
    finally:
        value.stop()


# ---------------------------------------------------------------- appels
def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def rules(stack, method, path, **kw):
    return stack.api("rules", method, f"/api/v1/editions/{EDITION}{path}", stack.user_token("admin", "rules"), **kw)


def table(stack, user, method, path, **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state['session']}{path}", stack.user_token(user, "table"), **kw)


def chars(stack, user, method, path, **kw):
    return stack.api("characters", method, "/api/v1" + path, stack.user_token(user, "characters"), **kw)


def campaign_path(path=""):
    return "/campaigns/" + state["campaign"].removeprefix("campaign/") + path


def progression(stack, user="admin"):
    return chars(stack, user, "GET", campaign_path("/progression"), params={"lang": "fr"}).json()


def rows(view):
    """XP et montée en attente de chaque joueur de la recette, par compte."""
    by_id = {row["id"]: row for row in view["characters"]}
    return {user: by_id[character_id(user)] for user in state["characters"]}


def character_id(user):
    return state["characters"][user].removeprefix("characters:")


def sheet_path(user, path=""):
    return "/characters/" + character_id(user).removeprefix("character/") + path


def sheet(stack, user):
    return chars(stack, user, "GET", sheet_path(user)).json()


def level_of(stack, user):
    return chars(stack, user, "GET", sheet_path(user, "/progression"), params={"lang": "fr"}).json()["level"]


def assistant(stack, user):
    return chars(stack, user, "GET", sheet_path(user, "/level-up/assistant"), params={"lang": "fr"}).json()


def step(stack, user, name, values=None, expect=(200,)):
    return chars(stack, user, "POST", sheet_path(user, "/level-up/assistant/step"), params={"lang": "fr"},
                 json={"step": name, "values": values or {}}, expect=expect).json()


def defaults(view):
    return {field["name"]: field["selected"] for field in view["fields"]}


def finish(stack, user, overrides=None):
    """Franchit les étapes restantes avec les choix proposés par défaut, sauf ``overrides`` ; rend le récapitulatif."""
    view = assistant(stack, user)
    while view["step"] != "review":
        values = {} if view["step"] == "hit_points" else defaults(view) | (overrides or {}).get(view["step"], {})
        view = step(stack, user, view["step"], values)
    return view


def apply(stack, user, operation_id, expect=(200,)):
    return chars(stack, user, "POST", sheet_path(user, "/level-up/assistant/apply"), params={"lang": "fr"},
                 json={"operation_id": operation_id}, expect=expect).json()


def present(stack, session, *users):
    for user in users:
        body = {"character_ref": state["characters"][user]} if user in state["characters"] else {}
        hub(stack, user, "PUT", f"/api/v1/sessions/{session}/presence", json=body)


def versioned(stack, **body):
    return {"operation_id": str(uuid4()), "expected_version": table(stack, "admin", "GET", "/state").json()["version"], **body}


def new_game(stack, progression_setting, gm_type):
    """Partie lancée depuis le hub ; les trois joueurs prennent un prétiré, seuls alice et dave viendront."""
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": gm_type, "expected_players": 3,
        "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"}, "lang": "fr",
        "progression": progression_setting}).json()
    session = lobby["session_id"].removeprefix("session/")
    state.update(session=session, campaign=lobby["campaign_id"], characters={})
    stack.command("hub", op="co_gm", user="carol", campaign=state["campaign"])
    stack.refresh_membership_tokens()
    for user, pregen in PLAYERS.items():
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        state["characters"][user] = hub(stack, user, "PUT", f"/api/v1/games/{session}/seat",
                                        json={"pregen": pregen}).json()["character_ref"]
    hub(stack, "admin", "POST", f"/api/v1/games/{session}/start")
    move_session(stack, session, "closed")  # première séance : tout le monde était au salon
    return open_session(stack, "Séance 2", "admin", "carol", "alice", "dave")  # bob ne revient pas


def move_session(stack, session, target):
    current = hub(stack, "admin", "GET", f"/api/v1/sessions/{session}/context").json()["session"]
    return hub(stack, "admin", "PATCH", f"/api/v1/sessions/{session}",
               json={"expected_version": current["version"], "state": target}).json()


def open_session(stack, name, *users):
    """Séance suivante de la campagne, ouverte par l'hôte ; seuls ``users`` viennent. Prendre une place au salon
    compte comme une présence à la première séance : bob n'est absent qu'à partir de celle-ci."""
    planned = hub(stack, "admin", "POST", campaign_hub_path("/sessions"), json={
        "names": {"fr": name}, "scheduled_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}).json()
    session = planned["id"].removeprefix("session/")
    for target in ("open", "running"):
        move_session(stack, session, target)
    present(stack, session, *users)
    state["session"] = session
    table(stack, "admin", "POST", "/prepare", json={"operation_id": str(uuid4()), "lang": "fr"})
    return session


def campaign_hub_path(path=""):
    return "/api/v1/campaigns/" + state["campaign"].removeprefix("campaign/") + path


# ---------------------------------------------------------------- mise en place
def test_0_univers_et_claude_de_la_co_mj(stack):
    creator = stack.user_token("admin", "codex")
    stack.api("codex", "POST", "/api/v1/universes", creator, json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    slug = UNIVERSE.split("/")[1]
    for entity in DATA["entities"]:
        stack.api("codex", "POST", f"/api/v1/universes/{slug}/entities", creator,
                  json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    stack.api("codex", "POST", f"/api/v1/universes/{slug}/entities", creator, json={
        "universe_id": UNIVERSE, "id": "npc/naufrageur", "type": "npc", "visibility": "gm",
        "name": {"fr": "Naufrageur", "en": None},
        "data": {"stat_block": {"base": {"ref": "rules:monster/bandit", "edition_id": EDITION}}}})
    browser = profile(stack, "carol")
    assert browser.put("/api/v1/me/claude", json={"enabled": True}).status_code == 200
    made = browser.post("/api/v1/me/claude/tokens", json={"label": "Claude de carol", "days": 1})
    assert made.status_code == 201, made.text
    state["claude"] = Claude(stack, made.json()["token"])


# ---------------------------------------------------------------- critère 1 : XP d'une rencontre, absents compris
def test_1_campagne_en_xp_le_claude_mj_termine_le_combat_et_le_groupe_partage_l_xp(stack):
    session = new_game(stack, {"mode": "xp", "absents_included": True, "hit_points": "roll"}, "ai")
    state["xp"] = {"campaign": state["campaign"], "session": session, "characters": dict(state["characters"])}
    attendance = hub(stack, "admin", "GET", f"/api/v1/sessions/{session}/attendance").json()
    assert sorted(attendance["character_refs"]) == sorted(state["characters"][u] for u in ("alice", "dave"))
    view = progression(stack)
    assert view["progression"] == {"mode": "xp", "absents_included": True, "hit_points": "roll"}, view["progression"]
    assert {user: (row["level"], row["xp"]) for user, row in rows(view).items()} == \
        {"alice": (1, 0), "dave": (1, 0), "bob": (1, 0)}
    # L'hôte confie la table au Claude de carol ; la guerrière de dave affronte un naufrageur.
    table(stack, "admin", "POST", "/console/ai/driver", json={"operation_id": str(uuid4()), "driver": "claude",
                                                              "operator": stack.hub["carol"]})
    for ref, name, x in ((state["characters"]["dave"], "Brunhild", 3), ("codex:npc/naufrageur", "Naufrageur", 5)):
        table(stack, "admin", "POST", "/tokens", json=versioned(stack, source_ref=ref, name={"fr": name}, x=x, y=3,
                                                                size=1, visibility="public"))
    pions = [token["id"] for token in table(stack, "admin", "GET", "/state").json()["tokens"]]
    claude = state["claude"]
    claude.ok("gm_set_mode", campaign_ref=state["campaign"], mode="combat")
    claude.ok("gm_combat", campaign_ref=state["campaign"], action="start", token_ids=pions)
    ended = claude.ok("gm_combat", campaign_ref=state["campaign"], action="end", defeated=DEFEATED,
                      reason="Les naufrageurs du Noroît")
    # XP-2 : l'XP vient du moteur de règles (même calcul demandé directement), partagée par trois (XP-6 : bob compris).
    expected = rules(stack, "POST", "/encounter-xp", json={"creatures": DEFEATED, "bonus_xp": 0, "recipients": 3}).json()
    xp = ended["xp"]
    assert xp == {"awarded": True, "total": expected["data"]["total"], "share": expected["data"]["share"],
                  "recipients": 3}, (ended, expected)
    view = progression(stack)
    award = view["awards"][0]
    assert (award["kind"], award["source"], award["status"], award["total"]) == ("xp", "encounter", "applied", xp["total"])
    assert award["session_ref"] == "session/" + session, award
    presence = {r["character_id"]: r["present"] for r in award["recipients"]}
    assert presence == {character_id("alice"): True, character_id("dave"): True, character_id("bob"): False}, presence
    # Les seuils du moteur : la part mène au niveau 4, pas au 5 (« Tu peux monter de niveau »).
    levels = {row["level"]: row["xp"] for row in rules(stack, "GET", "/progression-rules").json()["data"]["levels"]}
    assert levels[4] <= xp["share"] < levels[5], (levels, xp)
    for user, row in rows(view).items():
        assert (row["xp"], row["pending_level"], row["can_level_up"]) == (xp["share"], 4, True), (user, row)
        assert row["notice"] == "Tu peux monter de niveau", row
    # La fin de combat renvoyée (coupure) ne paie pas deux fois.
    again = claude.ok("gm_combat", campaign_ref=state["campaign"], action="end", defeated=DEFEATED)
    assert not again.get("applied") and "xp" not in again, again
    assert [a["id"] for a in progression(stack)["awards"]] == [award["id"]]
    # Ce que voit un joueur : sa progression, le journal sans la liste brute des présents ni l'auteur.
    seen = progression(stack, "alice")
    assert seen["viewer_role"] == "player" and "present" not in seen["awards"][0], seen["awards"][0]
    state["share"] = xp["share"]
    state["combat"] = {"total": xp["total"], "share": xp["share"], "threshold_4": levels[4]}


# ---------------------------------------------------------------- absents exclus par le MJ, annulation d'une attribution
def test_2_l_hote_exclut_les_absents_entre_deux_seances_puis_annule_l_attribution(stack):
    campaign_id = state["campaign"].removeprefix("campaign/")
    campaign = hub(stack, "admin", "GET", f"/api/v1/campaigns/{campaign_id}").json()
    setting = {"mode": "xp", "absents_included": False, "hit_points": "roll"}
    refused = hub(stack, "admin", "PUT", f"/api/v1/campaigns/{campaign_id}/progression", expect=(409,),
                  json={**setting, "expected_version": campaign["version"]}).json()
    assert "session_in_progress" in json.dumps(refused), refused  # pas pendant une séance
    move_session(stack, state["session"], "closed")
    campaign = hub(stack, "admin", "GET", f"/api/v1/campaigns/{campaign_id}").json()
    hub(stack, "alice", "PUT", f"/api/v1/campaigns/{campaign_id}/progression", expect=(403, 404),
        json={**setting, "expected_version": campaign["version"]})
    changed = hub(stack, "admin", "PUT", f"/api/v1/campaigns/{campaign_id}/progression",
                  json={**setting, "expected_version": campaign["version"]}).json()
    assert changed["progression"]["absents_included"] is False, changed
    # Séance suivante : alice et dave seulement.
    third = open_session(stack, "Séance 3", "admin", "alice", "dave")
    before = rows(progression(stack))
    body = {"operation_id": str(uuid4()), "source": "encounter", "creatures": BANDITS, "reason": "Les guetteurs du phare",
            "session_ref": "session/" + third}
    chars(stack, "alice", "POST", campaign_path("/xp-awards"), json=body, expect=(403,))  # XP-5 : pas un joueur
    award = chars(stack, "admin", "POST", campaign_path("/xp-awards"), json=body).json()
    replay = chars(stack, "admin", "POST", campaign_path("/xp-awards"), json=body).json()
    assert replay["id"] == award["id"]
    # XP de la rencontre calculée par le moteur, partagée par les deux présents seulement.
    share = rules(stack, "POST", "/encounter-xp", json={"creatures": BANDITS, "bonus_xp": 0, "recipients": 2}).json()["data"]
    assert (award["total"], award["share"]) == (share["total"], share["share"]) and share["share"] > 0, (award, share)
    assert {r["character_id"] for r in award["recipients"]} == {character_id("alice"), character_id("dave")}
    after = rows(progression(stack))
    assert {user: after[user]["xp"] - before[user]["xp"] for user in after} == \
        {"alice": share["share"], "dave": share["share"], "bob": 0}
    # L'hôte annule (correction) : l'XP est retirée, l'entrée reste au journal, marquée annulée.
    path = campaign_path("/awards/" + award["id"].removeprefix("award/") + "/cancel")
    chars(stack, "dave", "POST", path, json={"operation_id": str(uuid4())}, expect=(403,))
    cancelled = chars(stack, "admin", "POST", path, json={"operation_id": str(uuid4())}).json()
    assert cancelled["status"] == "cancelled", cancelled
    view = progression(stack)
    assert {user: row["xp"] for user, row in rows(view).items()} == {user: before[user]["xp"] for user in before}
    assert [a["status"] for a in view["awards"]][:2] == ["cancelled", "applied"], view["awards"]
    state.update(excluded={"present_share": share["share"], "absent_xp": after["bob"]["xp"] - before["bob"]["xp"]})


# ---------------------------------------------------------------- critère 3 : montée au niveau 4 pas à pas
def test_3_dave_monte_aux_niveaux_2_et_3_avec_l_assistant(stack):
    chars(stack, "alice", "GET", sheet_path("dave", "/level-up/assistant"), expect=(403, 404))  # pas sa fiche
    for level, overrides in ((2, None), (3, {"subclass": {"subclass_ref": "subclass/champion"}})):
        view = finish(stack, "dave", overrides)
        assert (view["from_level"], view["level"]) == (level - 1, level), view
        done = apply(stack, "dave", view["operation_id"])
        assert level_of(stack, "dave") == level, done
    assert rows(progression(stack))["dave"]["pending_level"] == 4


ASI = "feat.increases."  # champs de l'amélioration de caractéristique publiés par le moteur (feat.increases.strength…)


def increases(**by_ability):
    return {ASI + ability: by_ability.get(ability, 0) for ability in
            ("strength", "dexterity", "constitution", "intelligence", "wisdom", "charisma")}


def strength(stack, user):
    return sheet(stack, user)["data"]["progression"]["abilities"]["strength"]


def test_3_au_niveau_4_un_choix_interdit_est_refuse_puis_dave_s_interrompt_et_reprend(stack):
    view = assistant(stack, "dave")
    assert (view["from_level"], view["level"], view["step"]) == (3, 4, "hit_points"), view
    state["gains_4"] = view["gains"]
    view = step(stack, "dave", "hit_points")
    roll = view["hit_points"]
    die = int(str(roll["die"]).removeprefix("d"))  # dé de vie de la classe, publié par le moteur
    assert roll["method"] == "roll" and 1 <= roll["roll"] <= die, roll  # lancé une fois
    while view["step"] != "feat":
        view = step(stack, "dave", view["step"], defaults(view))
    # Interdit : +3 à une seule caractéristique (le moteur n'en permet que +2, ou +1 et +1).
    allowed = defaults(view)
    assert allowed["feat.ref"] == "feat/ability-score-improvement" and ASI + "strength" in allowed, allowed
    refused = step(stack, "dave", "feat", allowed | increases(strength=3), expect=(422,))
    details = refused["error"]["details"]
    assert refused["error"]["code"] == "level_up_refused" and details, refused
    assert all(d["code"] != "unknown_field" and d["field"].startswith("feat") for d in details), details
    state["refused"] = refused["error"]["details"]
    # Interruption : dave ferme l'assistant. Plus tard, il reprend à l'étape du don, avec le même dé de vie.
    time.sleep(1)
    resumed = assistant(stack, "dave")
    assert resumed["step"] == "feat" and resumed["hit_points"]["roll"] == roll["roll"], resumed
    back = chars(stack, "dave", "POST", sheet_path("dave", "/level-up/assistant/back"), params={"lang": "fr"},
                 json={"step": "hit_points"}).json()
    assert back["hit_points"]["roll"] == roll["roll"], back  # revenir ne relance pas
    assert level_of(stack, "dave") == 3  # rien n'est écrit sur la fiche avant la validation
    state["roll_4"] = roll["roll"]


def test_3_dave_valide_une_amelioration_de_caracteristique_et_atteint_le_niveau_4(stack):
    before = strength(stack, "dave")
    view = finish(stack, "dave", {"feat": increases(strength=2)})
    done = apply(stack, "dave", view["operation_id"])
    state["apply_4"] = view["operation_id"]
    after = strength(stack, "dave")
    assert level_of(stack, "dave") == 4, done
    assert after == before + 2, (before, after)
    row = rows(progression(stack))["dave"]
    assert (row["level"], row["can_level_up"]) == (4, False), row
    state["str"] = (before, after)


# ---------------------------------------------------------------- XP-12 : annulation de la montée par le MJ
def test_4_l_hote_annule_la_montee_au_niveau_4_et_dave_la_refait_avec_le_meme_de(stack):
    current = sheet(stack, "dave")
    body = {"operation_id": str(uuid4()), "expected_version": current["version"], "reason": "Mauvais choix de don"}
    chars(stack, "dave", "POST", sheet_path("dave", "/level-up/cancel"), json=body, expect=(403,))
    chars(stack, "admin", "POST", sheet_path("dave", "/level-up/cancel"), json=body)
    assert level_of(stack, "dave") == 3
    row = rows(progression(stack))["dave"]
    assert (row["pending_level"], row["can_level_up"]) == (4, True), row
    replay = apply(stack, "dave", state["apply_4"], expect=(409,))
    assert "level_up_cancelled" in json.dumps(replay), replay
    view = assistant(stack, "dave")
    view = step(stack, "dave", "hit_points") if view["step"] == "hit_points" else view
    assert view["hit_points"]["roll"] == state["roll_4"], view["hit_points"]  # annuler ne relance pas le dé
    view = finish(stack, "dave", {"feat": increases(strength=1, constitution=1)})
    apply(stack, "dave", view["operation_id"])
    assert level_of(stack, "dave") == 4 and strength(stack, "dave") == state["str"][0] + 1
    history = chars(stack, "admin", "GET", sheet_path("dave", "/history")).json()
    assert "level_up_cancel" in json.dumps(history), str(history)[:500]


# ---------------------------------------------------------------- critère 2 : campagne en jalons
def test_5_campagne_en_jalons_le_claude_mj_propose_l_hote_valide_et_tous_peuvent_monter(stack):
    session = new_game(stack, {"mode": "milestones"}, "human")
    claude = state["claude"]
    view = progression(stack)
    assert view["progression"]["mode"] == "milestones" and view["progression"]["absents_included"] is True, view
    proposed = claude.ok("gm_propose_milestone", campaign_ref=state["campaign"], title="Le phare est rallumé",
                         reason="Fin du premier chapitre")
    assert proposed["status"] == "proposed", proposed  # XP-4 : le MJ IA propose, le MJ humain décide
    assert all(row["pending_level"] is None for row in rows(progression(stack)).values())
    assert progression(stack, "alice")["awards"] == []  # la proposition reste réservée au MJ
    decide = campaign_path("/awards/" + proposed["id"].removeprefix("award/") + "/decision")
    chars(stack, "alice", "POST", decide, json={"operation_id": str(uuid4()), "decision": "validate"}, expect=(403,))
    chars(stack, "admin", "POST", decide, json={"operation_id": str(uuid4()), "decision": "validate"})
    after = rows(progression(stack))
    assert {user: (row["pending_level"], row["can_level_up"]) for user, row in after.items()} == \
        {user: (2, True) for user in PLAYERS}, after  # tout le groupe, bob absent compris
    # Un second jalon proposé puis rejeté ne donne rien ; une XP de rencontre est refusée en mode jalons.
    other = claude.ok("gm_propose_milestone", campaign_ref=state["campaign"], title="La cloche sonne")
    chars(stack, "admin", "POST", campaign_path("/awards/" + other["id"].removeprefix("award/") + "/decision"),
          json={"operation_id": str(uuid4()), "decision": "reject"})
    assert {row["pending_level"] for row in rows(progression(stack)).values()} == {2}
    mode = chars(stack, "admin", "POST", campaign_path("/xp-awards"), expect=(409,), json={
        "operation_id": str(uuid4()), "source": "encounter", "creatures": DEFEATED, "reason": "Combat"}).json()
    assert "progression_mode" in json.dumps(mode), mode
    # alice monte au niveau 2 avec l'assistant.
    view = finish(stack, "alice")
    apply(stack, "alice", view["operation_id"])
    assert level_of(stack, "alice") == 2
    statuses = [a["status"] for a in progression(stack)["awards"]]
    assert sorted(statuses) == ["applied", "rejected"], statuses
    state["milestones"] = {"session": session, "statuses": statuses}
    print("\nrecette XP : combat", state["combat"], "; absents exclus", state["excluded"], "; refus", state["refused"],
          "; dé de vie niveau 4", state["roll_4"], "; Force", state["str"], "; jalons", state["milestones"])
