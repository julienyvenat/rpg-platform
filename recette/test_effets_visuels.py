"""Recette des effets visuels de combat (CDC « Effets visuels de combat » v1.0, lot 6, §13 et §14 critères 1 à 5).

Une partie de « Le Phare des Brumes » au MJ IA, sur la vraie pile (support/stack.py) : seuls le modèle (fournisseur
factice réactif, quelques réponses écrites d'avance) et les octets des médias sont factices. L'hôte `admin` mène,
`alice` et `dave` jouent. Quatre écrans écoutent la table : alice, dave, l'hôte (vue MJ) et la télé (vue du groupe).
Les tests se suivent : chacun reprend l'état laissé par le précédent.

1. Combat complet (critère 1) : un tour du MJ IA (son arbitre résout « mains brûlantes » par les règles de la table)
   puis les actions de l'hôte font jouer huit des dix familles d'EV-3, après la résolution, dans le style de l'univers,
   sans que personne ne le demande (rayon et aura : tests de rpg-table, les personnages prêts n'ont ni sort en ligne ni
   émanation).
2. Ennemi caché (critère 2, tests par rôle) : un guetteur caché tire sur alice ; joueurs et télé voient le coup et
   l'impact, jamais le carreau ni le tireur ; le MJ voit tout.
3. Jet caché (critère 2, EV-12, tests par rôle) : jet secret du MJ IA, jet demandé à alice contre une difficulté
   cachée, résolution secrète de l'hôte : aucun effet hors du MJ.
4. Tour jamais bloqué (critère 3, §7) : codex arrêté, puis figé (lent), effets coupés par l'hôte : la résolution répond,
   le tour continue.
5. Licence (critère 4) : fichier de licence JB2A servi à côté des clips.
6. Navigateur (§13, critère 3) : télé appairée 1920 × 1080, téléphone 390 × 844 tactile et PC lent (2 cœurs) ; niveau
   d'effets de chaque appareil, clips JB2A sur la télé seulement, crédit JB2A sous la carte de la télé, images par
   seconde de la page mesurées et imprimées.
"""
import json
import os
import signal
import threading
import time
from uuid import uuid4

import httpx
import pytest

from support.screen import Listener
from support.stack import ROOT, Stack, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, SLUG, UNIVERSE

PASSWORD = "A-private-long-password"  # comptes de la pile (support/hub.py, qu'on n'importe pas : il lance le hub)
BANDITS = {"noroit": ("npc/naufrageur-du-noroit", "Naufrageur du Noroît", 4, 4, "public"),
           "recifs": ("npc/naufrageur-des-recifs", "Naufrageur des récifs", 4, 6, "public"),
           # L'ennemi caché : un guetteur posté dans les rochers, pion réservé au MJ.
           "guetteur": ("npc/guetteur-des-rochers", "Guetteur des rochers", 9, 5, "gm")}
SCREENS = ("alice", "dave", "admin", "tv")  # deux joueurs, l'hôte (vue MJ), la télé (vue du groupe, compte de l'hôte)
# La CA d'un personnage n'est pas dans son contexte de règles (rpg-characters : l'adaptateur « progression » ne la
# calcule pas, `armor_class_requires_choose_one_formula`) : une recette ou des dégâts avec jet d'attaque contre lui sont
# renvoyés au MJ. Un tireur sur un personnage passe donc par un jet d'attaque (`attack_roll`) où l'hôte donne la CA,
# puis par les dégâts qu'il décide, comme le ferait un MJ humain.
PC_AC = 13
CROSSBOW = "Arbalète légère"  # arme décrite par l'hôte : son effet est choisi dans le Studio du codex (EV-9)
FAMILIES = {"projectile", "impact", "zone_burst", "healing", "condition", "critical", "miss", "death"}
state = {}


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    value = Stack(tmp_path_factory.mktemp("effets-visuels"), DATA["sounds"]).start()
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


def token(name):
    """Identifiant du pion d'un joueur (`alice`, `dave`) ou d'un naufrageur (`noroit`, `recifs`, `guetteur`)."""
    ref = state["characters"][name] if name in state["characters"] else "codex:" + BANDITS[name][0]
    return state["tokens"][ref]


