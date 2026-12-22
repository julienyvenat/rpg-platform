"""Exécute un cas du banc Whisper dans un processus dédié : corpus, transcription (GPU ou CPU) ou cohabitation.

Comme pour le banc des PNJ, le processus se termine après le cas : la VRAM est rendue avant le suivant et un
plantage n'arrête pas le banc. L'audio à transcrire passe en mémoire (tableaux numpy), jamais par un fichier :
seul le corpus du banc est écrit sur disque.

`--simulate` remplace les modèles par un moteur déterministe sans GPU ni dépendance : la CI fait tourner tout le
kit ainsi (orchestration, rapport), sans rien télécharger.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import time
import traceback
from pathlib import Path

from . import whisper_config as wc
from . import wer
from .vram import PeakSampler, gpu_info, query_used_mib

MANIFEST = "manifest.json"
# Sous Windows (WDDM), une carte pleine déborde en mémoire partagée sans erreur et tout devient très lent (banc
# musique du 22/12 : 3 h perdues). nvidia-smi plafonne alors au total de la carte : à moins de cette marge du
# total, on compte un débordement. Le plafond de PyTorch laisse une marge plus large, pour qu'un voisin qui tient
# juste ne soit pas pris pour un débordement.
OVERFLOW_MARGIN_MIB = 256
CAP_MARGIN_MIB = 512


def corpus_key() -> str:
    """Empreinte du corpus de synthèse : il est régénéré seulement si les phrases ou les voix changent."""
    blob = json.dumps([wc.PHRASES, wc.CORPUS_VOICES], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def _is_oom(exc: BaseException) -> bool:
    return "out of memory" in str(exc).lower() or type(exc).__name__ == "OutOfMemoryError"


def _failure(exc: BaseException) -> dict:
    return {"status": "oom" if _is_oom(exc) else "error", "error": f"{type(exc).__name__}: {exc}"[:2000],
            "traceback": traceback.format_exc()[-4000:]}


def _timed(fn, *args, **kwargs):
    start = time.perf_counter()
    value = fn(*args, **kwargs)
    return value, time.perf_counter() - start


# --- Moteurs -----------------------------------------------------------------------------------------------------


class RealEngine:
    """faster-whisper (CTranslate2), Qwen3-TTS et diffusers sur la vraie carte."""

    def __init__(self) -> None:
        self._noise_rng = None

    def total_mib(self) -> int | None:
        return gpu_info().get("memory_total_mib")

    def cap_torch(self) -> None:
        """Limite PyTorch à ce qu'il tient déjà plus la VRAM libre : un manque de mémoire du voisin redevient une
        erreur au lieu d'un débordement silencieux. À refaire quand Whisper prend sa place sur la carte.
        CTranslate2 n'a pas ce réglage : voir OVERFLOW_MARGIN_MIB."""
        import torch

        free, total = torch.cuda.mem_get_info()
        budget = torch.cuda.memory_reserved() + free - CAP_MARGIN_MIB * 1024 * 1024
        torch.cuda.set_per_process_memory_fraction(min(max(budget, 0) / total, 1.0))

    # Audio : décodé en mémoire, bruit ajouté en mémoire.
    def load_audio(self, path: str):
        from faster_whisper.audio import decode_audio

        return decode_audio(path, sampling_rate=16000)

    def add_noise(self, audio):
        import numpy as np

        if self._noise_rng is None:
            self._noise_rng = np.random.default_rng(wc.NOISE_SEED)
        rms = float(np.sqrt(np.mean(np.square(audio)))) or 1e-4
        noise = self._noise_rng.standard_normal(len(audio)).astype(np.float32)
        return (audio + noise * rms / (10 ** (wc.NOISE_SNR_DB / 20))).astype(np.float32)

    def vram(self) -> int | None:
        return query_used_mib()

    def silence(self):
        import numpy as np

        return np.zeros(16000, dtype=np.float32)

    def fake_vram(self, case: dict) -> dict | None:
        return None

    # Whisper.
    def download_whisper(self, model: str) -> str:
        from faster_whisper.utils import download_model

        return download_model(model)

    def load_whisper(self, path: str, device: str, compute_type: str):
        from faster_whisper import WhisperModel

        threads = (os.cpu_count() or 4) if device == "cpu" else 0
        return WhisperModel(path, device=device, compute_type=compute_type, cpu_threads=threads)

    def transcribe(self, model, audio, lang: str, setting: str, simulated_audio_s: float = 0.0) -> tuple[str, float]:
        options = wc.SETTINGS[setting]
        start = time.perf_counter()
        segments, _ = model.transcribe(audio, language=lang, beam_size=options["beam_size"],
                                       condition_on_previous_text=False, without_timestamps=True, vad_filter=False,
                                       **wc.vocab_kwargs(lang, options["vocab"]))
        text = " ".join(segment.text.strip() for segment in segments)  # le générateur fait le calcul
        return text, time.perf_counter() - start

    def unload_whisper(self, model) -> None:
        # L'appelant garde une référence : libérer les poids explicitement, sinon la VRAM reste prise.
        model.model.unload_model()
        gc.collect()

    # Modèles voisins du serveur GPU (voix, images).
    def download_other(self, other: str) -> None:
        repo = wc.OTHERS[other]["model"]
        if other == "image":
            from diffusers import StableDiffusionPipeline

            StableDiffusionPipeline.download(repo, variant="fp16", use_safetensors=True)
        else:
            from huggingface_hub import snapshot_download

            snapshot_download(repo)

    def load_other(self, other: str, ref: dict | None):
        import torch

        self.cap_torch()
        repo = wc.OTHERS[other]["model"]
        if other == "image":
            from diffusers import StableDiffusionPipeline

            pipe = StableDiffusionPipeline.from_pretrained(repo, torch_dtype=torch.float32, variant="fp16",
                                                           use_safetensors=True, safety_checker=None,
                                                           requires_safety_checker=False)
            pipe.to("cuda")
            pipe.enable_vae_slicing()
            torch.cuda.synchronize()
            return {"pipe": pipe}
        from qwen_tts import Qwen3TTSModel

        model = Qwen3TTSModel.from_pretrained(repo, device_map="cuda:0", dtype=torch.float32)
        prompt = model.create_voice_clone_prompt(ref_audio=ref["file"], ref_text=ref["text"], x_vector_only_mode=False)
        torch.cuda.synchronize()
        return {"model": model, "prompt": prompt}

    def run_other(self, other: str, handle: dict) -> None:
        import torch

        if other == "image":
            handle["pipe"](prompt="fantasy character portrait, grumpy old dwarf blacksmith, painterly",
                           num_inference_steps=10, width=512, height=640)
        else:
            handle["model"].generate_voice_clone(text="Pas un pas de plus, ou tu goûteras de mon marteau !",
                                                 language="French", voice_clone_prompt=handle["prompt"])
        torch.cuda.synchronize()
        # Sinon le cache de PyTorch garde la mémoire des activations et Whisper semble ne pas tenir.
        torch.cuda.empty_cache()

    def unload_other(self, handle: dict) -> None:
        import torch

        handle.clear()
        gc.collect()
        torch.cuda.empty_cache()
        torch.cuda.synchronize()

    # Corpus de synthèse (Qwen3-TTS VoiceDesign 1.7B fp32, voix jugée fidèle par le banc des PNJ).
    def synthesize(self, corpus_dir: Path, phrases: list[dict]) -> list[dict]:
        import soundfile as sf
        import torch
        from qwen_tts import Qwen3TTSModel

        model = None
        clips = []
        for phrase in phrases:
            for voice in wc.CORPUS_VOICES[phrase["lang"]]:
                path = corpus_dir / f"{phrase['id']}-{voice['id']}.wav"
                if not path.exists():  # un lancement interrompu reprend où il s'était arrêté
                    if model is None:
                        model = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
                                                              device_map="cuda:0", dtype=torch.float32)
                    wavs, sr = model.generate_voice_design(text=phrase["text"],
                                                           language=wc.LANGUAGES[phrase["lang"]],
                                                           instruct=voice["instruct"])
                    tmp = path.with_suffix(".tmp.wav")
                    sf.write(tmp, wavs[0], sr)
                    tmp.rename(path)
                clips.append({"clip": path.stem, "phrase": phrase["id"], "voice": voice["id"], "source": "synthese",
                              "file": str(path), "audio_s": sf.info(str(path)).duration})
        return clips

    def recording_duration(self, path: str) -> float:
        return len(self.load_audio(path)) / 16000


