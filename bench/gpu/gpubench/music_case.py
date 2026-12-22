"""Exécute un cas du banc musique dans un processus dédié : génération, cohabitation avec la voix ou intelligibilité.

Comme pour les autres bancs, le processus se termine après le cas : la VRAM est rendue avant le suivant et un
plantage n'arrête pas le banc. Les morceaux sont écrits en Ogg Vorbis dans `audio/<cas>/` pour l'écoute (MG-5),
avec un extrait de la jointure de chaque boucle (MG-8).

`--simulate` remplace les modèles par un moteur déterministe sans GPU ni dépendance : la CI fait tourner tout le
kit ainsi (orchestration, rapport), sans rien télécharger ni écrire d'audio.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

from . import music_config as mc
from . import wer
from .vram import PeakSampler, query_used_mib


def _is_oom(exc: BaseException) -> bool:
    return "out of memory" in str(exc).lower() or type(exc).__name__ == "OutOfMemoryError"


def _failure(exc: BaseException) -> dict:
    return {"status": "oom" if _is_oom(exc) else "error", "error": f"{type(exc).__name__}: {exc}"[:2000],
            "traceback": traceback.format_exc()[-4000:]}


DOWNLOAD_ATTEMPTS = 4
VRAM_MARGIN_BYTES = 256 * 1024 * 1024


def _timed(fn, *args, **kwargs):
    start = time.perf_counter()
    value = fn(*args, **kwargs)
    return value, time.perf_counter() - start


# --- Moteurs -----------------------------------------------------------------------------------------------------


class RealEngine:
    """ACE-Step 1.5 (en processus), ACE Music v1 Flash (sa commande), Qwen3-TTS et faster-whisper sur la vraie carte."""

    def __init__(self, cache: Path, device: str = "cuda") -> None:
        self.cache = cache
        self.device = device
        self._capped = False

    def _cap_vram(self) -> None:
        """Sous Windows (WDDM), un dépassement de la carte ne lève pas d'erreur : il déborde en mémoire partagée et
        tout devient des centaines de fois plus lent (cohabitation du 22/12 : 12,6 Go alloués sur 8, 3 h perdues).
        On limite le processus à la VRAM libre au premier chargement, moins une marge pour la mémoire CUDA hors de
        l'allocateur de PyTorch : un manque de mémoire redevient une erreur mesurée. Flash tourne dans sa propre
        commande : ce processus n'y ouvre pas de contexte CUDA."""
        if self.device != "cuda" or self._capped:
            return
        import torch

        free, total = torch.cuda.mem_get_info()
        torch.cuda.set_per_process_memory_fraction(max(free - VRAM_MARGIN_BYTES, 0) / total)
        self._capped = True

    def vram(self) -> int | None:
        return query_used_mib()

    # Téléchargement (hors mesure, premier lancement seulement) : révisions figées dans music_config. Une coupure du
    # CDN (Flash, 22/12) est reprise : les fichiers déjà complets ne sont pas retéléchargés.
    def download(self, engine: str) -> Path:
        for attempt in range(1, DOWNLOAD_ATTEMPTS + 1):
            try:
                return self._download(engine)
            except Exception as exc:  # noqa: BLE001 - erreurs réseau de huggingface_hub, de types variés
                if attempt == DOWNLOAD_ATTEMPTS:
                    raise
                print(f"téléchargement {engine} interrompu ({type(exc).__name__}: {exc}), essai {attempt + 1}",
                      flush=True)
                time.sleep(30 * attempt)
        raise AssertionError("inaccessible")

    def _download(self, engine: str) -> Path:
        from huggingface_hub import snapshot_download

        model = mc.MODELS[engine]
        target = self.cache / engine
        if engine == "ace15":
            # ACE-Step exige le LM 1.7B dans le modèle principal ; sans lui, il retélécharge tout le dépôt sans révision figée.
            snapshot_download(model["repo"], revision=model["revision"], local_dir=target,
                              allow_patterns=["config.json", "vae/*", "Qwen3-Embedding-0.6B/*", "acestep-v15-turbo/*",
                                              "acestep-5Hz-lm-1.7B/*"])
            snapshot_download(model["lm_repo"], revision=model["lm_revision"], local_dir=target / "acestep-5Hz-lm-0.6B")
        else:
            snapshot_download(model["repo"], revision=model["revision"], local_dir=target,
                              allow_patterns=["config.json", "lm/*", "dit/*", "decoder/*"])
        return target

    def license_card(self, engine: str) -> str | None:
        """Licence déclarée aujourd'hui par la fiche Hugging Face, comparée à celle vérifiée dans music_config."""
        from huggingface_hub import model_info

        model = mc.MODELS[engine]
        info = model_info(model["repo"], revision=model["revision"])
        return (info.card_data or {}).get("license") if info.card_data else None

    # ACE-Step 1.5.
    def load(self, case: dict, path: Path):
        if case["engine"] == "flash":
            return {"engine": "flash", "path": path}
        self._cap_vram()
        os.environ["ACESTEP_CHECKPOINTS_DIR"] = str(path)
        if case.get("dtype") == "bfloat16":
            # ACE-Step choisit le fp16 sous la capacité 8.0 ; le bf16 y est émulé par PyTorch (plus lent, sans NaN).
            # Seuls le DiT et l'encodeur de texte passent en bf16 : le décodeur audio garde le fp16 (memory_utils
            # importe la fonction par son nom), qui n'a pas produit de NaN au banc du 22/12.
            from acestep import gpu_config

            gpu_config.cuda_supports_bfloat16 = lambda *args, **kwargs: True
        from acestep.handler import AceStepHandler
        from acestep.llm_inference import LLMHandler

        dit = AceStepHandler()
        message, ok = dit.initialize_service(project_root=str(path), config_path="acestep-v15-turbo",
                                             device=self.device, offload_to_cpu=case["offload"])
        if not ok:
            raise RuntimeError(f"ACE-Step 1.5 ne se charge pas : {message}"[:1500])
        llm = None
        if case["lm"]:
            llm = LLMHandler()
            # Le moteur vLLM exige Triton (capacité 7.0 et plus) : PyTorch simple sur Pascal.
            message, ok = llm.initialize(checkpoint_dir=str(path), lm_model_path=case["lm"], backend="pt",
                                         device=self.device, offload_to_cpu=case["offload"])
            if not ok:
                raise RuntimeError(f"modèle de langue {case['lm']} : {message}"[:1500])
        self._sync()
        return {"engine": "ace15", "dit": dit, "llm": llm, "dtype": str(getattr(dit, "dtype", None))}

    def generate(self, handle: dict, item: dict, duration: float):
        """(audio (canaux, échantillons) float32, fréquence) ; une erreur de la bibliothèque devient une exception."""
        if handle["engine"] == "flash":
            return self._generate_flash(handle, item, duration)
        from acestep.inference import GenerationConfig, GenerationParams, generate_music

        lyrics = item.get("lyrics")
        params = GenerationParams(caption=item["caption"], lyrics=lyrics or "[Instrumental]",
                                  instrumental=not lyrics, vocal_language=item.get("lang", "unknown"),
                                  bpm=item.get("bpm"), duration=duration, inference_steps=8, shift=3.0,
                                  seed=item["seed"], thinking=handle["llm"] is not None,
                                  use_cot_caption=False, use_cot_language=False)
        config = GenerationConfig(batch_size=1, use_random_seed=False, seeds=[item["seed"]])
        result = generate_music(handle["dit"], handle["llm"], params, config, save_dir=None)
        self._sync()
        if not result.success or not result.audios:
            raise RuntimeError(f"génération refusée : {result.error or result.status_message}"[:1500])
        audio = result.audios[0]
        return audio["tensor"].float().cpu().numpy(), int(audio.get("sample_rate") or 48000)

    def _generate_flash(self, handle: dict, item: dict, duration: float):
        import soundfile as sf

        env = {**os.environ, "ACEMUSIC_COMPILE": "0", "ACEMUSIC_DECODER_HALF": "0", "ACEMUSIC_LOW_VRAM": "1"}
        with tempfile.TemporaryDirectory() as tmp:
            cmd = [os.environ.get("ACEMUSIC_PYTHON", sys.executable), "-m", "acemusic.generate", "--backend", "pytorch",
                   "--lm-backend", "transformers", "--staged", "--models", str(handle["path"]),
                   "--audio-device", self.device, "--lm-device", self.device, "--caption", item["caption"],
                   "--lyrics", item.get("lyrics") or "", "--duration", f"{duration:g}", "--seed", str(item["seed"]),
                   "--whole-song", "--quiet", "--out", tmp]
            proc = subprocess.run(cmd, capture_output=True, text=True, env=env,
                                  cwd=os.environ.get("ACEMUSIC_HOME", "/opt/acemusic"))
            print(proc.stdout[-4000:], proc.stderr[-4000:], sep="\n", flush=True)
            if proc.returncode != 0:
                raise RuntimeError(f"acemusic.generate code {proc.returncode} : {proc.stderr.strip()[-1500:]}")
            session = json.loads(proc.stdout.strip().splitlines()[-1])["session"]
            audio, sr = sf.read(Path(session) / "music.wav", dtype="float32", always_2d=True)
        return audio.T, sr

    def unload(self, handle: dict) -> None:
        if handle.get("llm") is not None:
            handle["llm"].unload()
        handle.clear()
        gc.collect()
        self._empty_cache()

    def save(self, path: Path, audio, sr: int) -> None:
        import soundfile as sf

        path.parent.mkdir(parents=True, exist_ok=True)
        # Par blocs d'une seconde : libsndfile 1.2 plante (segfault) sur un seul gros bloc Vorbis.
        frames = audio.T if audio.ndim == 2 else audio[:, None]
        with sf.SoundFile(path, "w", sr, frames.shape[1], format="OGG", subtype="VORBIS") as f:
            for start in range(0, len(frames), sr):
                f.write(frames[start:start + sr])

    def seam(self, audio, sr: int) -> dict:
        from . import loop

        return loop.seam(audio, sr)

    def excerpt(self, audio, sr: int):
        from . import loop

        return loop.excerpt(audio, sr)

    # Voix du serveur GPU local (cohabitation).
    def load_voice(self):
        import torch
        from qwen_tts import Qwen3TTSModel

        self._cap_vram()
        model = Qwen3TTSModel.from_pretrained(self._voice_path, device_map="cuda:0" if self.device == "cuda" else "cpu",
                                              dtype=torch.float32)
        self._sync()
        return {"model": model}

    def run_voice(self, handle: dict) -> None:
        handle["model"].generate_voice_design(text="Pas un pas de plus, ou tu goûteras de mon marteau !",
                                              language="French",
                                              instruct="Voix grave d'un vieux nain forgeron, bourru et menaçant.")
        self._sync()
        self._empty_cache()

    def unload_voice(self, handle: dict) -> None:
        handle.clear()
        gc.collect()
        self._empty_cache()

    def download_voice(self) -> None:
        from huggingface_hub import snapshot_download

        self._voice_path = snapshot_download(mc.VOICE["model"], revision=mc.VOICE["revision"])

    # Intelligibilité du chant : faster-whisper sur la carte (repli sur le processeur).
    def transcribe(self, path: str, lang: str) -> str:
        from faster_whisper import WhisperModel

        if not hasattr(self, "_whisper"):
            try:
                self._whisper = WhisperModel(mc.WHISPER_MODEL, device="cuda", compute_type="int8")
            except Exception:  # noqa: BLE001 - la carte peut refuser : le processeur suffit pour quelques morceaux
                self._whisper = WhisperModel(mc.WHISPER_MODEL, device="cpu", compute_type="int8")
        segments, _ = self._whisper.transcribe(path, language=lang, beam_size=5, vad_filter=True)
        return " ".join(segment.text.strip() for segment in segments)

    def _sync(self) -> None:
        if self.device == "cuda":
            import torch

            torch.cuda.synchronize()

    def _empty_cache(self) -> None:
        if self.device == "cuda":
            import torch

            torch.cuda.empty_cache()
            torch.cuda.synchronize()


