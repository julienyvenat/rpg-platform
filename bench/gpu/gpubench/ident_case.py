"""Exécute un cas du banc d'identité v1.2 dans un processus dédié : voix (Qwen3-TTS ou Fish Speech), ComfyUI ou
LivePortrait.

Comme pour les autres bancs, le processus se termine après le cas : la VRAM est rendue avant le suivant et un
plantage n'arrête pas le banc. Les voix sont écrites en Ogg Vorbis dans `audio/<cas>/`, les portraits ComfyUI dans
`images/<cas>/` (avec leur recette dans le PNG) et les vidéos LivePortrait dans `videos/<cas>/`.

`--simulate` remplace les modèles par un moteur déterministe sans GPU ni dépendance : la CI fait tourner tout le
kit ainsi (orchestration, rapport), sans rien télécharger ni écrire de média.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

from . import ident_config as ic
from . import portrait_config as pc
from .vram import PeakSampler


def _is_oom(exc: BaseException) -> bool:
    return "out of memory" in str(exc).lower() or type(exc).__name__ == "OutOfMemoryError"


def _failure(exc: BaseException) -> dict:
    return {"status": "oom" if _is_oom(exc) else "error", "error": f"{type(exc).__name__}: {exc}"[:2000],
            "traceback": traceback.format_exc()[-4000:]}


def _timed(fn, *args, **kwargs):
    start = time.perf_counter()
    value = fn(*args, **kwargs)
    return value, time.perf_counter() - start


def refs_dir(out: Path) -> Path:
    return out / "refs"


# --- Moteurs -----------------------------------------------------------------------------------------------------


class RealEngine:
    """Qwen3-TTS, Fish Speech, ComfyUI (serveur lancé à part) et LivePortrait (sa commande) sur la vraie carte."""

    def __init__(self, cache: Path, device: str = "cuda") -> None:
        self.cache = cache
        self.device = device

    # Voix de référence et clonage Qwen3-TTS (image du banc des PNJ : qwen-tts).
    def design_refs(self, out: Path) -> list[str]:
        """Conçoit les voix de référence avec VoiceDesign 1.7B fp32 ; une voix déjà conçue est réutilisée."""
        import soundfile as sf
        import torch
        from qwen_tts import Qwen3TTSModel

        refs = refs_dir(out)
        refs.mkdir(parents=True, exist_ok=True)
        missing = [v for v in ic.VOICES if not (refs / f"{v['id']}.wav").exists()]
        if missing:
            from huggingface_hub import snapshot_download

            path = snapshot_download(ic.QWEN["design"], revision=ic.QWEN["design_revision"])
            model = Qwen3TTSModel.from_pretrained(path, device_map=self._map(), dtype=torch.float32)
            for voice in missing:
                self._seed(ic.SEED)
                wavs, sr = model.generate_voice_design(text=voice["ref_text"], language=ic.LANGUAGE,
                                                       instruct=voice["instruct"])
                sf.write(refs / f"{voice['id']}.wav", wavs[0], sr)
                (refs / f"{voice['id']}.txt").write_text(voice["ref_text"], encoding="utf-8")
            del model
            self._free()
        return [v["id"] for v in ic.VOICES if (refs / f"{v['id']}.wav").exists()]

    def load_voice(self, case: dict):
        import torch

        if case["engine"] == "qwen":
            from qwen_tts import Qwen3TTSModel

            model = Qwen3TTSModel.from_pretrained(ic.QWEN["clone"], device_map=self._map(), dtype=torch.float32)
            return {"engine": "qwen", "model": model, "prompts": {}}
        from huggingface_hub import snapshot_download

        from fish_speech.inference_engine import TTSInferenceEngine
        from fish_speech.models.dac.inference import load_model
        from fish_speech.models.text2semantic.inference import launch_thread_safe_queue

        # Dépôt « gated » : snapshot_download lit le jeton dans HF_TOKEN.
        path = Path(snapshot_download(ic.FISH["repo"], revision=ic.FISH["revision"], local_dir=self.cache / "fish"))
        precision = {"float32": torch.float32, "float16": torch.half}[case["dtype"]]
        queue = launch_thread_safe_queue(checkpoint_path=str(path), device=self.device, precision=precision,
                                         compile=False)
        decoder = load_model(config_name="modded_dac_vq", checkpoint_path=str(path / "codec.pth"), device=self.device)
        engine = TTSInferenceEngine(llama_queue=queue, decoder_model=decoder, precision=precision, compile=False)
        self._sync()
        return {"engine": "fish", "tts": engine, "queue": queue}

    def speak(self, handle: dict, voice_id: str, text: str, out: Path):
        """(audio mono float32, fréquence) pour `text` dit avec la voix de référence `voice_id`."""
        refs = refs_dir(out)
        ref_wav, ref_text = refs / f"{voice_id}.wav", (refs / f"{voice_id}.txt").read_text(encoding="utf-8")
        if handle["engine"] == "qwen":
            model = handle["model"]
            if voice_id not in handle["prompts"]:
                handle["prompts"][voice_id] = model.create_voice_clone_prompt(
                    ref_audio=str(ref_wav), ref_text=ref_text, x_vector_only_mode=False)
            self._seed(ic.SEED)
            wavs, sr = model.generate_voice_clone(text=text, language=ic.LANGUAGE,
                                                  voice_clone_prompt=handle["prompts"][voice_id])
            self._sync()
            return wavs[0], sr
        from fish_speech.utils.schema import ServeReferenceAudio, ServeTTSRequest

        request = ServeTTSRequest(text=text, references=[ServeReferenceAudio(audio=ref_wav.read_bytes(), text=ref_text)],
                                  seed=ic.SEED, use_memory_cache="on", format="wav", normalize=False)
        final = None
        for result in handle["tts"].inference(request):
            if result.code == "error":
                raise RuntimeError(str(result.error))
            if result.code == "final":
                final = result.audio
        if final is None:
            raise RuntimeError("Fish Speech n'a rendu aucun audio")
        self._sync()
        sr, audio = final
        return audio, sr

    def unload_voice(self, handle: dict) -> None:
        if handle.get("queue") is not None:
            handle["queue"].put(None)  # arrête le fil du modèle de langue
        handle.clear()
        self._free()

    def save_audio(self, path: Path, audio, sr: int) -> None:
        import numpy as np
        import soundfile as sf

        path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(path, np.asarray(audio, dtype=np.float32), sr, format="OGG", subtype="VORBIS")

    # ComfyUI : serveur lancé dans le conteneur, recettes envoyées par son API HTTP.
    def comfy_start(self, out: Path, case: dict = ic.COMFY_CASE):
        home = Path(os.environ.get("COMFY_HOME", "/opt/comfyui"))
        from huggingface_hub import hf_hub_download

        # Poids dans le cache Hugging Face (volume conservé), lien dans le dossier des modèles de ComfyUI.
        if case.get("model") == "flux2":
            k = pc.FLUX2_KLEIN
            files = [("diffusion_models", k["diffusion_repo"], k["diffusion_file"], k["diffusion_revision"]),
                     ("text_encoders", k["text_encoder_repo"], k["text_encoder_file"], k["text_encoder_revision"]),
                     ("vae", k["support_repo"], k["vae_file"], k["support_revision"])]
            # Poids fp8, calculs en fp32 (Pascal, choix automatique de ComfyUI). Cache classique, indépendant de la
            # RAM libre : la 2e graine d'un même prompt réutilise toujours l'encodage du texte.
            flags = ["--cache-classic"]
        else:
            files = [("checkpoints", ic.COMFY["repo"], ic.COMFY["checkpoint"], ic.COMFY["revision"])]
            # Pascal : fp32 imposé comme au serveur GPU ; aucun cache de nœuds, pour recalculer chaque reproduction.
            flags = ["--force-fp32", "--cache-none"]
        for folder, repo, filename, revision in files:
            weights = Path(hf_hub_download(repo, filename, revision=revision))
            link = home / "models" / folder / Path(filename).name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.unlink(missing_ok=True)
            link.symlink_to(weights)
        output = out / "images" / case["id"]
        output.mkdir(parents=True, exist_ok=True)
        inputs = out / "entrees" / case["id"]
        inputs.mkdir(parents=True, exist_ok=True)
        log = (out / "logs" / f"comfyui-serveur-{case['id']}.log").open("w", encoding="utf-8")
        proc = subprocess.Popen([sys.executable, "main.py", "--listen", "127.0.0.1", "--port", "8188", *flags,
                                 "--disable-auto-launch", "--output-directory", str(output),
                                 "--input-directory", str(inputs), "--database-url", "sqlite:///:memory:"],
                                cwd=home, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"ComfyUI s'est arrêté au démarrage (code {proc.returncode}), voir "
                                   f"logs/comfyui-serveur-{case['id']}.log")
            try:
                urllib.request.urlopen("http://127.0.0.1:8188/system_stats", timeout=5).read()
                return {"proc": proc, "log": log, "output": output, "inputs": inputs}
            except OSError:
                time.sleep(2)
        proc.kill()
        raise RuntimeError("ComfyUI ne répond pas après 10 min")

    def comfy_input(self, server: dict, image: Path) -> str:
        """Copie un portrait dans le dossier d'entrée de ComfyUI (image de référence) et rend son nom."""
        shutil.copyfile(image, server["inputs"] / image.name)
        return image.name

    def ram_peak_mib(self, server: dict) -> int | None:
        """Pic de mémoire vive du serveur ComfyUI (VmHWM), à lire avant de l'arrêter."""
        try:
            status = Path(f"/proc/{server['proc'].pid}/status").read_text()
            return int(next(line.split()[1] for line in status.splitlines() if line.startswith("VmHWM:"))) // 1024
        except (OSError, ValueError, StopIteration):
            return None

    def comfy_run(self, server: dict, recipe: dict) -> Path:
        """Envoie une recette, attend la fin, rend le PNG produit."""
        body = json.dumps({"prompt": recipe}).encode()
        request = urllib.request.Request("http://127.0.0.1:8188/prompt", data=body,
                                         headers={"Content-Type": "application/json"})
        try:
            prompt_id = json.loads(urllib.request.urlopen(request, timeout=30).read())["prompt_id"]
        except urllib.error.HTTPError as exc:  # recette refusée : ComfyUI dit quel nœud et pourquoi
            raise RuntimeError(f"ComfyUI refuse la recette : {exc.read().decode(errors='replace')[-1500:]}") from None
        while True:
            history = json.loads(urllib.request.urlopen(f"http://127.0.0.1:8188/history/{prompt_id}", timeout=30).read())
            entry = history.get(prompt_id)
            if entry and entry.get("status", {}).get("completed"):
                break
            if entry and entry.get("status", {}).get("status_str") == "error":
                # Type et message de l'exception en tête : un manque de mémoire doit rester reconnaissable.
                errors = [m[1] for m in entry["status"].get("messages", []) if m[0] == "execution_error"]
                detail = "; ".join(f"{e.get('exception_type')}: {e.get('exception_message')}" for e in errors)
                raise RuntimeError(f"ComfyUI : {detail or json.dumps(entry['status'].get('messages'))}"[:1500])
            time.sleep(0.5)
        image = next(img for node in entry["outputs"].values() for img in node.get("images", []))
        return server["output"] / image.get("subfolder", "") / image["filename"]

    def recipe_from_png(self, path: Path) -> dict:
        """La recette que ComfyUI a enregistrée dans le PNG (texte « prompt ») : c'est elle qui sert à refaire l'image."""
        from PIL import Image

        with Image.open(path) as image:
            return json.loads(image.text["prompt"])

    def mean_diff(self, a: Path, b: Path) -> float:
        import numpy as np
        from PIL import Image

        with Image.open(a) as left, Image.open(b) as right:
            x = np.asarray(left.convert("RGB"), dtype=np.float32)
            y = np.asarray(right.convert("RGB"), dtype=np.float32)
        return float(np.abs(x - y).mean()) if x.shape == y.shape else 255.0

    def black(self, path: Path) -> bool:
        import numpy as np
        from PIL import Image

        with Image.open(path) as image:
            return float(np.asarray(image.convert("RGB")).mean()) < 2.0  # NaN -> image noire

    def comfy_stop(self, server: dict) -> None:
        server["proc"].terminate()
        try:
            server["proc"].wait(timeout=30)
        except subprocess.TimeoutExpired:
            server["proc"].kill()
        server["log"].close()

    # LivePortrait : sa commande, dans son dossier.
    def liveportrait(self, case: dict, source: Path, out: Path) -> dict:
        home = Path(os.environ.get("LIVEPORTRAIT_HOME", "/opt/liveportrait"))
        weights = home / "pretrained_weights"  # lien vers le volume du cache (Dockerfile.liveportrait)
        weights.resolve().mkdir(parents=True, exist_ok=True)  # la cible du lien n'existe pas sur un volume neuf
        if not (weights / "liveportrait").exists():
            from huggingface_hub import snapshot_download

            snapshot_download(ic.LIVEPORTRAIT["repo"], revision=ic.LIVEPORTRAIT["revision"], local_dir=weights,
                              allow_patterns=["liveportrait/*", "insightface/*"])
        target = out / "videos" / case["id"]
        target.mkdir(parents=True, exist_ok=True)
        cmd = [sys.executable, "inference.py", "-s", str(source), "-d", str(home / ic.LP_DRIVING), "-o", str(target),
               "--flag_use_half_precision" if case["half"] else "--no_flag_use_half_precision"]
        proc = subprocess.run(cmd, cwd=home, capture_output=True, text=True)
        print(proc.stdout[-4000:], proc.stderr[-4000:], sep="\n", flush=True)
        if proc.returncode != 0:
            raise RuntimeError(f"LivePortrait code {proc.returncode} : {proc.stderr.strip()[-1500:]}")
        videos = sorted(p for p in target.glob("*.mp4") if "_concat" not in p.name)
        if not videos:
            raise RuntimeError("LivePortrait n'a écrit aucune vidéo")
        return {"file": str(videos[0].relative_to(out)), "video_s": self._duration(videos[0])}

    def first_run_warm(self, case: dict, source: Path, out: Path) -> None:
        """Premier passage hors mesure : téléchargement des poids et compilation des noyaux."""
        self.liveportrait({**case, "id": case["id"] + "-prechauffage"}, source, out)

    def _duration(self, path: Path) -> float:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              str(path)], capture_output=True, text=True, check=True).stdout
        return float(out.strip())

    def _map(self) -> str:
        return "cuda:0" if self.device == "cuda" else "cpu"

    def _seed(self, seed: int) -> None:
        import torch

        torch.manual_seed(seed)

    def _sync(self) -> None:
        if self.device == "cuda":
            import torch

            torch.cuda.synchronize()

    def _free(self) -> None:
        gc.collect()
        if self.device == "cuda":
            import torch

            torch.cuda.empty_cache()
            torch.cuda.synchronize()


