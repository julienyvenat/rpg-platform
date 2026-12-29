"""Un cas du banc VibeVoice-ASR dans un processus dédié : salon (synthèse), contrôle, téléchargement ou transcription.

Deux images : celle du banc des PNJ (Qwen3-TTS pour le salon, faster-whisper pour la référence) et l'image VibeVoice
(transformers 5, bitsandbytes). Le processus se termine après le cas : la VRAM est rendue, un plantage n'arrête pas
le banc. Seul le salon est de l'audio sur disque (dans le cache du banc) ; les résultats n'en contiennent pas.

`--simulate` remplace les modèles par un moteur déterministe sans GPU ni dépendance (CI).
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import time
import traceback
from pathlib import Path

from . import vibe_config as vc
from . import vibe_eval as ev
from .vram import PeakSampler, gpu_info, query_used_mib

REF_TEXT = "Bonsoir à tous, installez-vous autour de la table, la partie va bientôt commencer."


def salon_key() -> str:
    """Empreinte du salon : régénéré seulement si le dialogue ou les voix changent."""
    blob = json.dumps([vc.DIALOGUE, vc.VOICES, REF_TEXT], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def _is_oom(exc: BaseException) -> bool:
    return "out of memory" in str(exc).lower() or type(exc).__name__ == "OutOfMemoryError"


def _failure(exc: BaseException) -> dict:
    return {"status": "oom" if _is_oom(exc) else "error", "error": f"{type(exc).__name__}: {exc}"[:2000],
            "traceback": traceback.format_exc()[-4000:]}


# --- Moteurs -----------------------------------------------------------------------------------------------------


class RealEngine:
    """Qwen3-TTS et faster-whisper (image du banc), VibeVoice-ASR NF4 (image VibeVoice), sur la vraie carte."""

    def total_mib(self) -> int | None:
        return gpu_info().get("memory_total_mib")

    # Salon : voix dessinée une fois (VoiceDesign), puis clonée (Base) pour chaque réplique, même timbre partout.
    def synthesize(self, corpus_dir: Path) -> dict[str, float]:
        import soundfile as sf
        import torch
        from qwen_tts import Qwen3TTSModel

        refs, lines_dir = corpus_dir / "voix", corpus_dir / "repliques"
        refs.mkdir(parents=True, exist_ok=True)
        lines_dir.mkdir(parents=True, exist_ok=True)
        missing = [v for v in vc.VOICES if not (refs / f"{v}.wav").exists()]
        if missing:
            model = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", device_map="cuda:0",
                                                  dtype=torch.float32)
            for voice in missing:
                wavs, sr = model.generate_voice_design(text=REF_TEXT, language="French",
                                                       instruct=vc.VOICES[voice]["instruct"])
                _write(sf, refs / f"{voice}.wav", wavs[0], sr)
            del model
            gc.collect()
            torch.cuda.empty_cache()
        todo = [line for line in vc.lines() if not (lines_dir / f"{line['id']}.wav").exists()]
        if todo:
            model = Qwen3TTSModel.from_pretrained("Qwen/Qwen3-TTS-12Hz-1.7B-Base", device_map="cuda:0",
                                                  dtype=torch.float32)
            prompts = {voice: model.create_voice_clone_prompt(ref_audio=str(refs / f"{voice}.wav"), ref_text=REF_TEXT,
                                                              x_vector_only_mode=False) for voice in vc.VOICES}
            for line in todo:  # un lancement interrompu reprend où il s'était arrêté
                wavs, sr = model.generate_voice_clone(text=line["text"], language="French",
                                                      voice_clone_prompt=prompts[line["speaker"]])
                _write(sf, lines_dir / f"{line['id']}.wav", wavs[0], sr)
            del model
            gc.collect()
            torch.cuda.empty_cache()
        return {line["id"]: sf.info(str(lines_dir / f"{line['id']}.wav")).duration for line in vc.lines()}

    def mix(self, corpus_dir: Path, placed: list[dict], total_s: float) -> None:
        """Un seul micro : chaque voix atténuée selon sa distance, réverbération courte, bruit de fond. 24 et 16 kHz."""
        import numpy as np
        import soundfile as sf
        import torch
        import torchaudio.functional as AF

        rate = vc.VIBE_RATE
        # Exactement `total_s` : la vérité terrain place la répétition k à k × total_s.
        out = np.zeros(round(total_s * rate), dtype=np.float32)
        for line in placed:
            wav, sr = sf.read(str(corpus_dir / "repliques" / f"{line['id']}.wav"), dtype="float32")
            if sr != rate:
                wav = AF.resample(torch.from_numpy(wav), sr, rate).numpy()
            at = int(line["start"] * rate)
            wav = wav[: len(out) - at] * 10 ** (vc.VOICES[line["speaker"]]["gain_db"] / 20)
            out[at: at + len(wav)] += wav
        rng = np.random.default_rng(vc.SALON_SEED)
        n_ir = int(vc.REVERB_S * rate)
        ir = rng.standard_normal(n_ir).astype(np.float32) * np.exp(-np.linspace(0, 8, n_ir)).astype(np.float32)
        ir /= np.sqrt(np.sum(ir ** 2))
        size = 1 << int(np.ceil(np.log2(len(out) + n_ir)))
        wet = np.fft.irfft(np.fft.rfft(out, size) * np.fft.rfft(ir, size), size)[: len(out)].astype(np.float32)
        out = (1 - vc.REVERB_WET) * out + vc.REVERB_WET * wet
        speech = out[np.abs(out) > 1e-4]
        rms = float(np.sqrt(np.mean(speech ** 2))) if len(speech) else 1e-3
        out += rng.standard_normal(len(out)).astype(np.float32) * rms / 10 ** (vc.NOISE_SNR_DB / 20)
        out *= 0.9 / max(float(np.max(np.abs(out))), 1e-6)
        _write(sf, corpus_dir / "salon-24k.wav", out, rate)
        low = AF.resample(torch.from_numpy(out), rate, vc.WHISPER_RATE).numpy()
        _write(sf, corpus_dir / "salon-16k.wav", low, vc.WHISPER_RATE)

    def load_audio(self, corpus_dir: Path, rate: int, repeats: int, period: float):
        import numpy as np
        import soundfile as sf

        wav, _ = sf.read(str(corpus_dir / f"salon-{rate // 1000}k.wav"), dtype="float32")
        return np.tile(wav[: round(period * rate)], repeats)

    def vram(self) -> int | None:
        return query_used_mib()

    # Whisper : réglages du serveur pour la séance (gpu-worker transcribe_segments).
    def load_whisper(self):
        from faster_whisper import WhisperModel
        from faster_whisper.utils import download_model

        return WhisperModel(download_model(vc.WHISPER_MODEL), device="cuda", compute_type="int8")

    def transcribe_whisper(self, model, audio) -> list[dict]:
        segments, _ = model.transcribe(audio, language="fr", beam_size=5, condition_on_previous_text=False,
                                       vad_filter=True, initial_prompt=vc.vocab_prompt())
        return [{"start": s.start, "end": s.end, "speaker": None, "text": s.text.strip()} for s in segments]

    # VibeVoice-ASR.
    def download_vibevoice(self) -> None:
        from huggingface_hub import snapshot_download

        snapshot_download(vc.VIBEVOICE["repo"], revision=vc.VIBEVOICE["revision"])

    def cap_torch(self) -> None:
        """PyTorch limité à la VRAM libre : un manque de mémoire devient une erreur au lieu d'un débordement en
        mémoire partagée (WDDM), où tout devient très lent."""
        import torch

        free, total = torch.cuda.mem_get_info()
        torch.cuda.set_per_process_memory_fraction(min(max(free - vc.CAP_MARGIN_MIB * 2 ** 20, 0) / total, 1.0))

    def preflight(self) -> dict:
        """Avant 17 Go de téléchargement : bitsandbytes NF4 calcule-t-il sur Pascal (sm_61) en fp16 ?"""
        import bitsandbytes as bnb
        import torch

        layer = bnb.nn.Linear4bit(256, 256, bias=False, compute_dtype=torch.float16, quant_type="nf4")
        layer = layer.to("cuda")
        x = torch.randn(4, 256, device="cuda", dtype=torch.float16)
        y = layer(x)
        torch.cuda.synchronize()
        return {"capability": ".".join(map(str, torch.cuda.get_device_capability())), "bnb": bnb.__version__,
                "finite": bool(torch.isfinite(y).all())}

    def load_vibevoice(self):
        import torch
        from transformers import AutoProcessor, BitsAndBytesConfig, VibeVoiceAsrForConditionalGeneration

        self.cap_torch()
        quant = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=torch.float16,
                                   llm_int8_skip_modules=vc.NF4_SKIP)
        # Sans noyaux du Hub : transformers 5 les active par défaut et remplace RMSNorm par un noyau Triton, qui veut
        # un compilateur C absent de l'image et ne vise pas Pascal (run gpu-bancs 52494201398).
        model = VibeVoiceAsrForConditionalGeneration.from_pretrained(
            vc.VIBEVOICE["repo"], revision=vc.VIBEVOICE["revision"], dtype=torch.float16, quantization_config=quant,
            device_map="cuda:0", use_kernels=False).eval()
        # Encodeurs audio par blocs de 10 s au lieu de 60 (convolutions causales avec cache : même résultat, moins de
        # VRAM) ; generate ne transmet pas ce réglage, get_audio_features le lit dans la configuration.
        model.config.acoustic_tokenizer_chunk_size = vc.ENCODER_CHUNK
        processor = AutoProcessor.from_pretrained(vc.VIBEVOICE["repo"], revision=vc.VIBEVOICE["revision"])
        torch.cuda.synchronize()
        return {"model": model, "processor": processor}

    def transcribe_vibevoice(self, handle, audio, long: bool) -> tuple[list[dict], dict]:
        """Sortie bornée en jetons et en temps : un calcul fp16 qui part en NaN répète un jeton jusqu'à la limite."""
        import torch

        model, processor = handle["model"], handle["processor"]
        inputs = processor.apply_transcription_request(audio=audio, prompt=vc.vocab_prompt()).to(model.device,
                                                                                                  model.dtype)
        prompt_len = inputs["input_ids"].shape[1]
        torch.cuda.reset_peak_memory_stats()
        with torch.inference_mode():
            out = model.generate(**inputs, max_new_tokens=vc.MAX_NEW_TOKENS["long" if long else "chunk"],
                                 max_time=vc.MAX_RTF_PER_CALL * max(len(audio) / vc.VIBE_RATE, 60.0))
        torch.cuda.synchronize()
        generated = out[0, prompt_len:]
        raw = processor.decode(generated, return_format="raw", skip_special_tokens=True)
        parsed = processor.extract_speaker_dict(raw)
        info = {"prompt_tokens": int(prompt_len), "new_tokens": int(generated.shape[0]),
                "torch_peak_mib": round(torch.cuda.max_memory_allocated() / 2 ** 20)}
        if isinstance(parsed, str):
            return [], {**info, "unparsed": raw[:500]}
        segments = [{"start": float(s.get("Start") or 0.0), "end": float(s.get("End") or 0.0),
                     "speaker": s.get("Speaker"), "text": str(s.get("Content", "")).strip()}
                    for s in parsed if isinstance(s, dict)]
        return segments, info


