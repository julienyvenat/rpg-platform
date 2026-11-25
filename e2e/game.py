"""La partie : WS table (joueur + MJ), tours IA via POST /actions, mesure des temps, collecte des evenements."""
import json, ssl, threading, time, uuid, queue
from websockets.sync.client import connect
from lib import *

class WsClient(threading.Thread):
    """Client WS Bearer (backend, sans Origin navigateur), sous-protocole rpg-table.v1."""
    def __init__(self, hub, session, label):
        super().__init__(daemon=True)
        self.hub, self.session, self.label = hub, session, label
        self.events = []; self.lock = threading.Lock(); self.stop = False; self.ready = threading.Event(); self.error = None
    def run(self):
        ctx = ssl.create_default_context(cafile=CA)
        try:
            with connect(f"wss://table.{DOMAIN}:{PORT}/api/v1/sessions/{self.session}/ws", ssl=ctx,
                         additional_headers={"Authorization": "Bearer " + self.hub.token("rpg-table")},
                         subprotocols=["rpg-table.v1"], open_timeout=20, max_size=2**22) as ws:
                ws.send(json.dumps({"v": 1, "type": "resume", "request_id": str(uuid.uuid4()), "payload": {"after_seq": 0, "lang": "fr"}}))
                last_ping = time.time()
                while not self.stop:
                    try:
                        m = ws.recv(timeout=1)
                    except TimeoutError:
                        if time.time() - last_ping > 20:
                            ws.send(json.dumps({"v": 1, "type": "ping", "request_id": str(uuid.uuid4()), "payload": {}})); last_ping = time.time()
                        continue
                    ev = json.loads(m); ev["_t"] = time.time()
                    with self.lock: self.events.append(ev)
                    if ev.get("type") == "session.ready": self.ready.set()
        except Exception as e:
            self.error = f"{type(e).__name__}: {e}"; self.ready.set()
    def snapshot(self):
        with self.lock: return list(self.events)

def action_turn(jo, session, char_ref, text, timeout=150):
    base = f"/api/v1/sessions/{session}"
    op = str(uuid.uuid4()); t0 = time.time()
    r = jo.api("table", "POST", base + "/actions", json={"operation_id": op, "character_ref": char_ref, "text": text, "lang": "fr"})
    if r.status_code != 202:
        return {"text": text, "http": r.status_code, "error": r.text[:300], "seconds": time.time() - t0}
    aid = r.json()["action_id"]; t_accept = time.time() - t0
    last = None
    while time.time() - t0 < timeout:
        v = jo.api("table", "GET", base + "/actions/" + aid.removeprefix("action/"))
        last = v.json() if v.status_code == 200 else {"status": f"http{v.status_code}"}
        if last.get("status") in ("completed", "failed", "cancelled", "uncertain"): break
        time.sleep(0.4)
    return {"text": text, "action_id": aid, "status": last.get("status"), "seconds": round(time.time() - t0, 2),
            "accept_seconds": round(t_accept, 3), "view": last}


class Heartbeat(threading.Thread):
    """La presence hub expire apres 90 s sans heartbeat (PUT presence) : le client UI le fait, le scenario aussi."""
    def __init__(self, users):
        super().__init__(daemon=True); self.users = users; self.stop = False; self.fail = 0
    def run(self):
        while not self.stop:
            for hub, session, ref in self.users:
                try:
                    r = hub.api("hub", "PUT", f"/api/v1/sessions/{session}/presence", json={"character_ref": ref} if ref else {})
                    if r.status_code not in (200, 204): self.fail += 1
                except Exception: self.fail += 1
            for _ in range(25):
                if self.stop: return
                time.sleep(1)
