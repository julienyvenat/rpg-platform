"""Construction du monde de la partie e2e (univers codex, campagne hub, PJ, session, table) sur la pile de TEST."""
import json, subprocess, time, uuid, re, shlex
from datetime import datetime, timezone, timedelta
import httpx
from lib import *
from creation_choices import valid_choices

EDITION = "dnd5e-srd-5.2.1"
PROJECT = "rpgplat-test"
RUNTIME_PROBE = ['docker','exec',PROJECT+'-rpg-gm-agents-1','python','-c',
    "import json; from rpg_gm_agents.config import Settings; s=Settings.from_env(); s.validate_free_only(); print(json.dumps({'free_only':s.free_only,'media_mode':s.media_mode,'provider':s.provider,'models':dict(s.models),'max_tokens_per_turn':s.limits.max_tokens_per_turn,'max_tokens_per_session':s.limits.max_tokens_per_session}))"]

TABLE_RUNTIME_PROBE = ['docker','exec',PROJECT+'-rpg-table-1','python','-c',
    "import json; from rpg_table.config import Settings; s=Settings.from_env(); print(json.dumps({'turn_timeout_s':s.agent_turn_timeout_s}))"]

def sh(cmd, **kw):
    # Exact test indexing command or read-only logs; no arbitrary shell capability.
    args = shlex.split(cmd)
    indexing = args == ['docker','exec',PROJECT+'-rpg-codex-1','python','-m','rpg_codex.cli','index-worker']
    logs = args[:2] == ['docker','logs'] and args[-1].startswith(PROJECT+'-')
    if not (indexing or logs or args == RUNTIME_PROBE or args == TABLE_RUNTIME_PROBE):
        raise ValueError('Only isolated test indexing, runtime probes and logs are allowed')
    return subprocess.run(['sg','docker','-c',shlex.join(args)],capture_output=True,text=True,**kw)