class SimEngine:
    """Moteur déterministe pour la CI : mêmes appels que RealEngine, durées et mesures simulées, aucun fichier média."""

    RTF = {"qwen-base-1.7b-fp32": 5.6, "fish-s1mini-fp32": 2.4, "fish-s1mini-fp16": 1.9}
    SECONDS = {"neutre": 4.0, "peur": 5.5, "colere": 5.0, "menace": 4.5}
    IMAGE_S, LOAD_S = 16.0, 25.0
    LP_S_PER_VIDEO_S = {"liveportrait-fp32": 4.0, "liveportrait-fp16": 2.5}

    def __init__(self) -> None:
        self.clock = 0.0

    def design_refs(self, out: Path) -> list[str]:
        return [v["id"] for v in ic.VOICES]

    def load_voice(self, case: dict):
        return {"engine": case["engine"], "case": case["id"]}

    def speak(self, handle: dict, voice_id: str, text: str, out: Path):
        line = next(line for line in ic.LINES if line["text"] in text)
        return {"seconds": self.SECONDS[line["id"]]}, 44100

    def speak_seconds(self, handle: dict, audio: dict) -> float:
        return self.RTF[handle["case"]] * audio["seconds"]

    def audio_seconds(self, audio: dict, sr: int) -> float:
        return audio["seconds"]

    def unload_voice(self, handle: dict) -> None:
        handle.clear()

    def save_audio(self, path: Path, audio, sr: int) -> None:
        return None

    def comfy_start(self, out: Path, case: dict = ic.COMFY_CASE):
        return {"output": Path("/simulation")}

    def comfy_run(self, server: dict, recipe: dict) -> Path:
        prefix = next(node["inputs"]["filename_prefix"] for node in recipe.values() if node["class_type"] == "SaveImage")
        return Path("/simulation") / f"{prefix}.png"

    def comfy_input(self, server: dict, image: Path) -> str:
        return image.name

    def ram_peak_mib(self, server: dict) -> int | None:
        return 9000

    def recipe_from_png(self, path: Path) -> dict:
        portrait = next(p for p in ic.PORTRAITS if p["id"] in path.stem)
        seed = int(path.stem.rsplit("seed", 1)[1].split("-")[0])
        return ic.workflow(portrait["prompt"], seed, path.stem)

    def mean_diff(self, a: Path, b: Path) -> float:
        return 0.0 if "variante" not in b.stem else 21.0

    def black(self, path: Path) -> bool:
        return False

    def comfy_stop(self, server: dict) -> None:
        return None

    def liveportrait(self, case: dict, source: Path, out: Path) -> dict:
        return {"file": None, "video_s": 3.2}

    def first_run_warm(self, case: dict, source: Path, out: Path) -> None:
        return None