def resolve(stack, action, d20=15, **extra):
    """L'hôte résout une action par les règles, dés saisis à la main : `d20` sur chaque d20, la moyenne haute ailleurs.
    Rend la réponse finale de la table (`resolution_id`) et la durée de chaque appel (le tour n'attend jamais l'effet)."""
    rolls, took = [], []
    for _ in range(6):
        begin = time.monotonic()
        answer = write(stack, "POST", "/resolve", {"action": action, "lang": "fr", "dice": "manual", "rolls": rolls,
                                                    **extra})
        took.append(time.monotonic() - begin)
        wanted = [r for place in (answer, answer.get("rules") or {}, answer.get("result") or {})
                  if place.get("outcome") == "roll_required" for r in place.get("rolls") or []]
        wanted = [r for r in wanted if r["id"] not in {x["id"] for x in rolls}]
        if not wanted:
            assert answer.get("outcome") == "effects", json.dumps(answer)[:800]
            return answer, took
        for item in wanted:
            spec = item.get("dice") or {}
            faces = int(spec.get("faces") or 20)
            rolls.append({"id": item["id"], "dice": [d20 if faces == 20 else faces // 2 + 1] * int(spec.get("count") or 1)})
    pytest.fail("dés toujours demandés")


def fx_of(screen, mark=0, resolution=None):
    """Les `fx.played` reçus par un écran depuis `mark` (d'une résolution, au besoin)."""
    return [event for _, event in screen.since(mark, "fx.played")
            if resolution is None or event["payload"]["resolution_id"] == resolution]


def played(screen, mark, resolution, timeout=15.0):
    _, event = screen.wait(mark, "fx.played", timeout=timeout,
                           where=lambda event: event["payload"]["resolution_id"] == resolution)
    return event


def families(event):
    return [cue["family"] for cue in event["payload"]["cues"]]


def after_resolution(screen, mark, resolution):
    """EV-6 : `fx.played` arrive après `rules.resolved` de la même résolution, sur cet écran."""
    kinds = [(event["type"], json.dumps(event)) for _, event in screen.since(mark)]
    done = next(i for i, (kind, text) in enumerate(kinds) if kind == "rules.resolved" and resolution in text)
    shown = next(i for i, (kind, text) in enumerate(kinds) if kind == "fx.played" and resolution in text)
    assert done < shown, [kind for kind, _ in kinds]


def quiet(screens, mark, resolution, seconds=2.5):
    """Ces écrans ne reçoivent aucun effet de cette résolution (le plan part au plus 2 s après elle)."""
    time.sleep(seconds)
    for name in screens:
        assert not fx_of(state["screens"][name], mark[name], resolution), name


def marks():
    return {name: screen.mark() for name, screen in state["screens"].items()}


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


# ---------------------------------------------------------------- mise en place
def test_0_partie_au_mj_ia_dans_le_style_de_l_univers(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        codex(stack, "POST", "/entities", json={"universe_id": UNIVERSE, "visibility": "gm", **{"data": {}, **entity}})
    for npc, name, *_ in BANDITS.values():  # bandits du SRD, un pion de combat chacun
        codex(stack, "POST", "/entities", json={
            "universe_id": UNIVERSE, "id": npc, "type": "npc", "visibility": "gm", "name": {"fr": name, "en": None},
            "data": {"stat_block": {"base": {"ref": "rules:monster/bandit", "edition_id": EDITION}}}})
    # Partie « effets » de la direction artistique de l'univers (EV-10) : brumes et fumées des récifs.
    style = codex(stack, "PUT", "/visual-effects/style", json={
        "description": {"fr": "Brume, fumée et cendres des récifs"}, "render": "auto", "colors": {}}).json()
    assert style["applied"] == "smoky", style
    # Le carreau d'arbalète vole jusqu'à sa cible : effet choisi dans le Studio pour l'arme décrite par son libellé.
    codex(stack, "PUT", "/visual-effects/associations", json={
        "element": {"kind": "action", "label": CROSSBOW}, "effect": "projectile", "theme": "physical", "size": "medium",
        "color": None})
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
    # L'embuscade : deux naufrageurs sur la grève, un guetteur caché dans les rochers.
    write(stack, "PATCH", "/map", {"map": {"width": 16, "height": 10}})
    for index, user in enumerate(("alice", "dave")):
        write(stack, "POST", "/tokens", {"source_ref": state["characters"][user], "name": {"fr": user}, "x": 2,
                                         "y": 4 + 2 * index, "visibility": "public"})
    for npc, name, x, y, visibility in BANDITS.values():
        write(stack, "POST", "/tokens", {"source_ref": "codex:" + npc, "name": {"fr": name}, "x": x, "y": y,
                                         "visibility": visibility})
    state["tokens"] = {t["source_ref"]: t["id"] for t in table(stack, "admin", "GET", "/state").json()["tokens"]}
    write(stack, "POST", "/mode", {"mode": "combat"})  # la télé montre la carte en mode combat
    write(stack, "POST", "/combat/start", {"token_ids": list(state["tokens"].values())})
    assert table(stack, "admin", "GET", "/state").json()["effects"] == {"enabled": True, "reduced": False}
    state["seen"] = {name: set() for name in SCREENS}


# ---------------------------------------------------------------- critère 1 : combat complet
def test_1_le_sort_resolu_par_le_mj_ia_joue_son_effet_sans_que_personne_le_demande(stack):
    """EV-5 : le MJ IA ne commande aucun effet ; son arbitre résout l'action par les règles de la table, et l'effet suit."""
    mark = marks()
    gm_script(stack, "router", {"intent": "action", "summary": "lance mains brûlantes", "target": "naufrageur",
                                "action_type": "cast"})
    # Le cône part du bord droit de la case d'alice (2, 4), vers l'est : il prend le naufrageur du Noroît (4, 4).
    gm_script(stack, "arbiter",
              {"tool_calls": [{"tool": "resolve_rules", "arguments": {"action": {
                  "kind": "cast_spell", "spell": "burning-hands", "user": token("alice"), "slot_level": 1,
                  "area": {"origin": {"x": 3, "y": 4.5}, "direction": {"x": 1, "y": 0}}}}}]},
              {"action_type": "cast", "mechanical": True, "success": True, "summary": "Mains brûlantes sur le naufrageur",
               "roll_ids": [], "rule_refs": ["rules:spell/burning-hands"], "refusal": None, "starts_combat": False,
               "combatants": [], "effects": []})
    gm_script(stack, "narrator", "Un éventail de flammes jaillit des mains du magicien et lèche le naufrageur.")
    act(stack, "Je lance mains brûlantes sur le Naufrageur du Noroît.")
    resolved = next(event for _, event in state["screens"]["admin"].since(mark["admin"], "rules.resolved"))
    resolution = resolved["payload"]["resolution_id"]
    for name in SCREENS:
        event = played(state["screens"][name], mark[name], resolution)
        after_resolution(state["screens"][name], mark[name], resolution)
        shown = families(event)
        assert shown[0] == "zone_burst" and "impact" in shown, shown
        fire = [cue for cue in event["payload"]["cues"] if cue["family"] == "zone_burst"]
        # Dans le style de l'univers (EV-10) : rendu fumeux, thème du feu teinté par le codex.
        assert fire[0]["theme"] == "fire" and fire[0]["style"] == "smoky", fire
        state["seen"][name] |= set(shown)


def shot(source, target):
    """Jet d'attaque à l'arbalète contre la CA donnée par l'hôte (voir PC_AC)."""
    return {"kind": "attack_roll", "label": CROSSBOW, "rollers": [{"creature": source, "modifier": 3}], "target": target,
            "ac": PC_AC}


def test_1_chaque_famille_du_combat_se_joue_apres_sa_resolution(stack):
    alice, dave, noroit, recifs = token("alice"), token("dave"), token("noroit"), token("recifs")
    blow = {"kind": "damage", "check": {"test": "attack_roll", "bonus": 5},
            "damage": [{"dice": "1d8", "bonus": 3, "damage_type": "slashing"}]}
    actions = [
        ("coup critique de dave", {**blow, "user": dave, "targets": [recifs]}, 20),
        ("coup manqué d'alice", {**blow, "user": alice, "targets": [recifs]}, 1),
        ("carreau du naufrageur des récifs sur dave", shot(recifs, dave), 14),
        ("dave achève le naufrageur du Noroît", {**blow, "user": dave, "targets": [noroit],
                                                 "damage": [{"dice": "1d8", "bonus": 40, "damage_type": "slashing"}]}, 18),
        ("potion bue par dave", {"kind": "healing", "user": dave, "targets": [dave],
                                 "healing": [{"dice": "2d4", "bonus": 2}]}, 10),
        ("naufrageur des récifs à terre", {"kind": "apply_condition", "target": recifs,
                                           "condition": "condition/prone", "source": dave}, 10),
    ]
    timings = {}
    for label, action, d20 in actions:
        mark = marks()
        answer, took = resolve(stack, action, d20=d20)
        resolution = answer["resolution_id"]
        for name in SCREENS:
            event = played(state["screens"][name], mark[name], resolution)
            after_resolution(state["screens"][name], mark[name], resolution)
            cues = event["payload"]["cues"]
            # §7 : 2 s au plus par effet, et pour toute la séquence d'une résolution.
            assert cues and max(cue["start_ms"] + cue["duration_ms"] for cue in cues) <= 2000, cues
            assert all(cue.get("style") in ("smoky", None) for cue in cues), cues
            state["seen"][name] |= set(families(event))
        timings[label] = round(max(took), 3)
    for name in SCREENS:
        assert FAMILIES <= state["seen"][name], (name, sorted(FAMILIES - state["seen"][name]))
    state["resolve_s"] = timings


# ---------------------------------------------------------------- critère 2 : ennemi caché (par rôle)
def test_2_l_ennemi_cache_ne_se_trahit_pas_par_ses_effets(stack):
    guetteur, alice = token("guetteur"), token("alice")
    mark = marks()
    answer, _ = resolve(stack, shot(guetteur, alice), d20=20)  # coup critique du guetteur caché
    resolution = answer["resolution_id"]
    full = played(state["screens"]["admin"], mark["admin"], resolution)
    assert families(full) == ["projectile", "critical"] and full["payload"]["cues"][0]["source"] == guetteur, full
    for name in ("alice", "dave", "tv"):  # le coup sur alice, sans le carreau ni son tireur
        event = played(state["screens"][name], mark[name], resolution)
        assert families(event) == ["critical"] and guetteur not in json.dumps(event), event
    # Les dégâts décidés par l'hôte : l'impact sur alice, partout ; le tireur n'est nommé qu'au MJ.
    mark = marks()
    answer, _ = resolve(stack, {"kind": "damage", "label": CROSSBOW, "user": guetteur, "targets": [alice],
                                "damage": [{"dice": None, "bonus": 2, "damage_type": "piercing"}]})
    for name in SCREENS:
        event = played(state["screens"][name], mark[name], answer["resolution_id"])
        assert families(event) == ["impact"] and event["payload"]["cues"][0]["target"] == alice, event
    # Le guetteur blessé à son tour : seul le MJ en voit l'effet.
    mark = marks()
    answer, _ = resolve(stack, {"kind": "damage", "user": token("dave"), "targets": [guetteur],
                                "damage": [{"dice": None, "bonus": 2, "damage_type": "piercing"}]})
    played(state["screens"]["admin"], mark["admin"], answer["resolution_id"])
    quiet(("alice", "dave", "tv"), mark, answer["resolution_id"])


# ---------------------------------------------------------------- critère 2 : jets cachés (EV-12, par rôle)
def test_2_un_jet_cache_ne_produit_aucun_effet_hors_du_mj(stack):
    """Sur une table au MJ IA, les jets cachés sont ceux du MJ IA (outil `hidden_roll`) : l'hôte ne peut que les révéler."""
    mark = marks()
    section = "playing-the-game/d20-tests/ability-checks"  # le MJ IA cite la règle qui fixe la difficulté
    gm_script(stack, "router", {"intent": "action", "summary": "scrute les rochers", "target": "rochers",
                                "action_type": "skill_check"})
    gm_script(stack, "arbiter", {"tool_calls": [
        {"tool": "get_section", "arguments": {"section_id": section}},
        {"tool": "hidden_roll", "arguments": {"kind": "secret", "expression": "1d20+3", "difficulty": 14,
                                              "label": "Discrétion", "reason": "le guetteur se cache",
                                              "rule_ref": "rules:section/" + section}},
        {"tool": "hidden_roll", "arguments": {"kind": "requested", "expression": "1d20+2", "difficulty": 15,
                                              "label": "Perception", "reason": "repérer le guetteur",
                                              "character_id": state["characters"]["alice"].rsplit("/", 1)[1],
                                              "rule_ref": "rules:section/" + section}}]},
        {"action_type": "skill_check", "mechanical": True, "success": True, "summary": "Jets cachés", "roll_ids": [],
         "rule_refs": ["rules:section/" + section], "refusal": None, "starts_combat": False, "combatants": [],
         "effects": []})
    act(stack, "Je scrute les rochers à la recherche d'un tireur.")
    rolls = {item["kind"]: item for item in table(stack, "admin", "GET", "/hidden-rolls").json()["items"]}
    assert set(rolls) == {"secret", "requested"}, rolls
    rolled = table(stack, "alice", "POST", f"/hidden-rolls/{rolls['requested']['hidden_roll_id'].removeprefix('hidden-roll/')}"
                   "/roll", json={"operation_id": str(uuid4())}).json()
    assert rolled["status"] == "rolled", rolled
    time.sleep(2.5)
    # Les jets ont bien eu lieu à la table (le MJ les suit, le dé d'alice est tombé) ; aucun ne résout d'action.
    seen = [event["type"] for _, event in state["screens"]["admin"].since(mark["admin"])]
    assert "hidden_roll.updated" in seen and "roll.result" in seen and "rules.resolved" not in seen, seen
    for name in SCREENS:  # aucun effet, pour personne
        assert not fx_of(state["screens"][name], mark[name]), name
    # Résolution secrète de l'hôte : coup critique du naufrageur des récifs sur dave, plan réservé au MJ.
    mark = marks()
    answer, _ = resolve(stack, shot(token("recifs"), token("dave")), d20=20, visibility="gm")
    full = played(state["screens"]["admin"], mark["admin"], answer["resolution_id"])
    assert full["visibility"] == "gm" and families(full) == ["projectile", "critical"], full
    quiet(("alice", "dave", "tv"), mark, answer["resolution_id"])


def test_2_aucun_ecran_hors_mj_n_a_jamais_nomme_l_ennemi_cache(stack):
    guetteur = token("guetteur")
    for name in ("alice", "dave", "tv"):
        for _, event in state["screens"][name].events:
            assert guetteur not in json.dumps(event), (name, event["type"])


# ---------------------------------------------------------------- critère 3 : tour jamais bloqué (§7)
def test_3_codex_arrete_l_effet_generique_part_et_le_tour_continue(stack):
    stack.kill("codex")
    try:
        mark = marks()
        begin = time.monotonic()
        answer, took = resolve(stack, {"kind": "healing", "user": token("alice"), "targets": [token("dave")],
                                       "healing": [{"dice": None, "bonus": 3}]})
        event = played(state["screens"]["alice"], mark["alice"], answer["resolution_id"])
        waited = time.monotonic() - begin
        # Sans association du codex, l'effet générique de la famille : ni thème teinté ni style de l'univers.
        assert families(event) == ["healing"] and event["payload"]["cues"][0]["style"] is None, event
        assert max(took) < 2.0 and waited < 3.0, (took, waited)  # codex injoignable : refus immédiat
        assert "fx.codex_unavailable" in stack.log_tail("table", 2_000_000)
    finally:
        stack.restart("codex")
    state["codex_down_s"] = round(waited, 2)


def test_3_codex_fige_l_effet_attend_2_s_au_plus(stack):
    """Codex lent (processus figé) : la table attend son association 2 s au plus, puis joue l'effet générique."""
    codex_group = os.getpgid(stack.procs["codex"].pid)
    os.killpg(codex_group, signal.SIGSTOP)
    try:
        mark = marks()
        answer, took = resolve(stack, {"kind": "healing", "user": token("dave"), "targets": [token("alice")],
                                       "healing": [{"dice": None, "bonus": 2}]})
        answered = time.monotonic()
        event = played(state["screens"]["alice"], mark["alice"], answer["resolution_id"])
        late = time.monotonic() - answered
    finally:
        os.killpg(codex_group, signal.SIGCONT)
    assert families(event) == ["healing"] and event["payload"]["cues"][0]["style"] is None, event
    # L'effet part au plus 2 s après la résolution (délai de la table), plus la livraison. La résolution, elle, relit au
    # codex le profil des PNJ de la carte (hors de ce CDC) : elle a attendu son propre délai, noté au rapport.
    assert late < 3.0, (took, late)
    state["codex_slow_s"] = (round(max(took), 1), round(late, 2))


def test_3_effets_coupes_par_l_hote_le_tour_du_mj_ia_continue(stack):
    write(stack, "PATCH", "/effects", {"enabled": False})
    try:
        mark = marks()
        gm_script(stack, "router", {"intent": "action", "summary": "frappe du bouclier", "target": "naufrageur",
                                    "action_type": "attack"})
        gm_script(stack, "arbiter",
                  {"tool_calls": [{"tool": "resolve_rules", "arguments": {"action": {
                      "kind": "damage", "user": token("dave"), "targets": [token("recifs")],
                      "damage": [{"dice": None, "bonus": 2, "damage_type": "bludgeoning"}]}}}]},
                  {"action_type": "attack", "mechanical": True, "success": True, "summary": "Coup de bouclier",
                   "roll_ids": [], "rule_refs": [], "refusal": None, "starts_combat": False, "combatants": [],
                   "effects": []})
        act(stack, "Je frappe le naufrageur des récifs avec mon bouclier.", user="dave")
        resolved = [e for _, e in state["screens"]["admin"].since(mark["admin"], "rules.resolved")]
        assert resolved, "résolution attendue"
        time.sleep(2.5)
        for name in SCREENS:
            assert not fx_of(state["screens"][name], mark[name]), name
    finally:
        write(stack, "PATCH", "/effects", {"enabled": True})


# ---------------------------------------------------------------- critère 4 : licence
def test_4_la_licence_jb2a_est_servie_avec_les_clips(stack):
    text = httpx.get(stack.urls["table"] + "/static/fx/jb2a/LICENSE-JB2A.txt", timeout=10, trust_env=False).text
    assert "JB2A" in text and "CC BY-NC-SA 4.0" in text
    assert (ROOT / "rpg-table" / "docs" / "visual-effects-assets.md").is_file()


# ---------------------------------------------------------------- §13 : télé, téléphone, appareil lent
COUNT_FRAMES = """() => { window.__frames = []; const tick = t => { window.__frames.push(t); requestAnimationFrame(tick); };
  requestAnimationFrame(tick); }"""
FPS = """([from, to]) => { const f = window.__frames.filter(t => t >= from && t <= to);
  return f.length > 1 ? Math.round((f.length - 1) * 1000 / (f[f.length - 1] - f[0])) : null; }"""
TIER = "async () => { const fx = await import('/static/play/effects.js'); return [fx.deviceTier(), fx.targetFps()]; }"
DEVICES = {
    "tv": ({"viewport": {"width": 1920, "height": 1080}}, None, ("full", 60)),
    "phone": ({"viewport": {"width": 390, "height": 844}, "device_scale_factor": 3, "is_mobile": True, "has_touch": True},
              None, ("lite", 30)),
    # PC lent : deux cœurs (§7, effets allégés).
    "slow": ({"viewport": {"width": 1280, "height": 800}},
             "Object.defineProperty(navigator, 'hardwareConcurrency', {get: () => 2})", ("lite", 60)),
}


def burst(stack, count=10, pause=0.6):
    """Huit secondes de combat chargé, sans dés (aucun plateau de dés à attendre) : impact, mort, soin, état."""
    alice, dave, recifs = token("alice"), token("dave"), token("recifs")
    actions = [{"kind": "damage", "user": dave, "targets": [recifs, alice],
                "damage": [{"dice": None, "bonus": 1, "damage_type": "fire"}]},
               {"kind": "healing", "user": dave, "targets": [alice, dave], "healing": [{"dice": None, "bonus": 1}]}]
    for index in range(count):
        resolve(stack, actions[index % 2])
        time.sleep(pause)


def open_screen(browser, stack, device):
    context_options, script, _ = DEVICES[device]
    context = browser.new_context(locale="fr-FR", **context_options)
    if script:
        context.add_init_script(script)
    page = context.new_page()
    clips, errors = [], []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda request: clips.append(request.url) if "/static/fx/jb2a/" in request.url else None)
    if device == "tv":  # la télé du salon (P-5) : elle affiche son code, l'hôte la rattache depuis le hub
        page.goto(stack.urls["table"] + "/tv")
        code = page.locator(".tv-code").text_content(timeout=30000).strip()
        hub(stack, "admin", "POST", f"/api/v1/games/{state['session']}/tv", json={"code": code})
    else:
        user = "alice" if device == "phone" else "dave"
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
        # L'écran du joueur montre ses actions ; sa carte s'ouvre à la demande (vue du groupe, vision de son personnage).
        page.get_by_role("button", name="Voir la carte").first.click(timeout=30000)
    page.locator("rpg-battlemap").first.wait_for(timeout=30000)
    return context, page, clips, errors


def test_5_appareils_niveau_d_effets_et_images_par_seconde(stack):
    sync_api = pytest.importorskip("playwright.sync_api")
    if not (ROOT / "rpg-hub" / "frontend" / "dist" / "index.html").exists():
        pytest.skip("pages du hub non construites (rpg-hub/frontend : npm run build)")
    measures = {}
    with sync_api.sync_playwright() as p:
        browser = p.chromium.launch(headless=True, chromium_sandbox=False)
        try:
            for device in DEVICES:  # un écran à la fois : le NAS n'a que 4 cœurs, sans GPU
                context, page, clips, errors = open_screen(browser, stack, device)
                tier = page.evaluate(TIER)
                page.evaluate(COUNT_FRAMES)
                start = page.evaluate("performance.now()")
                burst(stack)
                fought = page.evaluate("performance.now()")
                page.wait_for_timeout(2500)  # le dernier effet se termine
                end = page.evaluate("performance.now()")
                layer = page.evaluate("""() => [...document.querySelectorAll('rpg-battlemap')].some(map =>
                    map.shadowRoot && map.shadowRoot.querySelector('canvas.fx-layer'))""")
                fps = page.evaluate(FPS, [start, end])
                late = page.evaluate(FPS, [fought - 3000, fought])  # fin du combat, le moteur s'est réglé
                measures[device] = {"niveau": tier[0], "cible": tier[1], "i/s": fps, "i/s fin": late,
                                    "clips": len(clips)}
                assert tuple(tier) == DEVICES[device][2], (device, tier)
                assert layer, f"{device} : aucun calque d'effets sur la carte"
                # Clips JB2A sur la télé et le PC seulement ; téléphone et appareil lent : particules seules.
                assert (len(clips) > 0) == (tier[0] == "full"), (device, clips[:3])
                assert not errors, errors
                if device == "tv":  # crédit de la licence sous la carte (CC BY-NC-SA 4.0, attribution)
                    page.get_by_text("JB2A").first.wait_for(timeout=5000)
                # §7 : 60 i/s sur télé et PC, 30 sur téléphone. Sans GPU (NAS, CI), le moteur s'allège de lui-même ;
                # le seuil est celui du test de la table (75 % de la cible), la mesure sur la vraie télé est manuelle.
                assert late is not None and late >= 0.75 * tier[1], measures[device]
                context.close()
        finally:
            browser.close()
    print("\nrecette effets visuels : images par seconde de la page", json.dumps(measures, ensure_ascii=False),
          "; résolutions (s)", state.get("resolve_s"), "; codex arrêté, effet en", state.get("codex_down_s"),
          "s ; codex figé (résolution, effet après elle, en s)", state.get("codex_slow_s"))
    state["measures"] = measures