class SimEngine:
    """Moteur déterministe pour la CI : mêmes appels que RealEngine, durées et transcriptions simulées."""

    WHISPER_VRAM = {"tiny": 200, "small": 500, "medium": 1100, "large-v3-turbo": 1000}
    OTHER_VRAM = {"voice": (5000, 1300), "image": (4000, 1800)}  # (chargé, pic pendant un calcul)
    CARD_MIB, DESKTOP_MIB = 8192, 1700
    SPEED = {"tiny": 0.03, "small": 0.08, "medium": 0.2, "large-v3-turbo": 0.15}

    def __init__(self) -> None:
        self.used = self.DESKTOP_MIB
        self.clock = 0.0

    def _alloc(self, mib: int) -> None:
        if self.used + mib > self.CARD_MIB:
            raise RuntimeError("CUDA failed with error out of memory (simulé)")
        self.used += mib

    def load_audio(self, path: str):
        return None

    def add_noise(self, audio):
        return audio

    def vram(self) -> int:
        return self.used

    def total_mib(self) -> int:
        return self.CARD_MIB

    def cap_torch(self) -> None:
        return None

    def silence(self):
        return None

    def fake_vram(self, case: dict) -> dict:
        if case.get("device") != "cuda":
            return {"baseline_mib": None, "peak_mib": None, "delta_mib": None}
        mib = self.WHISPER_VRAM[case["model"]] * (1 if case.get("compute_type", "int8") == "int8" else 2)
        return {"baseline_mib": self.DESKTOP_MIB, "peak_mib": self.DESKTOP_MIB + mib + 200, "delta_mib": mib + 200}

    def download_whisper(self, model: str) -> str:
        return model

    def load_whisper(self, path: str, device: str, compute_type: str):
        mib = self.WHISPER_VRAM[path] * (1 if compute_type == "int8" else 2)
        if device == "cuda":
            self._alloc(mib)
        return {"model": path, "device": device, "compute_type": compute_type, "mib": mib}

    def transcribe(self, model, audio, lang: str, setting: str, simulated_audio_s: float = 0.0) -> tuple[str, float]:
        factor = self.SPEED[model["model"]] * (1.4 if model["compute_type"] == "float32" else 1.0)
        factor *= 8 if model["device"] == "cpu" else 1
        factor *= 0.7 if setting == "beam1" else 1.0
        return "", factor * simulated_audio_s

    def sim_text(self, phrase: dict, model: dict, setting: str) -> str:
        """Les noms propres sont déformés sans vocabulaire ; small se trompe aussi sur un mot courant."""
        text = phrase["text"]
        knows = wc.SETTINGS[setting]["vocab"] is not None and model["model"] != "small"
        for noun in phrase["nouns"]:
            if not knows:
                text = text.replace(noun, noun[:-2].lower() + "e")
        if model["model"] == "small":
            text = text.replace("je ", "jeu ", 1).replace("I ", "Hi ", 1)
        return text

    def unload_whisper(self, model) -> None:
        if model["device"] == "cuda":
            self.used -= model["mib"]

    def download_other(self, other: str) -> None:
        return None

    def load_other(self, other: str, ref: dict | None):
        self._alloc(self.OTHER_VRAM[other][0])
        return {"other": other}

    def run_other(self, other: str, handle: dict) -> None:
        self._alloc(self.OTHER_VRAM[other][1])
        self.used -= self.OTHER_VRAM[other][1]

    def unload_other(self, handle: dict) -> None:
        self.used -= self.OTHER_VRAM[handle["other"]][0]

    def synthesize(self, corpus_dir: Path, phrases: list[dict]) -> list[dict]:
        clips = []
        for phrase in phrases:
            for voice in wc.CORPUS_VOICES[phrase["lang"]]:
                clips.append({"clip": f"{phrase['id']}-{voice['id']}", "phrase": phrase["id"], "voice": voice["id"],
                              "source": "synthese", "file": None, "audio_s": 0.4 * len(phrase["text"].split())})
        return clips

    def recording_duration(self, path: str) -> float:
        if not Path(path).stat().st_size:
            raise ValueError("fichier vide (simulé)")
        return 5.0