def _write(sf, path: Path, wav, rate: int) -> None:
    tmp = path.with_suffix(".tmp.wav")
    sf.write(tmp, wav, rate)
    tmp.rename(path)


class SimEngine:
    """Moteur déterministe pour la CI : mêmes appels, durées, texte et voix simulés, aucun fichier audio."""

    CARD_MIB, DESKTOP_MIB = 8192, 1500
    VIBE_MIB, WHISPER_MIB = 6300, 1500

    def __init__(self) -> None:
        self.used = self.DESKTOP_MIB

    def total_mib(self) -> int:
        return self.CARD_MIB

    def synthesize(self, corpus_dir: Path) -> dict[str, float]:
        return {line["id"]: 0.33 * len(line["text"].split()) for line in vc.lines()}

    def mix(self, corpus_dir: Path, placed: list[dict], total_s: float) -> None:
        return None

    def load_audio(self, corpus_dir: Path, rate: int, repeats: int, period: float):
        return None

    def vram(self) -> int:
        return self.used

    def load_whisper(self):
        self.used += self.WHISPER_MIB
        return "whisper"

    def download_vibevoice(self) -> None:
        return None

    def preflight(self) -> dict:
        return {"capability": "6.1", "bnb": "simulé", "finite": True}

    def load_vibevoice(self):
        self.used += self.VIBE_MIB
        return {"model": "vibevoice"}