# --- Voix ----------------------------------------------------------------------------------------------------------


def _audio_seconds(engine, audio, sr: int) -> float:
    if isinstance(engine, SimEngine):
        return engine.audio_seconds(audio, sr)
    import numpy as np

    return len(np.asarray(audio).reshape(-1)) / sr


def run_voice(engine, case: dict, out: Path) -> dict:
    """Clone chaque réplique avec chaque voix de référence ; Fish Speech la dit avec, puis sans marqueur d'émotion."""
    sim = isinstance(engine, SimEngine)
    voices = engine.design_refs(out) if case["engine"] == "qwen" else [
        v["id"] for v in ic.VOICES if sim or (refs_dir(out) / f"{v['id']}.wav").exists()]
    if not voices:
        return {"status": "skipped", "error": "aucune voix de référence (étape Qwen3-TTS en échec ?)", "samples": []}
    handle, load_s = _timed(engine.load_voice, case)
    if sim:
        load_s = engine.LOAD_S
    samples: list[dict] = []
    variants = [False, True] if case["engine"] == "fish" else [False]
    try:
        # Préchauffage hors mesure (premier appel : allocation, encodage de la référence).
        engine.speak(handle, voices[0], ic.LINES[0]["text"], out)
        for voice in voices:
            for line in ic.LINES:
                for marker in variants:
                    if marker and not line["marker"]:
                        continue
                    text = ic.fish_text(line, marker)
                    name = f"{voice}-{line['id']}{'-marqueur' if marker else ''}"
                    try:
                        (audio, sr), gen_s = _timed(engine.speak, handle, voice, text, out)
                        seconds = _audio_seconds(engine, audio, sr)
                        if sim:
                            gen_s = engine.speak_seconds(handle, audio)
                        rel = f"audio/{case['id']}/{name}.ogg"
                        engine.save_audio(out / rel, audio, sr)
                        samples.append({"voice": voice, "line": line["id"], "emotion": line["emotion"],
                                        "marker": line["marker"] if marker else None, "text": text, "status": "ok",
                                        "gen_s": gen_s, "audio_s": seconds, "file": None if sim else rel})
                    except Exception as exc:  # noqa: BLE001 - une réplique en échec est un résultat du banc
                        failure = _failure(exc)
                        failure.pop("traceback", None)
                        samples.append({"voice": voice, "line": line["id"], "emotion": line["emotion"],
                                        "marker": line["marker"] if marker else None, "text": text, **failure})
                        if failure["status"] == "oom":
                            raise
    finally:
        engine.unload_voice(handle)
    return {"status": "ok", "load_s": load_s, "samples": samples}