class SimEngine:
    """Moteur déterministe pour la CI : mêmes appels que RealEngine, durées, mémoire et mesures simulées."""

    CARD_MIB, DESKTOP_MIB = 8192, 1700
    MODEL_MIB = {"ace15-turbo": 6100, "ace15-turbo-offload": 4900, "ace15-turbo-lm06": 5600,
                 "ace15-turbo-offload-bf16": 4900, "flash-staged": 4300}
    RTF = {"ace15-turbo": 2.2, "ace15-turbo-offload": 2.6, "ace15-turbo-lm06": 3.4, "ace15-turbo-offload-bf16": 5.0,
           "flash-staged": 14.0}
    VOICE_MIB = 5000

    def __init__(self) -> None:
        self.used = self.DESKTOP_MIB
        self.case: dict = {}

    def _alloc(self, mib: int) -> None:
        if self.used + mib > self.CARD_MIB:
            raise RuntimeError("CUDA out of memory (simulé)")
        self.used += mib

    def vram(self) -> int:
        return self.used

    def download(self, engine: str) -> Path:
        return Path("/simulation") / engine

    def license_card(self, engine: str) -> str:
        return mc.MODELS[engine]["license"]

    def load(self, case: dict, path: Path):
        self._alloc(self.MODEL_MIB[case["id"]])
        return {"case": case["id"], "mib": self.MODEL_MIB[case["id"]], "load_s": 40.0,
                "dtype": f"torch.{case.get('dtype', 'float16')}" if case["engine"] == "ace15" else None}

    def generate(self, handle: dict, item: dict, duration: float):
        return {"item": item["id"], "duration": duration}, 48000

    def gen_seconds(self, handle: dict, duration: float) -> float:
        return self.RTF[handle["case"]] * duration

    def unload(self, handle: dict) -> None:
        self.used -= handle["mib"]

    def save(self, path: Path, audio, sr: int) -> None:
        return None

    def seam(self, audio, sr: int) -> dict:
        # La forêt elfique finit en fondu : la seule jointure audible de la simulation.
        fade = audio["item"] == "foret-elfique"
        return {"finite": True, "level_dbfs": -14.0, "duration_s": audio["duration"], "start_silence_s": 0.1,
                "end_silence_s": 3.5 if fade else 0.2, "jump_db": 2.5, "similarity": 0.9}

    def excerpt(self, audio, sr: int):
        return audio

    def load_voice(self):
        self._alloc(self.VOICE_MIB)
        return {"voice": True}

    def run_voice(self, handle: dict) -> None:
        self._alloc(900)
        self.used -= 900

    def unload_voice(self, handle: dict) -> None:
        self.used -= self.VOICE_MIB

    def download_voice(self) -> None:
        return None

    def transcribe(self, path: str, lang: str) -> str:
        song = next(s for s in mc.SONGS if s["id"] == Path(path).stem)
        words = mc.sung_text(song["lyrics"]).split()
        return " ".join(w for i, w in enumerate(words) if i % 4)  # un mot sur quatre perdu dans la musique