def _sim_segments(reference: list[dict], start: float, end: float, labels: bool) -> list[dict]:
    """Répliques du morceau, une faute sur les noms propres ; voix numérotées dans l'ordre d'apparition du morceau."""
    order: dict[str, int] = {}
    out = []
    for line in reference:
        mid = (line["start"] + line["end"]) / 2
        if start <= mid < end:
            speaker = order.setdefault(line["speaker"], len(order)) if labels else None
            text = line["text"].replace("Ysolde", "Isolde")
            out.append({"start": line["start"] - start, "end": line["end"] - start, "speaker": speaker, "text": text})
    return out


# --- Cas ---------------------------------------------------------------------------------------------------------


def build_salon(engine, corpus_dir: Path) -> dict:
    corpus_dir.mkdir(parents=True, exist_ok=True)
    manifest = corpus_dir / "salon.json"
    if manifest.exists():
        return {**json.loads(manifest.read_text(encoding="utf-8")), "status": "ok", "reused": True}
    start = time.perf_counter()
    durations = engine.synthesize(corpus_dir)
    placed, total_s = ev.timeline(durations)
    engine.mix(corpus_dir, placed, total_s)
    result = {"lines": placed, "dialogue_s": total_s, "synth_s": round(time.perf_counter() - start, 1)}
    if not isinstance(engine, SimEngine):  # en simulation, rien n'est écrit dans le cache
        manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    return {**result, "status": "ok", "reused": False}