# --- ComfyUI -------------------------------------------------------------------------------------------------------


def run_comfy(engine, out: Path) -> dict:
    """Chaque portrait est fait, puis refait depuis la recette lue dans son PNG (même image attendue), puis décliné
    en variante (même graine, un détail du texte change)."""
    sim = isinstance(engine, SimEngine)
    server, start_s = _timed(engine.comfy_start, out)
    samples: list[dict] = []
    try:
        # Préchauffage hors mesure : chargement du modèle dans ComfyUI.
        warm = ic.workflow(ic.PORTRAITS[0]["prompt"], 1, "prechauffage")
        warm["5"]["inputs"]["steps"] = 4
        _, load_s = _timed(engine.comfy_run, server, warm)
        if sim:
            load_s = engine.LOAD_S
        for portrait in ic.PORTRAITS:
            for seed in ic.SEEDS:
                name = f"{portrait['id']}-seed{seed}"
                try:
                    original, gen_s = _timed(engine.comfy_run, server, ic.workflow(portrait["prompt"], seed, name))
                    recipe = engine.recipe_from_png(original)
                    recipe["7"]["inputs"]["filename_prefix"] = f"{name}-reproduction"
                    copy, again_s = _timed(engine.comfy_run, server, recipe)
                    variant_recipe = json.loads(json.dumps(recipe))
                    variant_recipe["2"]["inputs"]["text"] += ic.VARIANT_SUFFIX
                    variant_recipe["7"]["inputs"]["filename_prefix"] = f"{name}-variante"
                    variant = engine.comfy_run(server, variant_recipe)
                    if sim:
                        gen_s = again_s = engine.IMAGE_S
                    samples.append({"portrait": portrait["id"], "seed": seed, "status": "ok", "gen_s": gen_s,
                                    "reproduce_s": again_s, "black": engine.black(original),
                                    "recipe_seed": recipe["5"]["inputs"]["seed"],
                                    "reproduction_diff": engine.mean_diff(original, copy),
                                    "variant_diff": engine.mean_diff(original, variant),
                                    "files": None if sim else [str(p.relative_to(out)) for p in (original, copy, variant)]})
                except Exception as exc:  # noqa: BLE001
                    failure = _failure(exc)
                    failure.pop("traceback", None)
                    samples.append({"portrait": portrait["id"], "seed": seed, **failure})
                    if failure["status"] == "oom":
                        raise
    finally:
        engine.comfy_stop(server)
    return {"status": "ok", "start_s": start_s, "load_s": load_s, "samples": samples}


