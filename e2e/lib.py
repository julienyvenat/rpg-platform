"""Client minimal de la pile de test rpgplat-test (HTTPS via Traefik de test, 127.0.0.1:18443).
Aucun secret n'est journalise : mots de passe lus dans .local/e2e-users.json (600, hors git)."""
import json, socket, ssl, time, os, uuid
from pathlib import Path
import httpx

ROOT = Path(os.environ.get('RPG_E2E_ROOT', str(Path(__file__).resolve().parents[2] / 'rpg-platform-test'))).resolve()
if ROOT.name != 'rpg-platform-test':
    raise RuntimeError('E2E requires the explicitly isolated rpg-platform-test directory')
PORT = int(os.environ.get('LOCAL_HTTPS_PORT', '18443'))
if PORT != 18443:
    raise RuntimeError('E2E only targets loopback test TLS on port18443')
WITH_MEDIA = os.environ.get("RPG_E2E_WITH_MEDIA", "0") == "1"
DOMAIN = "jdr.test"
CA = str(ROOT / ".local/tls/ca.pem")

_orig = socket.getaddrinfo
def _gai(host, port, *a, **k):
    if isinstance(host, str) and host.endswith("." + DOMAIN):
        host = "127.0.0.1"
    return _orig(host, port, *a, **k)
socket.getaddrinfo = _gai

def origin(svc): return f"https://{svc}.{DOMAIN}"
def url(svc, path=""): return f"https://{svc}.{DOMAIN}:{PORT}{path}"
def users(): return json.loads((ROOT / ".local/e2e-users.json").read_text())

class Hub:
    """Session hub d'un utilisateur humain (cookie + CSRF) et emission de jetons par audience."""
    def __init__(self, name):
        self.name = name
        self.c = httpx.Client(verify=CA, timeout=60, trust_env=False)
        for attempt in range(6):   # Traefik limite le login (10/min, rafale 5, IP source unique)
            r = self.c.post(url("hub", "/api/v1/auth/login"), headers={"Origin": origin("hub")},
                            json={"username": name, "password": users()[name]})
            if r.status_code != 429: break
            time.sleep(float(r.headers.get("Retry-After", 15)) + 1)
        r.raise_for_status()
        self.csrf = r.json()["csrf_token"]; self.user = r.json()["user"]
        self.sub = self.user["id"]
        self._tok = {}
    def forget(self): self._tok = {}
    def token(self, aud):
        t = self._tok.get(aud)
        if t and t[1] > time.time() + 60: return t[0]
        r = self.c.post(url("hub", "/api/v1/auth/token"), headers={"Origin": origin("hub"), "X-CSRF-Token": self.csrf},
                        json={"audience": aud})
        r.raise_for_status()
        j = r.json(); self._tok[aud] = (j["access_token"], time.time() + j.get("expires_in", 900))
        return j["access_token"]
    def api(self, svc, method, path, aud=None, **kw):
        h = {"Authorization": "Bearer " + self.token(aud or f"rpg-{svc}"), **kw.pop("headers", {})}
        deadline = time.monotonic()+310
        while True:
            result = self.c.request(method, url(svc, path), headers=h, **kw)
            # A newly created campaign may not be in a cached five-minute service JWT.
            # Retry the same idempotent request until normal renewal, never rewrite grants.
            creation = svc == 'characters' and method == 'POST' and path == '/api/v1/characters'
            binding = svc == 'table' and method == 'POST' and path.endswith('/agent-session')
            transient = result.status_code == 503 or binding and result.status_code == 404
            if not transient or not (creation or binding) or time.monotonic() >= deadline:
                return result
            time.sleep(5)
