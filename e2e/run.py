#!/usr/bin/env python3
"""Partie de bout en bout (pile de TEST rpgplat-test). Usage : python3 e2e/run.py  -> results/<horodatage>/"""
import sys, json, time, uuid, re, collections, subprocess, statistics
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from rec import Rec
from world import *
from game import *
from extras import *

TURNS = [
 "Je pousse la porte du Flacon rouille et je regarde autour de moi : que vois-je dans cette taverne ?",
 "Je m'approche du comptoir et je demande a l'aubergiste qui est le videur qui garde la porte de la cave.",
 "Je vais voir Brakka le videur et je lui demande poliment de me laisser descendre a la cave.",
 "J'essaie de le convaincre avec un discours charmeur et une piece d'or : je fais un jet de Charisme (Persuasion).",
 "Brakka refuse et me menace. Je degaine mon epee et j'attaque Brakka ! Lance l'initiative et mon jet d'attaque.",
 "J'attaque Brakka de nouveau avec mon epee.",
 "Je frappe encore Brakka et je lance mon jet de degats.",
 "Brakka est a terre ou en fuite : je reprends mon souffle et je fouille la zone devant la porte de la cave.",
 "Je descends a la cave avec prudence et je decris ce que je decouvre.",
 "Je remonte au comptoir et je commande a boire a l'aubergiste en lui racontant la bagarre.",
]