# --- Portraits comparés : SD 1.5 et FLUX.2 klein, prompts court et riche, variantes (YVE-495) ----------------------


def run_portraits(engine, case: dict, out: Path) -> dict:
    """Toutes les images de `portrait_config.plan()` avec un moteur. Une image en échec est consignée et le banc
    continue, sauf un manque de mémoire, qui arrête le cas : c'est la réponse « ça ne tient pas »."""
    sim = isinstance(engine, SimEngine)
    workflow = pc.WORKFLOWS[case["model"]]
    server, start_s = _timed(engine.comfy_start, out, case)
    made: dict[str, Path] = {}
    samples: list[dict] = []
    ram_mib = None
    status = "ok"
    try:
        # Préchauffage hors mesure : chargement des modèles dans ComfyUI.
        _, load_s = _timed(engine.comfy_run, server, workflow("warm-up portrait", 1, "prechauffage"))
        if sim:
            load_s = engine.LOAD_S
        for item in pc.plan():
            text = pc.text_for(item, case["model"])
            sample = {k: item[k] for k in ("name", "npc", "kind", "seed", "variant")}
            try:
                if item["reference"] and item["reference"] not in made:
                    raise RuntimeError(f"portrait de référence absent : {item['reference']}")
                reference = engine.comfy_input(server, made[item["reference"]]) if item["reference"] else None
                image, gen_s = _timed(engine.comfy_run, server, workflow(text, item["seed"], item["name"], reference))
                if sim:
                    gen_s = engine.IMAGE_S
                made[item["name"]] = image
                sample.update(status="ok", gen_s=gen_s, black=engine.black(image),
                              file=None if sim else str(image.relative_to(out)))
            except Exception as exc:  # noqa: BLE001
                failure = _failure(exc)
                failure.pop("traceback", None)
                samples.append({**sample, **failure})
                if failure["status"] == "oom":
                    # Ça ne tient pas : le cas s'arrête, les images déjà faites restent dans le rapport.
                    status = "oom"
                    break
                continue
            samples.append(sample)
        ram_mib = engine.ram_peak_mib(server)
    finally:
        engine.comfy_stop(server)
    return {"status": status, "start_s": start_s, "load_s": load_s, "ram_peak_mib": ram_mib, "samples": samples}