# --- Génération ----------------------------------------------------------------------------------------------------


def _items() -> list[tuple[str, dict, float]]:
    return ([("instrumental", p, mc.DURATION_S) for p in mc.PROMPTS]
            + [("chant", s, mc.SONG_DURATION_S) for s in mc.SONGS])


def run_generation(engine, case: dict, out: Path, progress=None) -> dict:
    """Charge le modèle, génère les morceaux instrumentaux puis les chansons, décharge ; chaque morceau est consigné,
    et `progress` reçoit le résultat partiel après chacun (un dépassement de délai ne perd pas les mesures faites)."""
    sim = isinstance(engine, SimEngine)
    path = engine.download(case["engine"])
    handle, load_s = _timed(engine.load, case, path)
    if sim:
        load_s = handle["load_s"]
    result = {"status": "ok", "load_s": load_s, "dtype": handle.get("dtype"), "tracks": []}
    tracks = result["tracks"]
    try:
        for kind, item, duration in _items():
            if any((t.get("gen_s") or 0) > mc.MAX_GEN_S for t in tracks):
                tracks.append({"item": item["id"], "kind": kind, "status": "skipped",
                               "error": f"un morceau au-delà de {mc.MAX_GEN_S:.0f} s"})
                if progress:
                    progress({**result, "status": "partial"})
                continue
            try:
                (audio, sr), gen_s = _timed(engine.generate, handle, item, duration)
                if sim:
                    gen_s = engine.gen_seconds(handle, duration)
                metrics = engine.seam(audio, sr)
                rel = f"audio/{case['id']}/{item['id']}.ogg"
                engine.save(out / rel, audio, sr)
                if kind == "instrumental":
                    engine.save(out / f"audio/{case['id']}/{item['id']}-jointure.ogg", engine.excerpt(audio, sr), sr)
                tracks.append({"item": item["id"], "kind": kind, "status": "ok", "requested_s": duration,
                               "gen_s": gen_s, "file": None if sim else rel, **metrics})
            except Exception as exc:  # noqa: BLE001 - un morceau en échec est un résultat du banc
                failure = _failure(exc)
                failure.pop("traceback", None)
                tracks.append({"item": item["id"], "kind": kind, **failure})
                if failure["status"] == "oom":
                    break
            finally:
                if progress:
                    progress({**result, "status": "partial"})
    finally:
        engine.unload(handle)
    return result