def main():
    rec = Rec(); out = ROOT / "e2e/results" / time.strftime("%Y%m%d-%H%M%S"); out.mkdir(parents=True)
    rec.out = out
    t_start = time.time(); since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t_start))
    action_timeout = 150
    if not WITH_MEDIA:
        probe = sh(shlex.join(RUNTIME_PROBE))
        config = json.loads(probe.stdout) if probe.returncode == 0 else {}
        table_probe = sh(shlex.join(TABLE_RUNTIME_PROBE))
        table_config = json.loads(table_probe.stdout) if table_probe.returncode == 0 else {}
        config['table_turn_timeout_s'] = table_config.get('turn_timeout_s')
        action_timeout = table_config.get('turn_timeout_s', 120) + 30
        rec.data['runtime'] = config
        valid = probe.returncode == 0 and table_probe.returncode == 0 and 30 <= table_config.get('turn_timeout_s',0) <= 240 and config.get('free_only') is True and config.get('media_mode') == 'off'
        rec.check('livraison: serveur gratuit strict et texte seul',valid,config)
        if not valid:
            (out/'results.json').write_text(json.dumps({'checks':rec.checks,'data':rec.data},indent=2))
            return 1
    W = build_world(rec); mj, jo = W["mj"], W["jo"]; S = W["session"]; base = "/api/v1/sessions/" + S
    t_world = time.time() - t_start
    r = mj.api("table", "POST", base + "/table"); rec.check("table: table creee par le MJ", r.status_code == 201, r.text[:200])
    # The human GM prepares real tokens; the engine only starts combat on these tokens.
    for ref, name, x in ((W['char_ref'], 'Thorgar', 1), ('codex:'+W['npc_id'], 'Brakka', 3)):
        snap=mj.api('table','GET',base+'/state').json()
        placed=mj.api('table','POST',base+'/tokens',json={'operation_id':str(uuid.uuid4()),
            'expected_version':snap['version'],'source_ref':ref,'name':{'en':name},'x':x,'y':1,'visibility':'public'})
        rec.check('table: pion prepare par le MJ '+name,placed.status_code==200,placed.text[:200])
    r = mj.api("table", "POST", base + "/agent-session", json={"operation_id": str(uuid.uuid4()), "lang": "fr"})
    rec.check("table->gm-agents: session MJ IA liee (roster reel, characters via MCP)", r.status_code in (200, 201) and r.json().get("status") == "ready", r.text[:300])
    gm = r.json().get("gm_session_id")
    wsj, wsm = WsClient(jo, S, "joueur"), WsClient(mj, S, "mj"); wsj.start(); wsm.start(); wsj.ready.wait(20); wsm.ready.wait(20)
    rec.check("table: WebSocket joueur + MJ (Bearer, rpg-table.v1)", wsj.error is None and wsm.error is None, f"{wsj.error} {wsm.error}")
    hb = Heartbeat([(jo, S, W["char_ref"]), (mj, S, None)]); hb.start()
    turns = []
    for i, text in enumerate(TURNS, 1):
        n0 = len(wsj.snapshot()); nm0 = len(wsm.snapshot()); ts0 = time.time()
        t = action_turn(jo, S, W["char_ref"], text, timeout=action_timeout); time.sleep(1.5)
        evs = wsj.snapshot()[n0:]; t["n"] = i; t["t0"] = ts0; t["t1"] = time.time()
        t["events"] = dict(collections.Counter(e["type"] + (":" + e["payload"].get("event", "") if e["type"] == "agent.event" else "") for e in evs))
        t["narration"] = [json.dumps(e["payload"].get("data", {}), ensure_ascii=False)[:600] for e in evs if e["type"] == "agent.narration"]
        t["errors"] = [e.get("payload", {}).get("data", {})
                       for e in evs if e["type"] == "agent.error"]
        t["gm_errors"] = [e.get("payload", {}).get("data", {}).get("error", {})
                          for e in wsm.snapshot()[nm0:] if e["type"] == "agent.error"]
        t["gm_refusals"] = [e.get("payload", {}).get("data", {})
                            for e in wsm.snapshot()[nm0:] if e["type"] == "agent.resolution.refused"]
        t["view"] = {k: v for k, v in (t.get("view") or {}).items() if k in ("status", "error_code", "gm_turn_id")}
        if t.get('action_id') and t.get('status') == 'completed':
            mj.api('table','POST',base+'/actions/'+t['action_id'].removeprefix('action/')+'/events/refresh')
        turns.append(t)
        rec.check(f"tour {i}: termine 'completed' ({t['seconds']} s)", t.get("status") == "completed", f"{t.get('status')} {t.get('error','')} {t.get('view')} {t.get('gm_errors', [])}")
    rec.data["turns"] = turns
    time.sleep(6)
    for turn in turns[-3:]:
        if turn.get('action_id'):
            mj.api('table','POST',base+'/actions/'+turn['action_id'].removeprefix('action/')+'/events/refresh')
    time.sleep(1)
    allev = wsj.snapshot()
    private_media=[e for e in wsm.snapshot() if e['type']=='agent.media.failed']
    if WITH_MEDIA:
        rec.check('D8: echec media tardif visible au MJ',bool(private_media))
    else:
        rec.check('texte seul: aucun événement de génération média',not any(e['type'] in ('agent.media.requested','agent.media.failed','scene.ready','audio.ready') for e in wsm.snapshot()+allev))
    rec.check('D8: echec media absent du flux joueur',not any(e['type']=='agent.media.failed' for e in allev))
    types = collections.Counter(e["type"] for e in allev)
    rec.data["ws_event_types"] = dict(types)
    rolls = [e for e in allev if "roll" in e["type"]]
    rec.check("combat: au moins un jet de des (evenement roll.*) diffuse a la table", len(rolls) >= 1, dict(types))
    combat_updates = [e for e in allev if e['type']=='state.updated' and e.get('payload',{}).get('state',{}).get('combat')]
    rec.check('combat suivi cote table: state.updated contient le combat autoritaire',bool(combat_updates),dict(types))
    rec.data['combat_updates'] = [{'event_id':e.get('event_id'),'seq':e.get('seq'),
        'round':e['payload']['state']['combat'].get('round'),
        'order':e['payload']['state']['combat'].get('order')} for e in combat_updates]
    snap = mj.api("table", "GET", base + "/state").json(); rec.data["table_state_after"] = {k: snap.get(k) for k in ("phase", "combat", "tokens", "version")}
    # etat de la fiche apres combat
    ch = jo.api("characters", "GET", f"/api/v1/characters/{W['char']}").json()
    rec.data["character_after"] = {k: ch.get(k) for k in ("version", "state")}
    # journal du hub
    time.sleep(8)
    r = mj.api("hub", "GET", f"/api/v1/sessions/{S}/journal", params={"limit": 200})
    j = r.json() if r.status_code == 200 else {}
    items = j.get("items", []); jt = collections.Counter(x["type"] for x in items)
    rec.data["journal_types"] = dict(jt); rec.data["journal_total"] = j.get("total")
    rec.check("hub: journal de partie alimente par table (narration/jets)", r.status_code == 200 and len(items) >= 10, f"{r.status_code} {dict(jt)}")
    md = mj.api("hub", "GET", f"/api/v1/sessions/{S}/journal.md")
    rec.check("hub: export Markdown du journal", md.status_code == 200 and len(md.text) > 200, md.status_code)
    (out / "journal.md").write_text(md.text)
    X = second_campaign(rec, W); rec.data['second_campaign'] = X
    rec.data['archive_cycle'] = archive_cycle(rec, W, X)
    if WITH_MEDIA:
        # media : fournisseurs reels (attendu: refus catalogue) puis fixtures
        media = {}
        for kind, body, prov in (("images", {"image": {"type": "scene", "prompt": "A smoky harbor tavern, warm lantern light, fantasy illustration", "width": 512, "height": 512, "lang": "en"}}, "fake-image"),
                                 ("speech", {"speech": {"text": "Bienvenue au Flacon rouille.", "lang": "fr"}}, "fake-speech")):
            for label, extra in (("fournisseur reel OpenRouter", {}), ("fixture " + prov, {"provider": prov})):
                b2 = json.loads(json.dumps(body))
                if prov == "fake-speech" and extra: b2["speech"]["format"] = "wav"
                r = mj.api("media", "POST", "/api/v1/" + kind, json={**b2, "campaign_ref": W["campaign"], **extra})
                if r.status_code != 202:
                    media[f"{kind}/{label}"] = {"http": r.status_code, "body": r.text[:200]}; continue
                jid = r.json()["id"].split("/")[1]; t0 = time.time()
                v = mj.api("media", "GET", "/api/v1/jobs/" + jid, params={"wait_seconds": 30}).json()
                media[f"{kind}/{label}"] = {"status": v["status"], "error_code": v["error_code"], "provider": v["provider"], "model": v["model"], "assets": v["asset_ids"], "seconds": round(time.time() - t0, 2)}
                if v["asset_ids"]:
                    a = v["asset_ids"][0].split("/")[1]
                    f = mj.api("media", "GET", f"/api/v1/assets/{a}/file"); media[f"{kind}/{label}"]["file"] = {"http": f.status_code, "bytes": len(f.content), "ctype": f.headers.get("content-type")}
        rec.data["media"] = media
        rec.check("media: image generee (fixture fake-image) et fichier servi", media.get("images/fixture fake-image", {}).get("status") == "done" and media["images/fixture fake-image"].get("file", {}).get("http") == 200, media)
        rec.check("media: voix generee (fixture fake-speech) et fichier servi", media.get("speech/fixture fake-speech", {}).get("status") == "done" and media["speech/fixture fake-speech"].get("file", {}).get("http") == 200, media)
        rec.product('media: image reelle OpenRouter (modele gratuit)', media.get('images/fournisseur reel OpenRouter', {}).get('status') == 'done', media.get('images/fournisseur reel OpenRouter'))
        rec.product('media: voix reelle OpenRouter', media.get('speech/fournisseur reel OpenRouter', {}).get('status') == 'done', media.get('speech/fournisseur reel OpenRouter'))
        mj_media_events = [e["type"] for e in allev if e["type"] in ("scene.ready", "audio.ready", "map.updated")]
        rec.data["table_media_events"] = mj_media_events
    else:
        r = mj.api('media','GET','/api/v1/assets',params={'campaign_ref':W['campaign']})
        rec.check('media: lecture seule du catalogue, sans génération',r.status_code==200,r.status_code)
        rec.data['media_mode'] = 'off'
    # cout et budget gm-agents
    s = mj.api("gm-agents", "GET", f"/api/v1/sessions/{gm}", aud="rpg-gm-agents")
    rec.data["gm_session"] = s.json() if s.status_code == 200 else {"http": s.status_code}
    wsj.stop = wsm.stop = hb.stop = True
    rec.data['heartbeat_failures'] = hb.fail
    # logs de chaque service depuis le debut du run
    logs = {}
    for svc in ("hub", "rules", "characters", "codex", "media", "table", "gm-agents", "postgres", "traefik-test"):
        r = sh(f"docker logs --since {since} {PROJECT}-{'rpg-' if svc != 'traefik-test' else ''}{svc}-1")
        txt = r.stdout + r.stderr; logs[svc] = txt
        (out / f"log-{svc}.txt").write_text(txt)
    def count(svc, pat): return len(re.findall(pat, logs[svc]))
    ga = logs["gm-agents"]
    tools = collections.Counter((m.group(2), m.group(1), m.group(3)) for m in re.finditer(r'"tool": "([^"]+)", "upstream": "([^"]+)", "role": "[^"]*", "ok": (true|false)', ga))
    if not WITH_MEDIA:
        rec.check('texte seul: aucun POST de génération dans les logs media',not any('"method": "POST"' in line and re.search(r'/api/v1/(images|speech)',line) for line in logs['media'].splitlines()))
        rec.check('gratuit strict: coût de session nul',rec.data['gm_session'].get('spent_eur') == 0,rec.data['gm_session'].get('spent_eur'))
        calls = [json.loads(line) for line in ga.splitlines() if '"event": "tool.call"' in line]
        rec.check('texte seul: aucun appel generate_image/generate_speech',not any(c.get('tool') in ('generate_image','generate_speech') for c in calls))
    rec.data["gm_agents_tool_calls"] = {f"{u}:{t}:ok={o}": n for (u, t, o), n in tools.items()}
    proof = {
      "hub": count("hub", r'"method": "POST"') , "rules": count("rules", r'"route": "/mcp"|/api/v1/editions'), "characters": count("characters", r'"route": "/mcp"'),
      "codex": count("codex", r'"route": "/api/v1/(universes|entities)|"route": "/mcp"'), "media": count("media", r'/api/v1/(images|speech|jobs|assets)'), "table": count("table", r'/actions|/ws|agent-session'),
      "gm-agents": count("gm-agents", r'turn\.|/turns'), "postgres": count("postgres", r'connection authorized'), "traefik": count("traefik-test", r'GET|POST|PUT')}
    rec.data["log_hits"] = proof
    for svc in ("hub", "rules", "characters", "codex", "media", "table", "gm-agents", "postgres"):
        rec.check(f"logs: {svc} sollicite (>=1 trace)", proof[svc] >= 1, proof)
    import datetime as _dt
    def ts(l):
        m = re.match(r'\{"timestamp": "([^"]+)"', l)
        if not m: return None
        try: return _dt.datetime.fromisoformat(m.group(1).replace('Z', '+00:00')).timestamp()
        except Exception: return None
    gl = [(ts(l), l) for l in logs["gm-agents"].splitlines() if '"event": "tool.call"' in l]
    for t in turns:
        c = collections.Counter(); lore_ok = 0
        for tt, l in gl:
            if tt and t["t0"] <= tt <= t["t1"] + 1 and not json.loads(l).get("cached", False):
                m = re.search(r'"tool": "([^"]+)", "upstream": "([^"]+)"', l)
                if m: c[m.group(2) + ":" + m.group(1)] += 1
                event = json.loads(l)
                if t["t0"] <= tt <= t["t1"] and event.get("upstream") == "codex" and event.get("tool") == "search_lore" and event.get("ok") is True:
                    lore_ok += 1
        t["tool_calls"] = dict(c)
        t["successful_lore_reads"] = lore_ok
    rec.data['authority_reads_per_turn'] = [t['tool_calls'].get('characters:get_character_authority', 0) for t in turns]
    rec.data['successful_lore_reads_per_turn'] = [t['successful_lore_reads'] for t in turns]
    rec.check('D4: codex lu avec succès dans chaque tour joueur', len(turns)==10 and all(t['successful_lore_reads']>=1 for t in turns),rec.data['successful_lore_reads_per_turn'])
    rec.data["get_character_per_turn"] = [t["tool_calls"].get("characters:get_character", 0) for t in turns]
    rec.check('D6: au plus4lectures completes par tour (hors metadata fraiches)', all(n<=4 for n in rec.data['get_character_per_turn']), rec.data['get_character_per_turn'])
    lat = [t["seconds"] for t in turns if t.get("status") == "completed"]
    if lat:
        ls = sorted(lat); rec.data["latency"] = {"n": len(ls), "min": ls[0], "median": round(statistics.median(ls), 3), "max": ls[-1], "mean": round(sum(ls)/len(ls), 2)}
    rec.data["world_setup_seconds"] = round(t_world, 1); rec.data["total_seconds"] = round(time.time() - t_start, 1)
    rec.data["ids"] = {k: v for k, v in W.items() if isinstance(v, str)}
    (out / "results.json").write_text(json.dumps({"checks": rec.checks, "notes": rec.notes, "data": rec.data}, indent=1, ensure_ascii=False, default=str))
    print('PRODUCT BLOCKED', sum(c['ok'] is None for c in rec.checks))
    print("RESULTS", out); print(json.dumps(rec.data.get("latency")), "PASS", sum(c["ok"] is True for c in rec.checks), "FAIL", sum(c["ok"] is False for c in rec.checks))

    if any(c['ok'] is False for c in rec.checks):
        return 1
    if any(c['ok'] is None for c in rec.checks):
        return 2
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
