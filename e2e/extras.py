"""Verifs additionnelles : 2e univers+campagne creee APRES l'enregistrement des clients, ids d'entites identiques par univers,
cycle archive -> restore d'une fiche."""
import json, uuid
from datetime import datetime, timezone, timedelta
from lib import *
from world import EDITION, sh, PROJECT
from creation_choices import valid_choices
from game import Heartbeat
import httpx

def second_campaign(rec, W):
    mj, jo = W["mj"], W["jo"]; run = uuid.uuid4().hex[:8]; slug = f"e2e-b{run}"; U = f"universe/{slug}"
    r = mj.api("codex", "POST", "/api/v1/universes", json={"id": U, "owner_sub": mj.sub, "edition_id": EDITION, "name": {"en": "Bria"}, "description": {"en": "second"}})
    rec.check("2e univers codex cree", r.status_code == 201, r.text[:200])
    r = mj.api("hub", "POST", "/api/v1/campaigns", json={"names": {"en": "Second campaign " + run}, "universe_ref": "codex:" + U, "edition_id": EDITION, "gm_type": "ai"})
    rec.check("2e campagne creee APRES l'enregistrement des clients", r.status_code == 201, r.text[:200])
    cid = r.json()["id"]; cu = cid.split("/")[1]; mj.forget(); jo.forget()
    r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/campaigns", json={"campaign_ref": cid})
    rec.check("2e campagne: liaison codex (controle d'appartenance hub par le client codex, sans --rotate)", r.status_code in (200, 201), f"{r.status_code} {r.text[:200]}")
    for svc in ("gm-agents", "characters", "table"):
        r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/service-grants", json={"service_sub": f"service/{svc}", "campaign_ref": cid, "operations": ["read"]})
        rec.check(f"2e campagne: grant codex service/{svc}", r.status_code in (200, 201), r.text[:150])
    ent = {"universe_id": U, "visibility": "players", "tags": ["tavern"], "field_visibility": {"name": "players", "body": "players", "tags": "players"}}
    r = mj.api("codex", "POST", f"/api/v1/universes/{slug}/entities", json={**ent, "id": W["loc_id"], "type": "location", "name": {"en": "The Rusty Flagon (bis)"}, "body": {"en": "Another tavern with the same id in a different universe."}, "data": {}})
    rec.check("codex: meme identifiant d'entite (location/rusty-flagon) dans un 2e univers accepte", r.status_code == 201, f"{r.status_code} {r.text[:200]}")
    tok = mj.api("hub", "POST", f"/api/v1/campaigns/{cu}/invitations").json()["token"]
    r = jo.api("hub", "POST", "/api/v1/campaign-invitations/accept", json={"token": tok}); jo.forget()
    rec.check("2e campagne: joueur invite", r.status_code == 200, r.text[:200])
    probe = jo.api("characters", "POST", "/api/v1/characters", json={"name": "Probe", "universe_ref": "codex:" + U, "campaign_ref": cid, "expected_version": 0, "operation_id": str(uuid.uuid4()), "choices": valid_choices(httpx.get(url("rules", f"/api/v1/editions/{EDITION}/character-mechanics"), params={"lang": "en", "version": "1.2.0"}, verify=CA, timeout=30, trust_env=False).json(), "wizard", "human", "sage")})
    rec.data["probe2_all_campaigns_characters"] = [probe.status_code, probe.text[:160]]
    rec.check('D1 seconde campagne: aucune réallocation ni rotation', probe.status_code in (200,201), probe.status_code)
    snap = httpx.get(url("rules", f"/api/v1/editions/{EDITION}/character-mechanics"), params={"lang": "en", "version": "1.2.0"}, verify=CA, timeout=30, trust_env=False).json()
    r = jo.api("characters", "POST", "/api/v1/characters", json={"name": "Elara", "universe_ref": "codex:" + U, "campaign_ref": cid, "expected_version": 0, "operation_id": str(uuid.uuid4()), "choices": valid_choices(snap, "wizard", "human", "sage")})
    rec.check("2e campagne: personnage cree (characters verifie univers/campagne aupres de codex+hub)", r.status_code in (200, 201), f"{r.status_code} {r.text[:200]}")
    ch = r.json(); ident = ch["id"].split("/")[-1]; ref = f"characters:character/{ident}"
    r = jo.api("hub", "PUT", f"/api/v1/campaigns/{cu}/character", json={"character_ref": ref}); rec.check("2e campagne: personnage assigne", r.status_code == 200, r.text[:200])
    g = mj.api("hub", "POST", f"/api/v1/campaigns/{cu}/sessions", json={"names": {"en": "S2"}, "scheduled_at": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()}).json()
    for st in ("open", "running"):
        g = mj.api("hub", "PATCH", "/api/v1/sessions/" + g["id"].split("/")[-1], json={"expected_version": g["version"], "state": st}).json()
    S = g["id"].split("/")[-1]; mj.forget(); jo.forget()
    jo.api("hub", "PUT", f"/api/v1/sessions/{S}/presence", json={"character_ref": ref}); mj.api("hub", "PUT", f"/api/v1/sessions/{S}/presence", json={})
    r = mj.api("table", "POST", f"/api/v1/sessions/{S}/table"); rec.check("2e campagne: table creee", r.status_code == 201, r.text[:200])
    hb = Heartbeat([(jo,S,ref),(mj,S,None)])
    hb.start()
    try:
        r = mj.api("table", "POST", f"/api/v1/sessions/{S}/agent-session", json={"operation_id": str(uuid.uuid4()), "lang": "fr"})
    finally:
        hb.stop = True
        hb.join(timeout=60)
    rec.check('2e campagne: présence maintenue pendant renouvellement JWT',not hb.is_alive() and hb.fail == 0,hb.fail)
    rec.check("2e campagne: session MJ IA liee (clients gm-agents/table couvrent la nouvelle campagne)", r.status_code in (200, 201) and r.json().get("status") == "ready", f"{r.status_code} {r.text[:200]}")
    if WITH_MEDIA:
        r = mj.api("media", "POST", "/api/v1/images", json={"image": {"type": "scene", "prompt": "tavern", "width": 512, "height": 512, "lang": "en"}, "campaign_ref": cid, "provider": "fake-image"})
        j = mj.api("media", "GET", "/api/v1/jobs/" + r.json()["id"].split("/")[1], params={"wait_seconds": 20}).json()
        a = j["asset_ids"][0].split("/")[1]
        f = mj.api("media", "GET", f"/api/v1/assets/{a}/file")
        rec.check("2e campagne: media sert l'asset (hub 403 sur une autre campagne n'est plus un 503 global)", f.status_code == 200, f"{f.status_code} {f.text[:150]}")
    return {"campaign": cid, "char": ident, "char_version": ch["version"], "session": S}