SIM_STEP_S = {"whisper_load": {"small": 1.5, "medium": 3.0, "large-v3-turbo": 3.5},
              "other_load": {"voice": 9.0, "image": 7.0}, "other_run": {"voice": 30.0, "image": 8.0},
              "unload": 0.8}


# --- Corpus ------------------------------------------------------------------------------------------------------


def build_corpus(engine, corpus_dir: Path, recordings: Path | None) -> dict:
    """Synthétise le corpus une fois (gardé dans le volume du cache), puis ajoute les enregistrements réels."""
    corpus_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = corpus_dir / MANIFEST
    if manifest_path.exists():
        synth = json.loads(manifest_path.read_text(encoding="utf-8"))
        reused = True
    else:
        synth, elapsed = _timed(engine.synthesize, corpus_dir, wc.PHRASES)
        manifest_path.write_text(json.dumps(synth, indent=2, ensure_ascii=False), encoding="utf-8")
        reused = False
    phrase_ids = {p["id"] for p in wc.PHRASES}
    real, skipped = [], []
    if recordings and recordings.is_dir():
        for path in sorted(recordings.iterdir()):
            if path.suffix.lower() not in wc.RECORDING_EXTENSIONS or path.stem not in phrase_ids:
                continue
            try:
                duration = engine.recording_duration(str(path))
            except Exception as exc:  # noqa: BLE001 - un fichier illisible ne doit pas arrêter le banc
                skipped.append(f"{path.name} : {type(exc).__name__}: {exc}"[:300])
                continue
            if duration < 0.5:
                skipped.append(f"{path.name} : vide ou trop court")
                continue
            real.append({"clip": f"{path.stem}-enregistrement", "phrase": path.stem, "voice": "julien",
                         "source": "enregistrement", "file": str(path), "audio_s": duration})
    return {"status": "ok", "reused": reused, "clips": synth + real, "skipped_recordings": skipped}


