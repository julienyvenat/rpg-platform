"""PC de calcul simulé (GTX 1080 absente) pour la recette de la musique générée (CDC « Musique générée en local »,
lot 4) : le contrat `GET /health` et `POST /music` du vrai serveur GPU (rpg-media `docker/gpu-worker`, docs/music.md).

Seul le modèle est simulé : au lieu d'ACE-Step 1.5, un morceau synthétique de 3 min, comme ceux du banc du 22/12
(introduction plus douce, fondu et silence à la fin), dont le timbre dépend de la graine. La boucle est préparée par le
VRAI code du serveur (`gpu_worker.music.run`, puis `gpu_worker.loop` : coupe, fondu, vérification de la jointure, WAV
32 kHz), avec la même seconde graine. Lancé avec le Python de rpg-table (numpy, dépendance de la table).

    pc_calcul.py <port> <journal.jsonl>

Chaque appel à `/music` est noté dans le journal (`{"at", "seed", "prompt"}`, heure UTC en secondes) : la recette
vérifie ainsi qu'aucune génération n'a lieu pendant une partie (MG-3).
"""
import json
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "rpg-media" / "docker" / "gpu-worker"))
from gpu_worker import loop, music  # noqa: E402

SEED_RETRY = 1_000_003  # même seconde graine que le serveur (gpu_worker/backend.py)
MODEL = "ACE-Step/Ace-Step1.5 (simulé)"


def synth(_model, prompt, bpm, seed):
    """3 min stéréo à 32 kHz : 6 s de silence puis une introduction plus douce de 12 s, un accord par mesure (4
    accords, timbre tiré de la graine) et un léger souffle, enfin un fondu de 10 s et 2 s de silence."""
    sr, rng = loop.SAMPLE_RATE, np.random.default_rng(seed)
    t = np.arange(int(music.REQUEST_S * sr)) / sr
    beat = 60.0 / (bpm or 72)
    base = 110.0 * 2 ** (rng.integers(0, 12) / 12)
    harmonics = rng.uniform(0.2, 0.6, 4)
    chord = (t // (4 * beat)).astype(int) % 4
    root = base * np.array([1.0, 4 / 3, 3 / 2, 5 / 4])[chord]
    signal = sum(h / (k + 1) * np.sin(2 * np.pi * root * (k + 1) * t) for k, h in enumerate(harmonics))
    signal = signal + 0.02 * rng.standard_normal(len(t))
    envelope = np.ones_like(t)
    envelope[t < 6] = 0
    envelope[(t >= 6) & (t < 18)] = 0.15
    envelope[t > 168] = np.clip((178 - t[t > 168]) / 10, 0, 1)
    left = 0.3 * signal * envelope
    return np.stack([left, 0.9 * left]), sr


class Handler(BaseHTTPRequestHandler):
    log_path: Path

    def log_message(self, *args):
        pass

    def reply(self, status, body, mime="application/json", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path != "/health":
            return self.reply(404, b"{}")
        self.reply(200, json.dumps({"status": "ok", "busy": False, "models": {"music": MODEL}}).encode())

    def do_POST(self):
        if self.path != "/music":
            return self.reply(404, b"{}")
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        seed = int(body["seed"])
        with self.log_path.open("a", encoding="utf-8") as log:
            log.write(json.dumps({"at": time.time(), "seed": seed, "prompt": body["prompt"]}) + "\n")
        with tempfile.TemporaryDirectory() as out:
            job = {"prompt": body["prompt"], "bpm": body.get("bpm"), "seeds": [seed, (seed + SEED_RETRY) % 2**31],
                   "out": out}
            result = music.run(job, engine=(lambda: None, synth))
            if result.get("error"):
                return self.reply(409, json.dumps({"error": result["error"]}).encode())
            audio = (Path(out) / "loop.wav").read_bytes()
        headers = {"X-Music-Seed": str(result["seed"])}
        headers.update({"X-Loop-" + name: f"{result[key]:.3f}" for name, key in (
            ("Seconds", "duration_s"), ("Start", "start_s"), ("Cut", "cut_s"), ("Jump-Db", "jump_db"),
            ("Similarity", "similarity"))})
        self.reply(200, audio, "audio/wav", headers)


if __name__ == "__main__":
    Handler.log_path = Path(sys.argv[2])
    HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