def archive_cycle(rec, W, X):
    """Archive -> restore sur une fiche libre (non engagee). Sonde aussi la fiche engagee dans une seance running (409 attendu)."""
    import httpx
    jo = W["jo"]; out = {}
    ver = jo.api("characters", "GET", f"/api/v1/characters/{W['char']}").json()["version"]
    r = jo.api("characters", "DELETE", f"/api/v1/characters/{W['char']}", json={"expected_version": ver, "operation_id": str(uuid.uuid4())})
    out["engaged_character_archive"] = [r.status_code, r.text[:160]]
    rec.note(f"SONDE archivage d'une fiche engagee dans une seance running -> HTTP {r.status_code} {r.text[:120]}")
    snap = httpx.get(url("rules", f"/api/v1/editions/{EDITION}/character-mechanics"), params={"lang": "en", "version": "1.2.0"}, verify=CA, timeout=30, trust_env=False).json()
    c = jo.api("characters", "POST", "/api/v1/characters", json={"name": "Tmp", "universe_ref": "codex:" + W["universe"], "campaign_ref": W["campaign"], "expected_version": 0,
               "operation_id": str(uuid.uuid4()), "choices": valid_choices(snap, "fighter", "human", "soldier")})
    rec.check("characters: fiche libre creee pour le cycle archive/restore", c.status_code in (200, 201), c.text[:200])
    ident = c.json()["id"].split("/")[-1]; ver = c.json()["version"]
    r = jo.api("characters", "DELETE", f"/api/v1/characters/{ident}", json={"expected_version": ver, "operation_id": str(uuid.uuid4())})
    out["archive"] = [r.status_code, r.text[:200]]
    rec.check("characters: archivage d'une fiche libre (DELETE)", r.status_code == 200 and r.json().get("archived") is True, out["archive"])
    r2 = jo.api("characters", "GET", f"/api/v1/characters/{ident}"); out["get_archived"] = r2.status_code
    rec.check("characters: fiche archivee introuvable (404)", r2.status_code == 404, r2.status_code)
    av = r.json().get("version", ver + 1)
    r3 = jo.api("characters", "POST", f"/api/v1/characters/{ident}/restore", json={"expected_version": av, "operation_id": str(uuid.uuid4())})
    out["restore"] = [r3.status_code, r3.text[:120]]
    rec.check("characters: restauration de la fiche", r3.status_code == 200, out["restore"])
    r4 = jo.api("characters", "GET", f"/api/v1/characters/{ident}"); out["get_restored"] = r4.status_code
    rec.check("characters: fiche restauree lisible a nouveau", r4.status_code == 200, r4.status_code)
    return out
