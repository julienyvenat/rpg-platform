"""Recette du pupitre d'ambiance (CDC « Pupitre d'ambiance » v1.0, lot 5, parcours §5, tests §13, critères §14).

Deux parties de « Le Phare des Brumes » sur la vraie pile (support/stack.py), avec la VRAIE bibliothèque libre de
rpg-media (lot 0 : fichiers MP3 téléchargés et vérifiés par sha256, droits vérifiés), jouée par un vrai Chromium : seuls
le modèle (fournisseur factice réactif, quelques réponses écrites d'avance) et les voix (tonalité `fake-speech` de
rpg-media) sont factices. Ni Home Assistant, ni Music Assistant, ni Deezer : la pile n'en configure aucun.

Partie au MJ IA (hôte `admin`, joueurs `alice` et `dave`) : la télé du salon (appairée, 1920 × 1080, son activé) et le
téléphone d'alice, joueuse à distance (390 × 844, « Ambiance sur cet appareil »), jouent l'ambiance en même temps.
1. Démarrage en narration : la musique calme de la bibliothèque entre en fondu, dans le style par défaut, sur les deux
   écrans (critère 1, PA-1, PA-3, PA-4, PA-10, PA-13).
2. Le narrateur du MJ IA parle : sur la télé, la musique baisse en moins de 200 ms puis remonte (critère 2, PA-7).
3. Passage en combat : la musique de combat prend le relais en fondu en moins de 2 s, télé et écran distant à quelques
   centaines de ms l'un de l'autre ; fin du combat : retour à l'exploration (PA-1, PA-3, §7).
4. alice baisse sa musique : seul son appareil change, ni la télé ni l'état de la table (PA-5, PA-6).
5. Le MJ IA choisit l'ambiance de la scène (PA-2) ; verrouillée par l'hôte, il ne la change plus ; un joueur ne
   pilote rien (tests par rôle).

Partie au MJ humain (`admin` mène à la tablette, `alice` joue) : l'hôte n'a que la bibliothèque libre pour source
(Deezer refusé) ; le MJ choisit « Taverne animée » au pupitre, déclenche un bruitage, règle les curseurs de la télé et
verrouille : ni le mode, ni le début ou la fin d'un combat ne changent plus l'ambiance ; le MJ IA ne fait que suggérer
(critère 3, PA-8, PA-9, PA-12, tests par rôle). Un soin résolu par les règles joue son bruitage sur la télé (§5.3).

Les tests se suivent : chacun reprend l'état laissé par le précédent. Mesures imprimées en fin de recette.
"""
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from uuid import uuid4

import pytest

from support.stack import ROOT, Stack, missing_reason
from test_phare_des_brumes import DATA, EDITION, SCENARIO, UNIVERSE

PASSWORD = "A-private-long-password"  # comptes de la pile (support/hub.py, qu'on n'importe pas : il lance le hub)
MANIFEST = ROOT / "rpg-media" / "rpg_media" / "library" / "library.json"
FADE_S = 3  # fondu croisé du mixeur de la table (mixer.ts)
# Sur chaque page : quand la musique du mixeur change (horloge commune aux deux pages, `Date.now()`), quand la musique
# a fini de baisser sous une voix, combien de temps le gain d'une musique met à monter de 5 % à 95 % (fondu), et
# jusqu'où chaque fichier audio a réellement été lu (décodé et joué).
WATCH = """
window.__log = []; window.__ducks = []; window.__media = {}; window.__fades = {};
const play = HTMLMediaElement.prototype.play;
HTMLMediaElement.prototype.play = function () {
  if (!this.__watched) {
    this.__watched = true;
    const seen = () => {
      const src = this.currentSrc || this.src;
      if (src && !src.startsWith('data:')) window.__media[src] = Math.max(window.__media[src] || 0, this.currentTime);
    };
    this.addEventListener('timeupdate', seen);
    this.addEventListener('ended', seen);  // une phrase courte peut finir avant le premier `timeupdate`
  }
  return play.call(this);
};
window.__api = {busy: 0, idle_since: performance.now()};  // appels `/api/` en cours, pour mesurer sur une table au repos
const fetch_ = window.fetch;
window.fetch = function (input, init) {
  if (!String(input && input.url || input).includes('/api/')) return fetch_.call(this, input, init);
  window.__api.busy += 1;
  const done = () => { window.__api.busy -= 1; if (!window.__api.busy) window.__api.idle_since = performance.now(); };
  return fetch_.call(this, input, init).finally(done);
};
let started = 0, reached = false;
setInterval(() => {
  const probe = window.rpgAmbiance && window.rpgAmbiance.probe();
  if (!probe) return;
  const last = window.__log[window.__log.length - 1];
  if (!last || last.music !== probe.music) {
    window.__log.push({at: Date.now(), music: probe.music});
    if (probe.music) window.__fades[probe.music] = {};
  }
  const fade = probe.music && window.__fades[probe.music], gain = probe.gains.track;
  if (fade && gain !== null) {
    if (!fade.rise && gain > 0.05) fade.rise = performance.now();
    if (!fade.full && gain > 0.95) fade.full = performance.now();
  }
  if (probe.ducking.started !== started) { started = probe.ducking.started; reached = false; }
  if (started && !reached && probe.gains.duck !== null && probe.gains.duck < 0.3) {
    reached = true;
    window.__ducks.push({after_ms: performance.now() - started});
  }
}, 5);
"""
state = {}


