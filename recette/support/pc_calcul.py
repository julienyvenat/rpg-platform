"""PC de calcul simulé (GTX 1080 absente) pour les recettes de la musique générée (CDC « Musique générée en local »,
lot 4) et de la saisie vocale (CDC « Saisie vocale avec Whisper », lot 4).

Le serveur est le VRAI serveur GPU de rpg-media (`docker/gpu-worker`, `gpu_worker.app.create_app`) : ses routes, sa
validation, son verrou de la carte à priorité (la transcription en direct passe devant les images en attente, SV-10) et
sa réponse « saturated » bornée par le temps laissé (SV-11). Seuls les modèles sont simulés :

- musique : au lieu d'ACE-Step 1.5, un morceau synthétique de 3 min, comme ceux du banc du 22/12 (introduction plus
  douce, fondu et silence à la fin), dont le timbre dépend de la graine ; la boucle est préparée par le VRAI code du
  serveur (`gpu_worker.music.run`, puis `gpu_worker.loop`), avec la même seconde graine ;
- image : la carte occupée `IMAGE_SECONDS` (une vraie image en prend une vingtaine), ou la durée donnée dans le prompt
  (`secondes=8`, pour occuper la carte à la demande de la recette), puis un PNG d'un pixel ;
- transcription : au lieu de faster-whisper large-v3-turbo, `WHISPER_SECONDS` de calcul (p95 du banc du 26/12) et la
  phrase `SAID` « entendue » ; le nom propre y est entendu `HEARD` (« Corantin ») et corrigé seulement si le joueur le
  connaît, c'est-à-dire si un nom proche est dans le vocabulaire reçu, comme l'invite de Whisper (`initial_prompt`).

Lancé avec le Python de rpg-table (numpy, FastAPI, uvicorn).

    pc_calcul.py <port> <journal.jsonl>

Chaque appel est noté dans le journal, heure UTC en secondes : `{"kind": "music", "at", "seed", "prompt"}` (la recette
vérifie qu'aucune génération n'a lieu pendant une partie, MG-3), `{"kind": "image", "at", "end"}` et
`{"kind": "transcribe", "at", "end", "lang", "vocabulary"}` (ordre de passage sur la carte, noms connus reçus), et
l'arrivée de chaque demande d'image ou de transcription, `{"kind": "request", "at", "path"}` ; jamais l'audio.
"""
import difflib
import json
import re
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import uvicorn

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "rpg-media" / "docker" / "gpu-worker"))
from gpu_worker import loop, music  # noqa: E402
from gpu_worker.app import LoopNotFound, create_app  # noqa: E402

SEED_RETRY = 1_000_003  # même seconde graine que le serveur (gpu_worker/backend.py)
MODELS = {"music": "ACE-Step/Ace-Step1.5 (simulé)", "transcription": "large-v3-turbo (simulé)"}
IMAGE_SECONDS = 2.0
WHISPER_SECONDS = 0.65
HEARD = "Corantin"
SAID = {"fr": "Je demande au tavernier s'il a vu passer {name}.", "en": "I ask the innkeeper whether he saw {name}."}
PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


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


class Simulated:
    """Moteur du serveur GPU (contrat de `create_app`) dont les modèles sont simulés ; chaque appel au journal."""

    def __init__(self, journal: Path):
        self.journal = journal

    def note(self, **entry):
        with self.journal.open("a", encoding="utf-8") as out:
            out.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def models(self):
        return MODELS

    def music(self, prompt, bpm, seed, lyrics=None, vocal_language=None):
        if lyrics is not None:
            raise RuntimeError("chansons non simulées")
        self.note(kind="music", at=time.time(), seed=seed, prompt=prompt)
        with tempfile.TemporaryDirectory() as out:
            job = {"prompt": prompt, "bpm": bpm, "seeds": [seed, (seed + SEED_RETRY) % 2**31], "out": out}
            result = music.run(job, engine=(lambda: None, synth))
            if result.get("error") == "loop_not_found":
                raise LoopNotFound()
            return (Path(out) / "loop.wav").read_bytes(), result

    def image(self, prompt, width, height, seed):
        start, asked = time.time(), re.search(r"secondes=([\d.]+)", prompt)
        time.sleep(float(asked.group(1)) if asked else IMAGE_SECONDS)
        self.note(kind="image", at=start, end=time.time())
        return PNG

    def decode(self, audio):
        """Durée lue dans l'en-tête d'un WAV, sinon au débit par défaut de MediaRecorder (128 kbit/s) ; pas d'échantillons :
        le modèle simulé n'écoute pas."""
        if audio[:4] == b"RIFF" and audio[8:12] == b"WAVE":
            rate, channels, bits = (int.from_bytes(audio[at:at + size], "little") for at, size in ((24, 4), (22, 2), (34, 2)))
            return None, (len(audio) - 44) / max(1, rate * channels * bits // 8)
        return None, len(audio) / 16000

    def transcription_seconds(self):
        return 1.0  # Whisper chargé, comme le vrai moteur

    def transcribe(self, _samples, lang, vocabulary):
        start = time.time()
        time.sleep(WHISPER_SECONDS)
        known = difflib.get_close_matches(HEARD, vocabulary, n=1, cutoff=0.8)
        self.note(kind="transcribe", at=start, end=time.time(), lang=lang, vocabulary=vocabulary)
        return SAID[lang].format(name=known[0] if known else HEARD)


def serve(port: int, journal: Path):
    backend = Simulated(journal)
    app = create_app(backend)

    @app.middleware("http")
    async def arrival(request, call_next):
        if request.url.path in ("/image", "/transcribe"):  # avant le verrou : l'ordre d'arrivée, pas de passage
            backend.note(kind="request", at=time.time(), path=request.url.path)
        return await call_next(request)

    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    serve(int(sys.argv[1]), Path(sys.argv[2]))
