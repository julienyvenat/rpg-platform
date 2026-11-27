"""Exécute un seul cas du banc (un modèle, une précision) dans un processus dédié.

Le processus se termine après le cas : la VRAM est rendue entièrement avant le suivant,
et un plantage (OOM, pilote) n'interrompt pas le reste du banc.
"""

from __future__ import annotations

import argparse
import json
import time
import traceback
from pathlib import Path

from . import config
from .vram import PeakSampler


def _case(kind: str, case_id: str) -> dict:
    cases = config.TTS_CASES if kind == "tts" else config.IMAGE_CASES
    for case in cases:
        if case["id"] == case_id:
            return case
    raise SystemExit(f"cas inconnu : {kind}/{case_id}")


def _dtype(name: str):
    import torch

    return {"float32": torch.float32, "float16": torch.float16}[name]


def _torch_peak_mib() -> int:
    import torch

    return int(torch.cuda.max_memory_allocated() / 2**20)


def run_tts(case: dict, out: Path) -> dict:
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel

    audio_dir = out / "audio" / case["id"]
    audio_dir.mkdir(parents=True, exist_ok=True)
    refs_dir = out / "refs"
    refs_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    model = Qwen3TTSModel.from_pretrained(case["model"], device_map="cuda:0", dtype=_dtype(case["dtype"]))
    load_s = time.perf_counter() - t0
    samples = []

    def timed(fn, **kwargs):
        torch.cuda.synchronize()
        start = time.perf_counter()
        wavs, sr = fn(**kwargs)
        torch.cuda.synchronize()
        elapsed = time.perf_counter() - start
        return wavs[0], sr, elapsed

    if case["mode"] == "design":
        # Préchauffage hors mesure.
        model.generate_voice_design(text="Bonjour.", language=config.LANGUAGE, instruct=config.VOICES[0]["instruct"])
        for voice in config.VOICES:
            wav, sr, elapsed = timed(model.generate_voice_design, text=voice["ref_text"],
                                     language=config.LANGUAGE, instruct=voice["instruct"])
            path = audio_dir / f"{voice['id']}_design.wav"
            sf.write(path, wav, sr)
            ref = refs_dir / f"{voice['id']}.wav"
            if not ref.exists():
                # Première voix conçue avec succès : référence pour les cas de clonage.
                sf.write(ref, wav, sr)
                (refs_dir / f"{voice['id']}.txt").write_text(voice["ref_text"], encoding="utf-8")
            samples.append({"file": str(path.relative_to(out)), "kind": "design", "voice": voice["id"],
                            "gen_s": elapsed, "audio_s": len(wav) / sr})
    else:
        voices = [v for v in config.VOICES if (refs_dir / f"{v['id']}.wav").exists()]
        if not voices:
            return {"status": "skipped", "reason": "aucune voix de référence (VoiceDesign a échoué)", "load_s": load_s}
        warm = model.create_voice_clone_prompt(ref_audio=str(refs_dir / f"{voices[0]['id']}.wav"),
                                               ref_text=voices[0]["ref_text"], x_vector_only_mode=False)
        model.generate_voice_clone(text="Bonjour.", language=config.LANGUAGE, voice_clone_prompt=warm)
        for voice in voices:
            ref_text = (refs_dir / f"{voice['id']}.txt").read_text(encoding="utf-8")
            start = time.perf_counter()
            prompt = model.create_voice_clone_prompt(ref_audio=str(refs_dir / f"{voice['id']}.wav"),
                                                     ref_text=ref_text, x_vector_only_mode=False)
            prompt_s = time.perf_counter() - start
            for index, line in enumerate(config.LINES):
                wav, sr, elapsed = timed(model.generate_voice_clone, text=line,
                                         language=config.LANGUAGE, voice_clone_prompt=prompt)
                path = audio_dir / f"{voice['id']}_ligne{index + 1}.wav"
                sf.write(path, wav, sr)
                samples.append({"file": str(path.relative_to(out)), "kind": "clone", "voice": voice["id"],
                                "gen_s": elapsed, "audio_s": len(wav) / sr, "prompt_s": prompt_s})

    return {"status": "ok", "load_s": load_s, "torch_peak_mib": _torch_peak_mib(), "samples": samples}


def run_image(case: dict, out: Path) -> dict:
    import numpy as np
    import torch
    from diffusers import StableDiffusionPipeline, StableDiffusionXLPipeline

    image_dir = out / "images" / case["id"]
    image_dir.mkdir(parents=True, exist_ok=True)
    kwargs = {"torch_dtype": _dtype(case["dtype"]), "variant": "fp16", "use_safetensors": True}
    t0 = time.perf_counter()
    if case["family"] == "sdxl":
        pipe = StableDiffusionXLPipeline.from_pretrained(case["model"], **kwargs)
    else:
        pipe = StableDiffusionPipeline.from_pretrained(case["model"], safety_checker=None,
                                                       requires_safety_checker=False, **kwargs)
    if case["offload"]:
        pipe.enable_model_cpu_offload()
    else:
        pipe.to("cuda")
    pipe.enable_vae_slicing()
    load_s = time.perf_counter() - t0
    size = {"width": case["width"], "height": case["height"]}

    pipe(prompt=config.PORTRAITS[0], num_inference_steps=4, **size)  # préchauffage
    samples = []
    for p_index, subject in enumerate(config.PORTRAITS):
        for seed in config.SEEDS:
            generator = torch.Generator(device="cpu").manual_seed(seed)
            torch.cuda.synchronize()
            start = time.perf_counter()
            image = pipe(prompt=f"{subject}, {config.PORTRAIT_STYLE}", negative_prompt=config.NEGATIVE_PROMPT,
                         num_inference_steps=case["steps"], generator=generator, **size).images[0]
            torch.cuda.synchronize()
            elapsed = time.perf_counter() - start
            path = image_dir / f"portrait{p_index + 1}_seed{seed}.png"
            image.save(path)
            black = float(np.asarray(image).mean()) < 2.0  # NaN en demi-précision -> image noire
            samples.append({"file": str(path.relative_to(out)), "gen_s": elapsed, "black": black})

    return {"status": "ok", "load_s": load_s, "torch_peak_mib": _torch_peak_mib(), "samples": samples}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", choices=["tts", "image"], required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    case = _case(args.kind, args.case)
    result_path = args.out / "cases" / f"{args.case}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)

    sampler = PeakSampler()
    with sampler:
        try:
            result = run_tts(case, args.out) if args.kind == "tts" else run_image(case, args.out)
        except Exception as exc:  # noqa: BLE001 - tout échec est consigné dans le rapport
            oom = "out of memory" in str(exc).lower() or type(exc).__name__ == "OutOfMemoryError"
            result = {"status": "oom" if oom else "error", "error": f"{type(exc).__name__}: {exc}"[:2000],
                      "traceback": traceback.format_exc()[-4000:]}
    result.update({"id": case["id"], "kind": args.kind, "case": case, "vram": sampler.summary()})
    result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