def library_dir():
    """La bibliothèque libre telle que l'image de rpg-media l'embarque (Dockerfile, étape `library`) : chaque fichier
    du manifeste, vérifié par sha256 ; un fichier déjà conforme n'est pas retéléchargé."""
    target = Path(os.environ.get("RECETTE_LIBRARY_DIR") or Path.home() / ".cache" / "rpg-recette" / "library")
    run = subprocess.run([sys.executable, str(MANIFEST.parent / "fetch.py"), str(MANIFEST), str(target)],
                         capture_output=True, text=True, timeout=900)
    if run.returncode != 0:
        pytest.skip("bibliothèque libre de rpg-media indisponible (téléchargement vérifié impossible) : "
                    + (run.stdout + run.stderr)[-300:])
    return target


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    reason = missing_reason()
    if reason:
        pytest.skip(reason)
    if not (ROOT / "rpg-hub" / "frontend" / "dist" / "index.html").exists():
        pytest.skip("pages du hub non construites (rpg-hub/frontend : npm run build)")
    sync_api = pytest.importorskip("playwright.sync_api")
    library = library_dir()
    value = Stack(tmp_path_factory.mktemp("pupitre"), DATA["sounds"],
                  # Voix en direct de la télé : la tonalité `fake-speech` de rpg-media au lieu de Piper (production).
                  env={"media": {"MEDIA_LIBRARY_DIR": str(library), "MEDIA_LIVE_SPEECH_PROVIDER": "fake-speech"}}).start()
    driver = sync_api.sync_playwright().start()
    try:
        state["browser"] = driver.chromium.launch(headless=True, chromium_sandbox=False)
        yield value
    finally:
        state["stop"] = True
        if state.get("browser"):
            state["browser"].close()
        driver.stop()
        value.stop()
        print("\nrecette pupitre d'ambiance :", json.dumps(state.get("measures"), ensure_ascii=False))


# ---------------------------------------------------------------- appels
def hub(stack, user, method, path, **kw):
    return stack.api("hub", method, path, stack.user_token(user, "hub"), **kw)


def table(stack, user, method, path, game="ia", **kw):
    return stack.api("table", method, f"/api/v1/sessions/{state[game]['session']}{path}", stack.user_token(user, "table"),
                     **kw)


def write(stack, method, path, body, user="admin", game="ia", **kw):
    """Commande versionnée de l'hôte ou du MJ, à la version courante de l'état."""
    version = table(stack, user, "GET", "/state", game).json()["version"]
    return table(stack, user, method, path, game, json={"operation_id": str(uuid4()), "expected_version": version,
                                                         **body}, **kw)


def ambiance(stack, game="ia", user="admin"):
    return table(stack, user, "GET", "/state", game).json()["ambiance"]


def gm_script(stack, role, *items):
    stack.command("gm-agents", op="script", role=role, items=list(items))


def act(stack, text, user="alice"):
    """Action d'un joueur de la partie au MJ IA ; rend l'action une fois le tour du MJ IA terminé."""
    action = table(stack, user, "POST", "/actions", json={
        "operation_id": str(uuid4()), "character_ref": state["ia"]["characters"][user], "text": text, "lang": "fr"},
        expect=(202,)).json()
    end = time.monotonic() + 120
    while time.monotonic() < end:
        value = table(stack, user, "GET", "/actions/" + action["action_id"].removeprefix("action/")).json()
        if value["status"] in ("completed", "failed", "cancelled", "uncertain"):
            assert value["status"] == "completed", value
            return value
        time.sleep(0.1)
    pytest.fail("tour du MJ IA inachevé")


def present(stack, game, players):
    """Écrans ouverts : présence renouvelée au hub (un membre non vu depuis 90 s quitte la table)."""
    while not state.get("stop"):
        for user in players:
            hub(stack, user, "PUT", f"/api/v1/sessions/{state[game]['session']}/presence",
                json={"character_ref": state[game]["characters"][user]}, expect=None)
        hub(stack, "admin", "PUT", f"/api/v1/sessions/{state[game]['session']}/presence", json={}, expect=None)
        for _ in range(30):
            if state.get("stop"):
                return
            time.sleep(1)