# --- LivePortrait --------------------------------------------------------------------------------------------------


def lp_fallback() -> Path:
    return Path(os.environ.get("LIVEPORTRAIT_HOME", "/opt/liveportrait")) / ic.LP_SOURCE_FALLBACK


def lp_source(out: Path) -> Path:
    """Un portrait produit par ComfyUI s'il y en a un, sinon l'exemple livré avec LivePortrait."""
    made = sorted((out / "images" / ic.COMFY_CASE["id"]).glob(f"{ic.PORTRAITS[0]['id']}-seed*_.png"))
    made = [p for p in made if "reproduction" not in p.name and "variante" not in p.name]
    return made[0] if made else lp_fallback()


def run_liveportrait(engine, case: dict, out: Path) -> dict:
    sim = isinstance(engine, SimEngine)
    source = lp_source(out)
    try:
        engine.first_run_warm(case, source, out)
    except Exception:  # noqa: BLE001
        # Visage peint non détecté (« No face detected ») : la mesure se fait sur l'exemple livré.
        if source == lp_fallback():
            raise
        source = lp_fallback()
        engine.first_run_warm(case, source, out)
    video, gen_s = _timed(engine.liveportrait, case, source, out)
    if sim:
        gen_s = engine.LP_S_PER_VIDEO_S[case["id"]] * video["video_s"]
    return {"status": "ok", "source": source.name, "gen_s": gen_s, **video}