# --- Cohabitation avec la voix --------------------------------------------------------------------------------------


def run_cohab(engine, case: dict, gen_case: dict) -> dict:
    """La voix est chargée ; la musique tient-elle à côté, et sinon combien coûte une permutation ?"""
    sim = isinstance(engine, SimEngine)
    steps: dict[str, dict] = {}
    sim_s = {"voice_load": 9.0, "voice_run": 30.0, "music_load": 40.0, "music_run": engine.RTF.get(gen_case["id"], 3)
             * mc.COHAB_DURATION_S if sim else 0.0, "unload": 0.8}
    item = {**mc.PROMPTS[0], "id": "cohabitation"}

    def step(name: str, fn, *args, sim_key: str = ""):
        try:
            value, elapsed = _timed(fn, *args)
            steps[name] = {"status": "ok", "s": sim_s.get(sim_key, 0.0) if sim else elapsed, "vram_mib": engine.vram()}
            return value, True
        except Exception as exc:  # noqa: BLE001 - un manque de mémoire est un résultat du banc
            steps[name] = {**_failure(exc), "vram_mib": engine.vram()}
            steps[name].pop("traceback", None)
            return None, False

    path = engine.download(gen_case["engine"])
    engine.download_voice()
    steps["vram_initial"] = {"status": "ok", "vram_mib": engine.vram()}
    voice, ok = step("voice_load", engine.load_voice, sim_key="voice_load")
    if not ok:
        return {"status": "error", "error": "la voix ne se charge pas seule", "steps": steps, "music_case": gen_case["id"]}
    step("voice_run", engine.run_voice, voice, sim_key="voice_run")

    # 1. Les deux ensemble.
    music, loaded = step("together_music_load", engine.load, gen_case, path, sim_key="music_load")
    if loaded:
        step("together_music_run", engine.generate, music, item, mc.COHAB_DURATION_S, sim_key="music_run")
        step("together_voice_run", engine.run_voice, voice, sim_key="voice_run")
        step("together_music_unload", engine.unload, music, sim_key="unload")
    coexist = all(steps.get(k, {}).get("status") == "ok"
                  for k in ("together_music_load", "together_music_run", "together_voice_run"))

    # 2. Permutation : décharger la voix, charger la musique, générer, la décharger, recharger la voix.
    step("swap_voice_unload", engine.unload_voice, voice, sim_key="unload")
    steps["vram_without_voice"] = {"status": "ok", "vram_mib": engine.vram()}
    music, loaded = step("swap_music_load", engine.load, gen_case, path, sim_key="music_load")
    if loaded:
        step("swap_music_run", engine.generate, music, item, mc.COHAB_DURATION_S, sim_key="music_run")
        step("swap_music_unload", engine.unload, music, sim_key="unload")
    steps["vram_after_music"] = {"status": "ok", "vram_mib": engine.vram()}
    voice, _ = step("swap_voice_reload", engine.load_voice, sim_key="voice_load")
    if voice is not None:
        step("swap_voice_run", engine.run_voice, voice, sim_key="voice_run")
    return {"status": "ok", "music_case": gen_case["id"], "coexist": coexist, "steps": steps}