def new_game(stack, key, gm_type, players):
    lobby = hub(stack, "admin", "POST", "/api/v1/games", json={
        "universe_ref": "codex:" + UNIVERSE, "edition_id": EDITION, "gm_type": gm_type,
        "expected_players": len(players), "scenario": {"id": "codex:" + SCENARIO, "name": "Le Phare des Brumes"},
        "lang": "fr"}).json()
    game = state[key] = {"session": lobby["session_id"].removeprefix("session/"), "characters": {}}
    stack.refresh_membership_tokens()
    for user, pregen in players.items():
        hub(stack, user, "POST", "/api/v1/join", json={"token": lobby["join_url"].rsplit("/", 1)[1]})
        game["characters"][user] = hub(stack, user, "PUT", f"/api/v1/games/{game['session']}/seat",
                                       json={"pregen": pregen}).json()["character_ref"]
    started = hub(stack, "admin", "POST", f"/api/v1/games/{game['session']}/start").json()
    threading.Thread(target=present, args=(stack, key, list(players)), daemon=True).start()
    return started


# ---------------------------------------------------------------- bibliothèque
def catalog(stack, game="ia"):
    return table(stack, "admin", "GET", "/ambiance/library", game).json()


def pick(library, wanted):
    """La musique que tout écran joue pour une ambiance : même règle que la table (`pick_music`, PA-4)."""
    music = [t for t in library["items"] if t["kind"] == "music" and wanted in t["ambiances"]]
    return next((t for t in music if t["style"] == library.get("default_style")), music[0])


def slug(track):
    return track["id"].removeprefix("track/")


# ---------------------------------------------------------------- écrans
def login(page, stack, user):
    page.goto(stack.urls["hub"] + "/login")
    page.get_by_label("Identifiant", exact=True).fill(user)
    page.get_by_label("Mot de passe", exact=True).fill(PASSWORD)
    page.get_by_role("button", name="Se connecter", exact=True).click()
    page.get_by_role("heading", name=f"Bonjour, {user}.").wait_for()


def open_page(key, **options):
    context = state["browser"].new_context(locale="fr-FR", **options)
    context.add_init_script(WATCH)
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    state.setdefault("pages", {})[key] = page
    state.setdefault("errors", {})[key] = errors
    return page


def open_tv(stack, key, game):
    """La télé du salon (P-5) : elle affiche son code, l'hôte la rattache à la partie depuis le hub ; le son est activé
    d'un geste (« Activer le son… »)."""
    page = open_page(key, viewport={"width": 1920, "height": 1080})
    page.goto(stack.urls["table"] + "/tv")
    code = page.locator(".tv-code").inner_text(timeout=30000)
    hub(stack, "admin", "POST", f"/api/v1/games/{state[game]['session']}/tv", json={"code": code})
    page.get_by_role("button", name="Activer le son", exact=False).first.click(timeout=30000)
    return page


def open_member(stack, key, game, user, **options):
    page = open_page(key, **options)
    login(page, stack, user)
    page.goto(f"{stack.urls['table']}/sessions/{state[game]['session']}")
    try:
        page.get_by_role("button", name="Rejoindre la session").click(timeout=15000)
    except Exception:  # noqa: BLE001 - déjà entré : pas de consentement à donner
        pass
    return page


def until(page, expression, timeout=5000):
    """Attend qu'une expression soit vraie dans la page. `wait_for_function` évalue une chaîne, ce que la politique de
    sécurité (CSP) de la table interdit ; `evaluate` passe par le protocole du navigateur."""
    end = time.monotonic() + timeout / 1000
    while True:
        if page.evaluate(f"() => Boolean({expression})"):
            return
        if time.monotonic() > end:
            pytest.fail(f"{expression} : toujours faux après {timeout} ms ; mixeur : {json.dumps(probe(page))[:600]}")
        time.sleep(0.02)


def probe(page):
    return page.evaluate("window.rpgAmbiance.probe()")


def playing(page, track, timeout=10000):
    """Attend que le mixeur de la page joue cette piste de la bibliothèque (adresse relayée par la table)."""
    until(page, f"(window.rpgAmbiance.probe().music || '').includes('/ambiance/tracks/{slug(track)}')", timeout)


def switched_at(page, track):
    """Instant (`Date.now()`, ms) où le mixeur de la page est passé à cette piste."""
    log = page.evaluate("window.__log")
    return [entry["at"] for entry in log if entry["music"] and f"/ambiance/tracks/{slug(track)}" in entry["music"]][-1]