def build_world(rec):
    W = {}
    mj, jo = Hub("e2e-mj"), Hub("e2e-joueur")
    W["mj"], W["jo"] = mj, jo
    run = uuid.uuid4().hex[:8]; slug = f"e2e-{run}"; U = f"universe/{slug}"
    W["slug"], W["universe"] = slug, U
    # The same local entity ids are intentionally reused across independent universes.
    W["loc_id"], W["npc_id"] = "location/rusty-flagon", "npc/brakka"

    r = mj.api("codex", "POST", "/api/v1/universes", json={"id": U, "owner_sub": mj.sub, "edition_id": EDITION,
               "name": {"en": "Aria", "fr": "Aria"}, "description": {"en": "E2E universe", "fr": "Univers e2e"}})
    rec.check("codex: univers cree", r.status_code == 201, r.text[:200])
    r = mj.api("hub", "POST", "/api/v1/campaigns", json={"names": {"en": "E2E campaign " + run, "fr": "Campagne e2e " + run},
               "universe_ref": "codex:" + U, "edition_id": EDITION, "gm_type": "ai"})
    rec.check("hub: campagne IA creee (univers valide aupres de codex, edition aupres de rules)", r.status_code == 201, r.text[:200])
    cid = r.json()["id"]; W["campaign"] = cid; cuuid = cid.split("/")[1]; W["cuuid"] = cuuid
    rec.note("aucune allocation de campagne aux clients machine (--all-campaigns)")
    mj.forget(); jo.forget()

    r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/campaigns", json={"campaign_ref": cid})
    rec.check("codex: campagne liee a l'univers", r.status_code in (200, 201), f"{r.status_code} {r.text[:200]}")
    for svc in ("gm-agents", "characters", "table"):
        r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/service-grants", json={"service_sub": f"service/{svc}", "campaign_ref": cid, "operations": ["read"]})
        rec.check(f"codex: grant lecture service/{svc}", r.status_code in (200, 201), f"{r.status_code} {r.text[:200]}")
    ent = {"universe_id": U, "visibility": "players", "tags": ["tavern"], "field_visibility": {"name": "players", "body": "players", "tags": "players"}}
    r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/entities", json={**ent, "id": W["loc_id"], "type": "location",
        "name": {"en": "The Rusty Flagon", "fr": "Le Flacon rouille"},
        "body": {"en": "A smoky tavern at the harbor of Port Aria. The innkeeper pours ale for sailors and mercenaries. A heavy oak door leads to the cellar.",
                 "fr": "Une taverne enfumee du port d'Aria. L'aubergiste sert de la biere aux marins et aux mercenaires. Une lourde porte de chene mene a la cave."},
        "data": {"terrain": {"en": "harbor", "fr": None}}})
    rec.check("codex: lieu du codex cree (" + W["loc_id"] + ")", r.status_code == 201, r.text[:300])
    r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/entities", json={**ent, "id": W["npc_id"], "type": "npc", "tags": ["tavern", "bouncer"],
        "name": {"en": "Brakka the bouncer", "fr": "Brakka le videur"},
        "body": {"en": "A burly bouncer of the Rusty Flagon, short-tempered and quick to throw troublemakers out. Fights with a scimitar.",
                 "fr": "Un videur costaud du Flacon rouille, irascible, prompt a jeter dehors les fauteurs de troubles. Se bat a la cimeterre."},
        "data": {"stat_block": {"base": {"ref": "rules:monster/goblin-warrior", "edition_id": EDITION}}}})
    rec.check("codex: PNJ du codex cree (" + W["npc_id"] + ", stat block rules:monster/goblin-warrior)", r.status_code == 201, r.text[:300])
    for rid in (W["loc_id"], W["npc_id"]):
        r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/revelations", json={"resource_id": rid, "campaign_ref": cid, "scope": "all_fields"})
        rec.check(f"codex: {rid} revele aux joueurs de la campagne", r.status_code in (200, 201), r.text[:200])
    r = sh(f"docker exec {PROJECT}-rpg-codex-1 python -m rpg_codex.cli index-worker")
    rec.check("codex: index-worker (recherche lore)", r.returncode == 0, (r.stdout + r.stderr)[-300:])

    tok = mj.api("hub", "POST", f"/api/v1/campaigns/{cuuid}/invitations").json()["token"]
    r = jo.api("hub", "POST", "/api/v1/campaign-invitations/accept", json={"token": tok})
    rec.check("hub: le joueur rejoint la campagne par invitation", r.status_code == 200, r.text[:200])
    jo.forget()

    snap = httpx.get(url("rules", f"/api/v1/editions/{EDITION}/character-mechanics"), params={"lang": "en", "version": "1.2.0"}, verify=CA, timeout=30, trust_env=False).json()
    good = valid_choices(snap, "fighter", "human", "soldier")
    probe = jo.api("characters", "POST", "/api/v1/characters", json={"name": "Probe", "universe_ref": "codex:" + U, "campaign_ref": cid, "expected_version": 0,
                   "operation_id": str(uuid.uuid4()), "choices": good})
    rec.data["probe_all_campaigns_characters"] = [probe.status_code, probe.text[:160]]
    rec.note(f"SONDE all-campaigns seul: creation de personnage -> HTTP {probe.status_code}")
    rec.check('D1: creation sans allocation explicite ni redemarrage', probe.status_code in (200,201), probe.status_code)
    bad = json.loads(json.dumps(good)); bad["class_ref"] = "class/not-a-class"
    r = jo.api("characters", "POST", "/api/v1/characters", json={"name": "Invalid", "universe_ref": "codex:" + U, "campaign_ref": cid, "expected_version": 0,
               "operation_id": str(uuid.uuid4()), "choices": bad})
    rec.check("characters+rules: creation avec une classe inexistante REFUSEE", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:160]}")
    r = jo.api("characters", "POST", "/api/v1/characters", json={"name": "Thorgar", "universe_ref": "codex:" + U, "campaign_ref": cid, "expected_version": 0,
               "operation_id": str(uuid.uuid4()), "choices": good})
    rec.check("characters+rules: personnage valide cree (guerrier humain, tableau standard)", r.status_code in (200, 201), f"{r.status_code} {r.text[:300]}")
    ch = r.json(); ident = ch["id"].split("/")[-1]; W["char"] = ident
    r = jo.api("characters", "POST", f"/api/v1/characters/{ident}/state", json={"kind": "initialize", "expected_version": ch["version"], "operation_id": str(uuid.uuid4())})
    rec.check("characters: etat de jeu initialise", r.status_code in (200, 201), r.text[:200])
    W["char_state"] = r.json()
    ref = f"characters:character/{ident}"; W["char_ref"] = ref
    jo.forget()
    r = jo.api("hub", "PUT", f"/api/v1/campaigns/{cuuid}/character", json={"character_ref": ref})
    rec.check("hub: personnage assigne a la campagne (valide aupres de characters)", r.status_code == 200, r.text[:200])

    when = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
    r = mj.api("hub", "POST", f"/api/v1/campaigns/{cuuid}/sessions", json={"names": {"en": "Session 1", "fr": "Seance 1"}, "scheduled_at": when})
    rec.check("hub: seance planifiee", r.status_code == 201, r.text[:200])
    g = r.json(); suuid = g["id"].split("/")[-1]; W["session"] = suuid
    for state in ("open", "running"):
        r = mj.api("hub", "PATCH", f"/api/v1/sessions/{suuid}", json={"expected_version": g["version"], "state": state}); g = r.json()
        rec.check(f"hub: seance -> {state}", r.status_code == 200, r.text[:200])
    mj.forget(); jo.forget()
    r = jo.api("hub", "PUT", f"/api/v1/sessions/{suuid}/presence", json={"character_ref": ref})
    rec.check("hub: presence du joueur (revalidee aupres de characters)", r.status_code in (200, 204), r.text[:200])
    r = mj.api("hub", "PUT", f"/api/v1/sessions/{suuid}/presence", json={})
    rec.check("hub: presence du MJ", r.status_code in (200, 204), r.text[:200])
    (ROOT / '.local/world.json').write_text(json.dumps({k: v for k, v in W.items() if isinstance(v, str)}))
    return W