# --- Cas de transcription ----------------------------------------------------------------------------------------


def _phrase(phrase_id: str) -> dict:
    return next(p for p in wc.PHRASES if p["id"] == phrase_id)


def _inputs(engine, clips: list[dict], cpu: bool):
    """(clip, variante, audio en mémoire) ; le bruit n'est ajouté qu'à la synthèse, et pas sur CPU."""
    for clip in clips:
        audio = engine.load_audio(clip["file"]) if clip["file"] else None
        yield clip, "propre", audio
        if clip["source"] == "synthese" and not cpu:
            yield clip, "bruit", engine.add_noise(audio)


def _transcribe(engine, model, clip: dict, variant: str, audio, setting: str) -> dict:
    phrase = _phrase(clip["phrase"])
    text, elapsed = engine.transcribe(model, audio, phrase["lang"], setting, simulated_audio_s=clip["audio_s"])
    if isinstance(engine, SimEngine):
        text = engine.sim_text(phrase, model, setting)
    errors, words = wer.errors(phrase["text"], text)
    return {"clip": clip["clip"], "phrase": phrase["id"], "lang": phrase["lang"], "source": clip["source"],
            "variant": variant, "setting": setting, "audio_s": clip["audio_s"], "gen_s": elapsed, "text": text,
            "errors": errors, "words": words, "nouns": len(phrase["nouns"]),
            "nouns_found": wer.nouns_found(phrase["nouns"], text)}


def cpu_subset(clips: list[dict]) -> list[dict]:
    """Sur CPU : la première voix de synthèse de chaque langue et les enregistrements (≈ 20 phrases au lieu de 40)."""
    first = {lang: voices[0]["id"] for lang, voices in wc.CORPUS_VOICES.items()}
    return [c for c in clips if c["source"] != "synthese" or c["voice"] == first[_phrase(c["phrase"])["lang"]]]