def fades_in(page):
    """PA-3 : la musique en cours entre en fondu, jamais d'un coup : son gain met plus de 2 s à passer de 5 % à 95 %
    (fondu linéaire de 3 s du mixeur). Rend cette durée en ms."""
    until(page, "(() => { const f = window.__fades[window.rpgAmbiance.probe().music]; return f && f.full; })()",
          timeout=(FADE_S + 10) * 1000)
    fade = page.evaluate("window.__fades[window.rpgAmbiance.probe().music]")
    took = fade["full"] - fade["rise"]
    assert 2000 < took < (FADE_S + 1.5) * 1000, fade
    return round(took)


def heard(page, track, seconds=1.0, timeout=15000):
    """La piste a vraiment été décodée et jouée par le navigateur (position de lecture au-delà de `seconds`)."""
    until(page,
          f"Object.entries(window.__media).some(([src, t]) => src.includes('/ambiance/tracks/{slug(track)}') && t > {seconds})",
          timeout)


def measure(name, value):
    state.setdefault("measures", {})[name] = value


# ================================================================ partie au MJ IA
def test_0_partie_au_mj_ia_sans_infrastructure_de_julien(stack):
    stack.api("codex", "POST", "/api/v1/universes", stack.user_token("admin", "codex"), json={
        "id": UNIVERSE, "owner_sub": stack.hub["admin"], "edition_id": EDITION,
        **{key: DATA["universe"][key] for key in ("name", "description")}})
    for entity in DATA["entities"]:
        stack.api("codex", "POST", f"/api/v1/universes/{UNIVERSE.split('/')[1]}/entities",
                  stack.user_token("admin", "codex"), json={"universe_id": UNIVERSE, "visibility": "gm",
                                                            **{"data": {}, **entity}})
    started = new_game(stack, "ia", "ai", {"alice": "magicien-humain", "dave": "guerriere-naine"})
    assert started["table"]["ai_gm"] == "connected", started["table"]
    session = hub(stack, "admin", "GET", f"/api/v1/sessions/{state['ia']['session']}/context").json()
    hub(stack, "admin", "PATCH", f"/api/v1/sessions/{state['ia']['session']}",
        json={"expected_version": session["session"]["version"], "voice_enabled": True})
    value = ambiance(stack)
    # PA-1 : automatique par défaut ; PA-10, PA-13 : la bibliothèque libre de la plateforme, sans autre source.
    assert (value["ambiance"], value["manual"], value["locked"], value["music"], value["source"]) == \
        ("narration", False, False, "playing", "library"), value
    sources = table(stack, "admin", "GET", "/ambiance/sources").json()
    assert sources == {"sources": [{"id": "library", "available": True}], "players": []}, sources


def test_0_la_bibliotheque_relayee_est_celle_aux_droits_verifies(stack):
    """Critère 4 : chaque piste a sa licence libre et son crédit ; l'octet joué est celui dont les droits ont été
    vérifiés (sha256 du manifeste de rpg-media)."""
    manifest = {item["id"]: item for item in json.loads(MANIFEST.read_text(encoding="utf-8"))}
    library = catalog(stack)
    state["library"] = library
    assert library["items"] and {t["license"] for t in library["items"]} <= {"CC-BY-4.0", "CC0-1.0"}, library["items"][:2]
    assert all(t["attribution"]["fr"] and t["attribution"]["en"] for t in library["items"])
    assert {t["id"] for t in library["items"]} == set(manifest)
    calm = pick(library, "narration")
    audio = table(stack, "alice", "GET", f"/ambiance/tracks/{slug(calm)}")
    assert audio.headers["content-type"] == "audio/mpeg"
    assert hashlib.sha256(audio.content).hexdigest() == manifest[calm["id"]]["sha256"]


def test_1_demarrage_en_narration_musique_calme_en_fondu_sur_la_tele_et_a_distance(stack):
    library = state["library"]
    calm = pick(library, "narration")
    # Critère 1, PA-4 : la fiche de direction artistique n'a pas encore de partie « son » (YVE-250) : le style par
    # défaut de la bibliothèque s'applique, le même sur tous les écrans.
    assert calm["style"] == library["default_style"], (calm, library["default_style"])
    tv = open_tv(stack, "tv", "ia")
    playing(tv, calm, timeout=30000)
    measure("démarrage en narration, fondu sur la télé (ms)", fades_in(tv))
    tv.locator(".credit", has_text=calm["title"]).first.wait_for()  # crédit CC BY exigé par l'auteur
    phone = open_member(stack, "alice", "ia", "alice", viewport={"width": 390, "height": 844}, is_mobile=True,
                        has_touch=True)
    phone.get_by_label("Ambiance sur cet appareil (jeu à distance)").check()
    playing(phone, calm, timeout=30000)
    fades_in(phone)
    for page in (tv, phone):  # vrai MP3 décodé et joué par Chromium, sans aucune infrastructure de Julien
        heard(page, calm)
        assert probe(page)["state"] == "running"
    assert probe(tv)["levels"] == {"music": 70, "sfx": 80, "voice": 100}  # curseurs de la télé (état de la table)