# --- Point d'entrée ------------------------------------------------------------------------------------------------


def find(case_id: str) -> dict:
    for case in [*ic.VOICE_CASES, ic.COMFY_CASE, *pc.CASES, *ic.LP_CASES]:
        if case["id"] == case_id:
            return case
    raise SystemExit(f"cas inconnu : {case_id}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("/cache/identite"))
    parser.add_argument("--device", default="cuda", help="cuda, ou cpu pour vérifier le chemin réel sans carte")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    engine = SimEngine() if args.simulate else RealEngine(args.cache, args.device)
    case = find(args.case)
    result_path = args.out / "cases" / f"{case['id']}.json"
    result_path.parent.mkdir(parents=True, exist_ok=True)

    sampler = PeakSampler(interval=0.5)
    with sampler:
        try:
            if case["engine"] in ("qwen", "fish"):
                result = run_voice(engine, case, args.out)
            elif case["engine"] == "comfy":
                result = run_comfy(engine, args.out)
            elif case["engine"] == "portraits":
                result = run_portraits(engine, case, args.out)
            else:
                result = run_liveportrait(engine, case, args.out)
        except Exception as exc:  # noqa: BLE001 - tout échec est consigné dans le rapport
            result = _failure(exc)
    vram = sampler.summary()
    if args.simulate:
        mib = {"qwen": 5900, "fish": 3600, "comfy": 4100, "portraits": 6500, "liveportrait": 2300}[case["engine"]]
        vram = {"baseline_mib": 1700, "peak_mib": 1700 + mib, "delta_mib": mib}
    result.update({"id": case["id"], "case": case, "vram": vram})
    result_path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