def run_transcription(engine, case: dict, salon: dict, corpus_dir: Path) -> dict:
    sim = isinstance(engine, SimEngine)
    period = salon["dialogue_s"]
    reference, repeats = ev.repeat(salon["lines"], period, vc.HOUR_S if case["audio"] == "heure" else period)
    audio_s = period * repeats
    vibe = case["engine"] == "vibevoice"
    rate = vc.VIBE_RATE if vibe else vc.WHISPER_RATE
    audio = engine.load_audio(corpus_dir, rate, repeats, period)
    start = time.perf_counter()
    handle = engine.load_vibevoice() if vibe else engine.load_whisper()
    load_s = 25.0 if sim else time.perf_counter() - start
    hypothesis, pieces = [], []
    done_s, stopped = 0.0, None
    for index, (begin, end) in enumerate(ev.chunks(audio_s, case["chunk_s"])):
        piece = None if sim else audio[int(begin * rate): int(end * rate)]
        t0 = time.perf_counter()
        info: dict = {}
        if sim:
            segments = _sim_segments(reference, begin, end, labels=vibe)
            elapsed = (end - begin) * (0.9 if vibe else 0.05)
        else:
            if vibe:
                segments, info = engine.transcribe_vibevoice(handle, piece, long=case["chunk_s"] is None)
            else:
                segments = engine.transcribe_whisper(handle, piece)
            elapsed = time.perf_counter() - t0
        for seg in segments:
            hypothesis.append({**seg, "chunk": index, "start": round(seg["start"] + begin, 2),
                               "end": round(seg["end"] + begin, 2)})
        pieces.append({"chunk": index, "audio_s": round(end - begin, 2), "gen_s": round(elapsed, 2),
                       "segments": len(segments), "vram_mib": engine.vram(), **info})
        print(f"  morceau {index + 1} : {end - begin:.0f} s en {elapsed:.1f} s, {len(segments)} segments", flush=True)
        if index == 2 and not any(ev.is_speech(s["text"]) for s in hypothesis):
            # Inutile de passer des heures sur une sortie illisible (NaN en fp16, format inattendu).
            raise RuntimeError(f"aucune parole reconnue sur les trois premiers morceaux : {pieces[-1]}")
        done_s = end
        projected = sum(p["gen_s"] for p in pieces) / done_s
        if index >= 4 and done_s < audio_s and projected > vc.STOP_RTF:
            # Mesures sur la partie faite plutôt qu'un dépassement de délai qui n'en garderait aucune.
            stopped = f"arrêté après {done_s:.0f} s d'audio : {projected:.1f} × la durée en projection"
            break
    reference = [line for line in reference if line["end"] <= done_s]
    gen_s = sum(p["gen_s"] for p in pieces)
    return {"status": "ok", "audio_s": round(done_s, 1), "planned_s": round(audio_s, 1), "stopped": stopped,
            "repeats": repeats, "load_s": round(load_s, 1),
            "gen_s": round(gen_s, 1), "rtf": gen_s / done_s, "pieces": pieces,
            "words": ev.word_errors(reference, hypothesis, period),
            "speakers": ev.speaker_scores(reference, hypothesis),
            # Le texte d'une répétition suffit à relire le modèle ; les autres répétitions sont le même dialogue.
            "sample": [s for s in hypothesis if s["start"] < period]}