def test_2_le_narrateur_parle_la_musique_baisse_en_moins_de_200_ms_puis_remonte(stack):
    tv, phone = state["pages"]["tv"], state["pages"]["alice"]
    before = len(tv.evaluate("window.__ducks"))
    remote = (len(phone.evaluate("window.__ducks")), sorted(k for k in phone.evaluate("window.__media") if k.startswith("blob:")))
    gm_script(stack, "narrator", "Le vent se lève sur la grève. Une cloche sonne au loin, dans la brume.")
    act(stack, "J'écoute le vent.")
    until(tv, f"window.__ducks.length > {before}", timeout=20000)  # relevé par la page, même si la voix est brève
    after_ms = tv.evaluate("window.__ducks")[before]["after_ms"]  # la première phrase (la suivante part déjà baissée)
    assert after_ms < 200, after_ms  # §7 : baisse de la musique en moins de 200 ms au début d'une voix
    until(tv, "window.rpgAmbiance.probe().ducking.voices === 0", timeout=30000)
    until(tv, "window.rpgAmbiance.probe().gains.duck > 0.9", timeout=3000)  # la musique remonte après la voix
    # La voix du narrateur (rpg-media, ici sa tonalité `fake-speech`) a vraiment été jouée par la télé.
    assert [t for src, t in tv.evaluate("window.__media").items() if src.startswith("blob:") and t > 0]
    measure("baisse sous la voix (ms)", round(after_ms))
    # La voix est jouée par la télé (lignes publiques) ; l'écran distant d'alice ne lit pas la narration.
    assert (len(phone.evaluate("window.__ducks")),
            sorted(k for k in phone.evaluate("window.__media") if k.startswith("blob:"))) == remote


def change_everywhere(stack, track, command, threshold_s=2.0):
    """Lance `command`, puis attend la nouvelle piste sur la télé et l'écran distant : délai de chacun depuis la
    commande (< 2 s, §7), écart entre eux (quelques centaines de ms), fondu sur les deux (durée de 5 à 95 %, ms)."""
    tv, phone = state["pages"]["tv"], state["pages"]["alice"]
    for page in (tv, phone):  # un vrai changement de musique, pas la même piste
        assert f"/ambiance/tracks/{slug(track)}" not in (probe(page)["music"] or ""), probe(page)["music"]
    # Table au repos : poser des jetons fait relire le groupe à chaque page (fiches de rpg-characters) ; mesurer
    # pendant cette rafale chronométrerait la mise en place du test, pas le changement d'ambiance.
    for page in [page for page in state["pages"].values() if not page.is_closed()]:
        until(page, "!window.__api.busy && performance.now() - window.__api.idle_since > 300", timeout=15000)
    sent = time.time() * 1000
    command()
    for page in (tv, phone):
        playing(page, track, timeout=10000)
    delays = {name: switched_at(page, track) - sent for name, page in (("télé", tv), ("distant", phone))}
    fades = {name: fades_in(page) for name, page in (("télé", tv), ("distant", phone))}
    for page in (tv, phone):
        heard(page, track)
    gap = abs(delays["télé"] - delays["distant"])
    assert gap < 500, delays  # quelques centaines de ms entre la télé et un écran distant
    if threshold_s is None:  # changement décidé pendant un tour du MJ IA : seul l'écart entre écrans a un sens
        return {"écart": round(gap), "fondu": fades}
    assert max(delays.values()) < threshold_s * 1000, delays  # §7 : changement d'ambiance en moins de 2 s
    return {k: round(v) for k, v in delays.items()} | {"écart": round(gap), "fondu": fades}


def test_3_passage_en_combat_musique_de_combat_en_fondu_partout(stack):
    """L'hôte lance le combat : la musique de combat prend le relais en fondu (PA-1, PA-3)."""
    write(stack, "PATCH", "/map", {"map": {"width": 12, "height": 8}})
    for index, user in enumerate(("alice", "dave")):
        write(stack, "POST", "/tokens", {"source_ref": state["ia"]["characters"][user], "name": {"fr": user}, "x": 2,
                                         "y": 2 + 2 * index, "visibility": "public"})
    tokens = [t["id"] for t in table(stack, "admin", "GET", "/state").json()["tokens"]]

    def fight():
        write(stack, "POST", "/combat/start", {"token_ids": tokens})
    measure("narration → combat (ms)", change_everywhere(stack, pick(state["library"], "combat"), fight))
    assert ambiance(stack)["ambiance"] == "combat"