def run_stt(engine, case: dict, clips: list[dict]) -> dict:
    cpu = case["device"] == "cpu"
    if cpu:
        clips = cpu_subset(clips)
    path = engine.download_whisper(case["model"])  # hors mesure : premier lancement seulement
    model, load_s = _timed(engine.load_whisper, path, case["device"], case["compute_type"])
    if isinstance(engine, SimEngine):
        load_s = SIM_STEP_S["whisper_load"][case["model"]] * (3 if cpu else 1)
    inputs = list(_inputs(engine, clips, cpu))
    first = _transcribe(engine, model, inputs[0][0], inputs[0][1], inputs[0][2], "base")  # à froid
    settings = wc.CPU_SETTINGS if cpu else list(wc.SETTINGS)
    samples = [_transcribe(engine, model, clip, variant, audio, setting)
               for clip, variant, audio in inputs for setting in settings]
    engine.unload_whisper(model)
    return {"status": "ok", "load_s": load_s, "first_s": first["gen_s"], "compute_type": case["compute_type"],
            "cpu_threads": (os.cpu_count() if cpu else None), "samples": samples}


# --- Cas de cohabitation -----------------------------------------------------------------------------------------


def run_cohab(engine, case: dict, clips: list[dict], compute_type: str) -> dict:
    """Whisper chargé à côté du modèle de voix ou d'images : tient-il, et sinon combien coûte une permutation ?"""
    other = case["other"]
    sim = isinstance(engine, SimEngine)
    steps: dict[str, dict] = {}

    def step(name: str, fn, *args, sim_s: float = 0.0):
        try:
            value, elapsed = _timed(fn, *args)
            steps[name] = {"status": "ok", "s": sim_s if sim else elapsed, "vram_mib": engine.vram()}
            return value, True
        except Exception as exc:  # noqa: BLE001 - un manque de mémoire est un résultat du banc
            steps[name] = {**_failure(exc), "vram_mib": engine.vram()}
            steps[name].pop("traceback", None)
            return None, False

    def transcribe_step(name: str, model, pairs) -> list[float]:
        """Phrases françaises propres ; « s » = la plus lente (la première, à froid, après un chargement)."""
        try:
            times = [_transcribe(engine, model, clip, "propre", audio, "base")["gen_s"] for clip, audio in pairs]
            steps[name] = {"status": "ok" if times else "error", "s": max(times, default=None), "vram_mib": engine.vram()}
            return times
        except Exception as exc:  # noqa: BLE001
            steps[name] = {**_failure(exc), "vram_mib": engine.vram()}
            steps[name].pop("traceback", None)
            return []

    fr = [c for c in clips if c["source"] == "synthese" and c["phrase"].startswith("fr-")]
    ref = {"file": fr[0]["file"], "text": _phrase(fr[0]["phrase"])["text"]} if fr else None
    audios = [(c, engine.load_audio(c["file"]) if c["file"] else None) for c in fr]
    path = engine.download_whisper(case["model"])
    engine.download_other(other)
    steps["vram_initial"] = {"status": "ok", "vram_mib": engine.vram()}

    total = engine.total_mib()

    def full(*names: str) -> bool:
        used = [steps.get(name, {}).get("vram_mib") for name in names]
        return bool(total) and any(u is not None and u >= total - OVERFLOW_MARGIN_MIB for u in used)

    handle, ok = step("other_load", engine.load_other, other, ref, sim_s=SIM_STEP_S["other_load"][other])
    if not ok:
        return {"status": "error", "error": "le modèle voisin ne se charge pas seul", "steps": steps,
                "compute_type": compute_type}
    step("other_run", engine.run_other, other, handle, sim_s=SIM_STEP_S["other_run"][other])
    if full("other_load", "other_run"):
        engine.unload_other(handle)
        return {"status": "error", "error": "le modèle voisin déborde seul de la carte (mémoire partagée)",
                "steps": steps, "compute_type": compute_type, "overflow": True}

    # 1. Les deux ensemble.
    model, loaded = step("whisper_load", engine.load_whisper, path, "cuda", compute_type,
                         sim_s=SIM_STEP_S["whisper_load"][case["model"]])
    together: list[float] = []
    if loaded:
        together = transcribe_step("whisper_run", model, audios)
        engine.cap_torch()  # Whisper (poids et cache de calcul) a pris sa part : le voisin ne doit plus compter dessus
        step("other_run_after", engine.run_other, other, handle, sim_s=SIM_STEP_S["other_run"][other])
        step("whisper_unload", engine.unload_whisper, model, sim_s=SIM_STEP_S["unload"])
        model = None
    together_steps = ("whisper_load", "whisper_run", "other_run_after")
    overflow = full(*together_steps)
    coexist = not overflow and all(steps.get(name, {}).get("status") == "ok" for name in together_steps)

    # 2. Permutation : décharger le voisin, charger Whisper, transcrire une phrase, puis recharger le voisin.
    step("swap_other_unload", engine.unload_other, handle, sim_s=SIM_STEP_S["unload"])
    handle = None
    model, loaded = step("swap_whisper_load", engine.load_whisper, path, "cuda", compute_type,
                         sim_s=SIM_STEP_S["whisper_load"][case["model"]])
    if loaded:
        transcribe_step("swap_first", model, audios[:1])
        step("swap_whisper_unload", engine.unload_whisper, model, sim_s=SIM_STEP_S["unload"])
        model = None
    step("swap_other_reload", engine.load_other, other, ref, sim_s=SIM_STEP_S["other_load"][other])
    return {"status": "ok", "compute_type": compute_type, "coexist": coexist, "overflow": overflow,
            "together_s": together,
            "allocator": os.environ.get("CT2_CUDA_ALLOCATOR", "cub_caching"), "steps": steps}