def _find(case_id: str) -> dict:
    for case in vc.CASES:
        if case["id"] == case_id:
            return case
    raise SystemExit(f"cas inconnu : {case_id}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True, help="salon, preflight, download, ou l'id d'un cas")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--corpus-dir", type=Path, required=True)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    engine = SimEngine() if args.simulate else RealEngine()
    result_path = args.out / "cases" / f"{args.case}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)

    if args.case in ("salon", "preflight", "download"):
        try:
            if args.case == "salon":
                result = build_salon(engine, args.corpus_dir)
            elif args.case == "preflight":
                checks = engine.preflight()
                result = {"status": "ok" if checks["finite"] else "error", "checks": checks}
            else:
                engine.download_vibevoice()
                result = {"status": "ok"}
        except Exception as exc:  # noqa: BLE001
            result = _failure(exc)
        result["id"] = args.case
        result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        return

    case = _find(args.case)
    salon = json.loads((args.out / "cases" / "salon.json").read_text(encoding="utf-8"))
    sampler = PeakSampler(interval=1.0)
    with sampler:
        try:
            result = run_transcription(engine, case, salon, args.corpus_dir)
        except Exception as exc:  # noqa: BLE001 - un manque de mémoire est un résultat du banc
            result = _failure(exc)
    vram = sampler.summary()
    if args.simulate:
        peak = SimEngine.DESKTOP_MIB + (SimEngine.VIBE_MIB if case["engine"] == "vibevoice" else SimEngine.WHISPER_MIB)
        vram = {"baseline_mib": SimEngine.DESKTOP_MIB, "peak_mib": peak, "delta_mib": peak - SimEngine.DESKTOP_MIB}
    total = engine.total_mib()
    vram["overflow"] = bool(total and vram.get("peak_mib") and vram["peak_mib"] >= total - vc.OVERFLOW_MARGIN_MIB)
    result.update({"id": case["id"], "case": case, "vram": vram})
    result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