def test_3_fin_du_combat_retour_a_l_exploration(stack):
    """Le combat finit : l'ambiance d'exploration revient d'elle-même, sans changement de mode (lot 2)."""
    def end():
        write(stack, "POST", "/combat/end", {})
    measure("combat → exploration (ms)", change_everywhere(stack, pick(state["library"], "exploration"), end))
    value = ambiance(stack)
    assert (value["ambiance"], value["manual"]) == ("exploration", False), value


def test_4_le_joueur_a_distance_baisse_sa_musique_sans_toucher_au_reste(stack):
    tv, phone = state["pages"]["tv"], state["pages"]["alice"]
    tv_before, table_before = probe(tv), ambiance(stack)
    phone.get_by_label("Musique (Cet appareil)").fill("30")
    until(phone, "window.rpgAmbiance.probe().levels.music === 30")
    until(phone, "Math.abs(window.rpgAmbiance.probe().gains.music - 0.3) < 0.02")
    device = probe(phone)
    assert device["levels"] == {"music": 30, "sfx": 80, "voice": 100}, device["levels"]
    assert device["gains"]["sfx"] == pytest.approx(0.8, abs=0.02)
    time.sleep(1)  # le curseur n'envoie jamais rien : rien n'arrive à la télé ni à la table
    assert probe(tv)["levels"] == tv_before["levels"] and probe(tv)["gains"]["music"] == pytest.approx(0.7, abs=0.02)
    after = ambiance(stack)
    assert after == table_before, (table_before, after)


def test_5_le_mj_ia_choisit_l_ambiance_de_la_scene(stack):
    """PA-2 : le MJ IA change l'ambiance quand l'humeur de la scène tourne ; les écrans suivent en fondu."""
    library, current = state["library"], pick(state["library"], "exploration")
    # Un ton dont la musique diffère de celle de l'exploration (dans un style, deux ambiances partagent parfois une piste).
    tone = next(t for t in ("tension", "mystere", "calme", "repos") if pick(library, t)["id"] != current["id"])
    gm_script(stack, "narrator", {"tool_calls": [{"tool": "set_music_ambiance", "arguments": {"ambiance": tone}}]},
              "Une lueur verdâtre danse au sommet du phare éteint.")
    measure(f"MJ IA → {tone} (ms)", change_everywhere(stack, pick(library, tone),
                                                      lambda: act(stack, "Je regarde le phare."), threshold_s=None))
    value = ambiance(stack)
    assert (value["ambiance"], value["manual"]) == (tone, False), value


def test_5_verrouillee_par_l_hote_le_mj_ia_ne_la_change_plus(stack):
    """PA-9, rôle du MJ IA : l'hôte verrouille l'ambiance ; le MJ IA tente d'en changer, la table refuse
    (`ambiance_locked`), le tour continue et la musique ne bouge pas. Libérée, l'ambiance redevient automatique."""
    tv, phone = state["pages"]["tv"], state["pages"]["alice"]
    current = ambiance(stack)["ambiance"]
    write(stack, "POST", "/ambiance/audio", {"locked": True})
    playing_now = probe(tv)["music"]
    other = next(t for t in ("calme", "repos", "victoire") if pick(state["library"], t)["id"] != pick(state["library"], current)["id"])
    gm_script(stack, "narrator", {"tool_calls": [{"tool": "set_music_ambiance", "arguments": {"ambiance": other}}]},
              "Le phare reste muet ; seule la mer répond.")
    act(stack, "J'attends la suite.")
    time.sleep(FADE_S)
    value = ambiance(stack)
    assert (value["ambiance"], value["locked"]) == (current, True), value
    assert probe(tv)["music"] == playing_now and probe(phone)["music"] is not None
    write(stack, "POST", "/ambiance/audio", {"locked": False})
    assert ambiance(stack)["locked"] is False


def test_5_tests_par_role_de_la_partie_au_mj_ia(stack):
    # Un joueur (à la table ou à distance) ne pilote ni l'ambiance, ni un bruitage, ni les curseurs de la télé.
    for body in ({"ambiance": "taverne"}, {"tv": {"music": 10, "sfx": 10, "voice": 10}}, {"locked": True}):
        write(stack, "POST", "/ambiance/audio", body, user="alice", expect=(403,))
    track = next(t for t in state["library"]["items"] if t["kind"] == "sfx")
    table(stack, "dave", "POST", "/ambiance/sfx", json={"operation_id": str(uuid4()), "track": track["id"]},
          expect=(403,))
    # L'hôte ne change pas la source vers Deezer : pas une source (vérification défavorable du lot 0, PA-11).
    write(stack, "POST", "/ambiance/audio", {"source": "deezer"}, expect=(422,))
    for key in ("tv", "alice"):
        assert not state["errors"][key], state["errors"][key]
        state["pages"][key].context.close()