# --- Intelligibilité du chant ---------------------------------------------------------------------------------------


def run_intelligibility(engine, out: Path, simulate: bool) -> dict:
    """Whisper sur chaque chanson générée : taux d'erreur de mots par rapport aux paroles chantées."""
    songs = {s["id"]: s for s in mc.SONGS}
    samples = []
    for case in mc.GEN_CASES:
        path = out / "cases" / f"{case['id']}.json"
        if not path.exists():
            continue
        result = json.loads(path.read_text(encoding="utf-8"))
        for track in result.get("tracks") or []:
            if track["kind"] != "chant" or track["status"] != "ok":
                continue
            song = songs[track["item"]]
            audio = str(out / track["file"]) if track.get("file") else f"/simulation/{song['id']}.ogg"
            text, elapsed = _timed(engine.transcribe, audio, song["lang"])
            errors, words = wer.errors(mc.sung_text(song["lyrics"]), text)
            samples.append({"case": case["id"], "song": song["id"], "lang": song["lang"], "text": text,
                            "errors": errors, "words": words, "s": elapsed})
    return {"status": "ok", "samples": samples}


# --- Point d'entrée ------------------------------------------------------------------------------------------------


def _find(case_id: str) -> dict:
    for case in mc.GEN_CASES:
        if case["id"] == case_id:
            return case
    raise SystemExit(f"cas inconnu : {case_id}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, help="id d'un cas, « cohab-voix », « intelligibilite » ou « licences »")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("/cache/musique"))
    parser.add_argument("--music-case", help="cas de génération utilisé pour la cohabitation")
    parser.add_argument("--device", default="cuda", help="cuda, ou cpu pour vérifier le chemin réel sans carte")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    engine = SimEngine() if args.simulate else RealEngine(args.cache, args.device)
    result_path = args.out / "cases" / f"{args.case}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)

    if args.case in ("intelligibilite", "licences"):
        try:
            if args.case == "intelligibilite":
                result = run_intelligibility(engine, args.out, args.simulate)
            else:
                result = {"status": "ok", "cards": {}}
                for name in mc.MODELS:
                    try:
                        result["cards"][name] = engine.license_card(name)
                    except Exception as exc:  # noqa: BLE001 - hors ligne : la vérification de music_config reste
                        result["cards"][name] = f"illisible ({type(exc).__name__})"
        except Exception as exc:  # noqa: BLE001
            result = _failure(exc)
        result["id"] = args.case
        result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        return

    cohab = args.case == mc.COHAB_CASE["id"]
    case = mc.COHAB_CASE if cohab else _find(args.case)

    def progress(partial: dict) -> None:
        partial.update({"id": case["id"], "kind": "gen", "case": case, "vram": {}})
        result_path.write_text(json.dumps(partial, indent=2, ensure_ascii=False), encoding="utf-8")

    sampler = PeakSampler(interval=0.5)
    with sampler:
        try:
            if cohab:
                result = run_cohab(engine, case, _find(args.music_case or mc.ACE_CASES[1]["id"]))
            else:
                result = run_generation(engine, case, args.out, progress)
        except Exception as exc:  # noqa: BLE001 - tout échec est consigné dans le rapport
            result = _failure(exc)
    vram = sampler.summary()
    if args.simulate and not cohab:
        mib = SimEngine.MODEL_MIB[case["id"]]
        vram = {"baseline_mib": SimEngine.DESKTOP_MIB, "peak_mib": SimEngine.DESKTOP_MIB + mib, "delta_mib": mib}
    result.update({"id": case["id"], "kind": "cohab" if cohab else "gen", "case": case, "vram": vram})
    result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