# --- Contrôle préalable ------------------------------------------------------------------------------------------


def run_preflight(engine) -> dict:
    """Avant les 30 min de corpus : `tiny` sur la carte, en int8 puis float32, sur une seconde de silence."""
    checks = {}
    for compute_type in ("int8", "float32"):
        try:
            model = engine.load_whisper(engine.download_whisper("tiny"), "cuda", compute_type)
            engine.transcribe(model, engine.silence(), "fr", "base")
            engine.unload_whisper(model)
            checks[compute_type] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks[compute_type] = f"{type(exc).__name__}: {exc}"[:500]
    return {"status": "ok" if "ok" in checks.values() else "error", "checks": checks,
            "error": None if "ok" in checks.values() else "CTranslate2 ne calcule pas sur cette carte"}


# --- Point d'entrée ----------------------------------------------------------------------------------------------


def _find(case_id: str) -> tuple[str, dict]:
    for kind, cases in (("stt", wc.GPU_CASES + wc.CPU_CASES), ("cohab", wc.COHAB_CASES)):
        for case in cases:
            if case["id"] == case_id:
                return kind, case
    raise SystemExit(f"cas inconnu : {case_id}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, help="id d'un cas, ou « corpus »")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--corpus-dir", type=Path, required=True)
    parser.add_argument("--recordings", type=Path)
    parser.add_argument("--compute-type", default="int8", help="précision Whisper des cas de cohabitation")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    engine = SimEngine() if args.simulate else RealEngine()
    result_path = args.out / "cases" / f"{args.case}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)

    if args.case in ("corpus", "preflight"):
        try:
            if args.case == "corpus":
                result = build_corpus(engine, args.corpus_dir, args.recordings)
            else:
                result = run_preflight(engine)
        except Exception as exc:  # noqa: BLE001
            result = _failure(exc)
        result["id"] = args.case
        result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        return

    kind, case = _find(args.case)
    clips = json.loads((args.out / "cases" / "corpus.json").read_text(encoding="utf-8"))["clips"]
    # Sur CPU, nvidia-smi toutes les 0,5 s volerait du temps de calcul à la mesure.
    sampler = PeakSampler(interval=3600.0 if case["device"] == "cpu" else 0.5)
    with sampler:
        try:
            if kind == "stt":
                result = run_stt(engine, case, clips)
            else:
                result = run_cohab(engine, case, clips, args.compute_type)
        except Exception as exc:  # noqa: BLE001 - tout échec est consigné dans le rapport
            result = _failure(exc)
    result.update({"id": case["id"], "kind": kind, "case": case,
                   "vram": engine.fake_vram(case) if args.simulate else sampler.summary()})
    result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