# ================================================================ partie au MJ humain
def test_6_partie_au_mj_humain_tablette_et_tele(stack):
    new_game(stack, "mj", "human", {"alice": "magicien-humain"})
    tv = open_tv(stack, "tv-mj", "mj")
    calm = pick(state["library"], "narration")
    playing(tv, calm, timeout=30000)
    gm = open_member(stack, "gm", "mj", "admin", viewport={"width": 1280, "height": 900})
    gm.get_by_role("region", name="Pupitre d’ambiance").wait_for(timeout=30000)
    # La tablette du MJ ne joue rien (la télé l'entend) ; l'hôte n'a que la bibliothèque libre (PA-12, PA-13).
    assert gm.evaluate("window.rpgAmbiance.probe().music") is None
    assert gm.get_by_label("Source musicale").count() == 0


def test_7_le_mj_choisit_taverne_animee_au_pupitre(stack):
    tv, gm = state["pages"]["tv-mj"], state["pages"]["gm"]
    tavern = pick(state["library"], "taverne")
    sent = time.time() * 1000
    gm.get_by_role("button", name="♪ Taverne animée").click()
    playing(tv, tavern, timeout=10000)
    delay = switched_at(tv, tavern) - sent
    fade = fades_in(tv)
    heard(tv, tavern)
    assert delay < 2000, delay
    measure("pupitre → taverne sur la télé (ms)", {"délai": round(delay), "fondu": fade})
    value = ambiance(stack, "mj")
    assert (value["ambiance"], value["manual"]) == ("taverne", True), value
    gm.get_by_role("status").filter(has_text="Taverne animée").first.wait_for()


def test_7_le_mj_declenche_un_bruitage_et_regle_les_curseurs_de_la_tele(stack):
    tv, gm = state["pages"]["tv-mj"], state["pages"]["gm"]
    sfx = [t for t in state["library"]["items"] if t["kind"] == "sfx"][0]
    gm.get_by_role("group", name="Bruitages").get_by_role("button", name=sfx["title"]).click()
    heard(tv, sfx, seconds=0.2)
    # PA-5, PA-6 : le MJ règle la musique de la télé ; bruitages et voix ne bougent pas.
    gm.get_by_label("Musique (Télé)").fill("40")
    until(tv, "Math.abs(window.rpgAmbiance.probe().gains.music - 0.4) < 0.02", timeout=5000)
    levels = probe(tv)["levels"]
    assert levels == {"music": 40, "sfx": 80, "voice": 100}, levels
    assert ambiance(stack, "mj")["tv"] == {"music": 40, "sfx": 80, "voice": 100}


def test_8_ambiance_verrouillee_ni_le_mode_ni_le_combat_ne_la_changent(stack):
    tv, gm = state["pages"]["tv-mj"], state["pages"]["gm"]
    tavern = pick(state["library"], "taverne")
    gm.get_by_role("button", name="Verrouiller l’ambiance").click()
    gm.get_by_role("button", name="Libérer l’ambiance").wait_for()
    assert ambiance(stack, "mj")["locked"] is True
    # Un changement de mode, puis un vrai combat (début et fin) : aucun ne touche l'ambiance verrouillée.
    write(stack, "PATCH", "/map", {"map": {"width": 12, "height": 8}}, game="mj")
    write(stack, "POST", "/tokens", {"source_ref": state["mj"]["characters"]["alice"], "name": {"fr": "alice"}, "x": 2,
                                     "y": 2, "visibility": "public"}, game="mj")
    token = table(stack, "admin", "GET", "/state", "mj").json()["tokens"][0]["id"]
    for path, body in (("/mode", {"mode": "combat"}), ("/combat/start", {"token_ids": [token]}), ("/combat/end", {})):
        write(stack, "POST", path, body, game="mj")
        time.sleep(1)
        value = ambiance(stack, "mj")
        assert (value["ambiance"], value["locked"]) == ("taverne", True), (path, value)
    time.sleep(FADE_S)
    assert f"/ambiance/tracks/{slug(tavern)}" in probe(tv)["music"]
    # Libérée, l'ambiance suit de nouveau la partie.
    gm.get_by_role("button", name="Libérer l’ambiance").click()
    gm.get_by_role("button", name="Verrouiller l’ambiance").wait_for()
    write(stack, "POST", "/mode", {"mode": "exploration"}, game="mj")
    playing(tv, pick(state["library"], "exploration"), timeout=10000)


def test_8_le_mj_ia_ne_fait_que_suggerer_au_mj_humain(stack):
    """Rôle du MJ IA devant un MJ humain : il suggère l'ambiance par la consultation « Scène » ; rien ne change tant
    que le MJ ne l'applique pas, d'un bouton."""
    tv, gm = state["pages"]["tv-mj"], state["pages"]["gm"]
    write(stack, "POST", "/mode", {"mode": "narration"}, game="mj")  # les conseils du MJ IA sont au panneau « Raconter »
    playing(tv, pick(state["library"], "narration"))
    before = ambiance(stack, "mj")
    gm_script(stack, "director", {"ambiance": "Cordages qui grincent, brume épaisse.", "gm_tip": "Laissez planer le doute.",
                                  "image_worthy": False, "image_prompt": None, "music": "tension"})
    gm.get_by_role("button", name="Relier les agents pour les conseils").click()  # une fois par partie au MJ humain
    gm.get_by_label("Conseil privé").select_option("scene", timeout=60000)
    gm.get_by_label("Votre question").fill("Comment rendre le quai inquiétant ?")
    gm.get_by_role("button", name="Demander", exact=True).click()
    gm.get_by_text("Ambiance suggérée : ♪ Tension").wait_for(timeout=60000)
    assert ambiance(stack, "mj") == before  # suggestion seulement
    gm.get_by_role("button", name="Appliquer l’ambiance suggérée").click()
    playing(tv, pick(state["library"], "tension"))
    value = ambiance(stack, "mj")
    assert (value["ambiance"], value["manual"]) == ("tension", True), value


def test_8_les_coups_ont_leurs_bruitages_sur_la_tele(stack):
    """§5.3 : « les coups ont leurs bruitages ». Le MJ résout un soin par les règles : la télé joue une fois le bruitage
    de la bibliothèque de sa famille (`heal`), sur son bus « bruitages » ; une résolution secrète du MJ et le rejeu du
    dernier effet ne jouent rien (YVE-332)."""
    tv = state["pages"]["tv-mj"]
    library = catalog(stack, "mj")
    coups = {slug(t): t for t in library["items"] if t["kind"] == "sfx" and t.get("cues")}
    heal = next(t for t in coups.values() if "heal" in t["cues"] and t["style"] == library["default_style"])
    tv.evaluate("""() => { window.__coups = []; const play = HTMLMediaElement.prototype.play;
      HTMLMediaElement.prototype.play = function () { window.__coups.push(this.src); return play.call(this); }; }""")
    heard_coups = lambda: [s.split("/ambiance/tracks/")[1].split("?")[0] for s in tv.evaluate("window.__coups")
                           if "/ambiance/tracks/" in s and s.split("/ambiance/tracks/")[1].split("?")[0] in coups]
    alice = table(stack, "admin", "GET", "/state", "mj").json()["tokens"][0]["id"]
    action = {"kind": "healing", "user": alice, "targets": [alice], "healing": [{"dice": None, "bonus": 3}]}
    sent = time.time() * 1000
    answer = write(stack, "POST", "/resolve", {"action": action, "lang": "fr", "dice": "manual", "rolls": []},
                   game="mj").json()
    assert answer["outcome"] == "effects", answer
    heard(tv, heal, seconds=0.2)
    delay = tv.evaluate("Date.now()") - sent
    assert probe(tv)["gains"]["sfx"] == pytest.approx(0.8, abs=0.02)  # curseur « bruitages » de la télé
    # Secret du MJ : son effet ne part qu'au MJ, la télé n'entend rien ; le rejeu du MJ montre l'image seulement.
    write(stack, "POST", "/resolve", {"action": action, "lang": "fr", "dice": "manual", "rolls": [], "visibility": "gm"},
          game="mj")
    table(stack, "admin", "POST", "/effects/replay", "mj", json={})
    time.sleep(3)
    assert heard_coups() == [slug(heal)], heard_coups()
    measure("soin résolu → bruitage lu 0,2 s sur la télé (ms)", round(delay))


def test_9_tests_par_role_de_la_partie_au_mj_humain(stack):
    # La joueuse ne pilote rien (la télé rattachée n'écrit jamais : tests P-5 de rpg-table, test_tv_pairing.py).
    write(stack, "POST", "/ambiance/audio", {"ambiance": "repos"}, user="alice", game="mj", expect=(403,))
    for key in ("tv-mj", "gm"):
        assert not state["errors"][key], state["errors"][key]
        state["pages"][key].context.close()
