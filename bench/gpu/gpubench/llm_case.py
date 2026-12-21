"""Exécute un cas du banc du modèle local dans un processus dédié : un modèle seul, ou un modèle avec un voisin.

Cas « modèle » : licence relue sur Hugging Face, téléchargement vérifié (sha256), démarrage de `llama-server` avec
une clé d'accès, contrôle que le moteur refuse toute requête sans la bonne clé (FIP-28), vitesse de narration,
consigne longue, puis le banc d'évaluation du MJ IA (rpg-gm-agents) branché sur ce serveur (FIP-26).

Cas « cohabitation » : le modèle chargé, on charge à côté la voix, les images ou Whisper, et chacun calcule à son
tour : tiennent-ils ensemble sur la carte ?

`--simulate` remplace la carte, le moteur et les modèles par un moteur déterministe (CI), sans rien télécharger.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import os
import secrets
import shutil
import subprocess
import tempfile
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

from . import llm_config as lc
from .vram import PeakSampler, query_used_mib

LLAMA_SERVER = os.environ.get("LLAMA_SERVER", "llama-server")
GM_AGENTS = os.environ.get("GM_AGENTS_BIN", "/opt/gm-agents/bin/rpg-gm-agents")
GM_AGENTS_PYTHON = os.environ.get("GM_AGENTS_PYTHON", "/opt/gm-agents/bin/python")


def _is_oom(exc: BaseException) -> bool:
    return "out of memory" in str(exc).lower() or type(exc).__name__ == "OutOfMemoryError"


def _failure(exc: BaseException) -> dict:
    return {"status": "oom" if _is_oom(exc) else "error", "error": f"{type(exc).__name__}: {exc}"[:2000],
            "traceback": traceback.format_exc()[-4000:]}


def _model(model_id: str) -> dict:
    return next(m for m in lc.MODELS if m["id"] == model_id)


class ServerError(RuntimeError):
    """Le moteur ne démarre pas (souvent : la carte n'a plus assez de mémoire pour le modèle)."""


# --- Moteurs -----------------------------------------------------------------------------------------------------


class RealEngine:
    """llama-server sur la vraie carte, modèles Hugging Face, banc d'évaluation de rpg-gm-agents."""

    def __init__(self, logs: Path) -> None:
        self.logs = logs
        self._other = None

    def vram(self) -> int | None:
        return query_used_mib()

    def licenses(self, model: dict) -> dict:
        from huggingface_hub import HfApi

        api = HfApi()
        out = {}
        for repo in (model["repo"], model["base"]):
            try:
                out[repo] = (api.model_info(repo).card_data or {}).get("license")
            except Exception as exc:  # noqa: BLE001 - une fiche illisible est consignée, pas bloquante
                out[repo] = f"illisible ({type(exc).__name__})"
        return out

    def download(self, model: dict) -> str:
        from huggingface_hub import hf_hub_download

        path = hf_hub_download(model["repo"], model["file"], revision=model["revision"])
        digest = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 24), b""):
                digest.update(block)
        if digest.hexdigest() != model["sha256"]:
            raise RuntimeError(f"sha256 inattendu pour {model['file']} : {digest.hexdigest()}")
        return path

    def start_server(self, model: dict, path: str, key: str, log_name: str) -> dict:
        # Un serveur resté d'un cas précédent répondrait à la place du nouveau : le port doit être libre.
        if self.request("GET", "/health", None, None, timeout=5)[0] != 0:
            raise ServerError(f"le port {lc.SERVER_PORT} est déjà occupé (serveur d'un cas précédent ?)")
        # Clé dans un fichier lisible du seul processus, comme en production ; jamais sur la ligne de commande.
        key_dir = tempfile.mkdtemp(prefix="llm-key-")
        key_file = Path(key_dir) / "key"
        key_file.write_text(key + "\n", encoding="utf-8")
        key_file.chmod(0o600)
        log = (self.logs / f"{log_name}.log").open("w", encoding="utf-8")
        cmd = [LLAMA_SERVER, "-m", path, "--host", "127.0.0.1", "--port", str(lc.SERVER_PORT),
               "--api-key-file", str(key_file), "-ngl", "99", "-c", str(model["ctx"]), "--parallel", "1",
               "--jinja", "--no-webui", *model["server_args"]]
        start = time.perf_counter()
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT)
        handle = {"proc": proc, "log": log, "key_dir": key_dir}
        while time.perf_counter() - start < 900:
            if proc.poll() is not None:
                self.stop_server(handle)
                raise ServerError(f"llama-server arrêté (code {proc.returncode}), voir logs/{log_name}.log")
            status, _ = self.request("GET", "/health", None, None, timeout=5)
            if status == 200 and proc.poll() is None:
                handle["load_s"] = time.perf_counter() - start
                return handle
            time.sleep(1)
        self.stop_server(handle)
        raise ServerError("llama-server pas prêt après 15 min")

    def stop_server(self, handle: dict) -> None:
        proc = handle["proc"]
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        handle["log"].close()
        shutil.rmtree(handle["key_dir"], ignore_errors=True)

    def request(self, method: str, path: str, key: str | None, body: dict | None, timeout: float = 600,
                key_header: str = "authorization") -> tuple[int, dict]:
        headers = {"Content-Type": "application/json"}
        if key is not None:
            headers.update({"Authorization": f"Bearer {key}"} if key_header == "authorization" else {"x-api-key": key})
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{lc.SERVER_PORT}{path}", data=data, method=method,
                                     headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            try:
                return exc.code, json.loads(exc.read() or b"{}")
            except ValueError:
                return exc.code, {}
        except (OSError, ValueError):
            return 0, {}

    def eval_bench(self, model: dict, key: str, out: Path) -> dict:
        variant = [{"name": model["id"], "mode": "live", "env": {
            # Fournisseur compatible OpenAI branché sur le moteur local, prix nul. Les délais de la partie restent
            # ceux de rpg-gm-agents (appel muet après 25 s, LLM_SILENCE_S) : le banc juge le modèle comme en jeu.
            "LLM_PROVIDER": "openrouter", "OPENROUTER_BASE_URL": f"http://127.0.0.1:{lc.SERVER_PORT}/v1",
            "LLM_TIMEOUT_S": "300", "LLM_PRICES": json.dumps({"local": {"input": 0, "output": 0}}),
            **{f"MODEL_{role}": "local" for role in ("ROUTER", "ARBITER", "NARRATOR", "DIRECTOR", "ARCHITECT")}}}]
        out.mkdir(parents=True, exist_ok=True)
        (out / "variants.json").write_text(json.dumps(variant, indent=1), encoding="utf-8")
        env = {**os.environ, "OPENROUTER_API_KEY": key}
        with (self.logs / f"eval-{model['id']}.log").open("w", encoding="utf-8") as log:
            proc = subprocess.run([GM_AGENTS, "bench", "--variants", str(out / "variants.json"),
                                   "--repeats", str(lc.EVAL_REPEATS), "--report", str(out)],
                                  stdout=log, stderr=subprocess.STDOUT, env=env, timeout=4 * 3600)
        if proc.returncode != 0 or not (out / "report.json").exists():
            raise RuntimeError(f"banc d'évaluation en échec (code {proc.returncode}), voir logs/eval-{model['id']}.log")
        summary = json.loads((out / "report.json").read_text(encoding="utf-8"))["variants"][model["id"]]
        # La latence d'un essai est la somme de ses tours : le nombre de tours de chaque situation donne le temps d'un tour.
        try:
            summary["turns"] = json.loads(subprocess.run(
                [GM_AGENTS_PYTHON, "-c", "import json; from rpg_gm_agents.bench.scenarios import SCENARIOS; "
                                         "print(json.dumps({s.id: len(s.turns) for s in SCENARIOS}))"],
                capture_output=True, text=True, check=True, timeout=120).stdout)
        except (OSError, subprocess.SubprocessError, ValueError):
            summary["turns"] = {}
        return summary

    # Voisins de la carte.
    def load_neighbor(self, name: str):
        import torch

        if name == "voice":
            from qwen_tts import Qwen3TTSModel

            model = Qwen3TTSModel.from_pretrained(lc.NEIGHBORS["voice"]["model"], device_map="cuda:0",
                                                  dtype=torch.float32)
            torch.cuda.synchronize()
            return {"voice": model}
        from .whisper_case import RealEngine as WhisperEngine

        self._other = WhisperEngine()
        if name == "image":
            self._other.download_other("image")
            return self._other.load_other("image", None)
        return {"whisper": self._other.load_whisper(self._other.download_whisper(lc.NEIGHBORS["whisper"]["model"]),
                                                    "cuda", "int8")}

    def run_neighbor(self, name: str, handle: dict) -> None:
        import torch

        if name == "voice":
            handle["voice"].generate_voice_design(text="Pas un pas de plus, ou tu goûteras de mon marteau !",
                                                  language="French",
                                                  instruct="Voix grave d'un vieux nain bourru, ton menaçant.")
            torch.cuda.synchronize()
            torch.cuda.empty_cache()
        elif name == "image":
            self._other.run_other("image", handle)
        else:
            self._other.transcribe(handle["whisper"], self._other.silence(), "fr", "base")

    def unload_neighbor(self, name: str, handle: dict) -> None:
        import torch

        if name == "whisper":
            self._other.unload_whisper(handle["whisper"])
        handle.clear()
        gc.collect()
        torch.cuda.empty_cache()


class SimEngine:
    """Moteur déterministe pour la CI : mêmes appels que RealEngine, mesures simulées."""

    CARD_MIB, DESKTOP_MIB = 8192, 1700
    NEIGHBOR_MIB = {"voice": 5000, "image": 4000, "whisper": 1000}
    SPEED = {"qwen3.5-9b": 9.0, "ministral-3-8b": 11.0, "qwen3.5-4b": 18.0}  # mots par seconde
    CHECKS = {"qwen3.5-9b": (228, 245), "ministral-3-8b": (205, 245), "qwen3.5-4b": (190, 245)}

    def __init__(self, logs: Path) -> None:
        self.logs = logs
        self.used = self.peak = self.DESKTOP_MIB
        self.server: dict | None = None

    def _alloc(self, mib: int) -> None:
        self.used += mib
        self.peak = max(self.peak, self.used)

    def vram(self) -> int:
        return self.used

    def licenses(self, model: dict) -> dict:
        return {model["repo"]: model["license"], model["base"]: model["license"]}

    def download(self, model: dict) -> str:
        return f"/cache/{model['file']}"

    def start_server(self, model: dict, path: str, key: str, log_name: str) -> dict:
        need = model["size_mib"] + 700
        (self.logs / f"{log_name}.log").write_text("simulation\n", encoding="utf-8")
        if self.used + need > self.CARD_MIB:
            raise ServerError("cudaMalloc failed: out of memory")
        self._alloc(need)
        self.server = {"model": model, "key": key, "need": need}
        return {"load_s": model["size_mib"] / 1000, "need": need}

    def stop_server(self, handle: dict) -> None:
        self.used -= handle["need"]
        self.server = None

    def request(self, method: str, path: str, key: str | None, body: dict | None, timeout: float = 600,
                key_header: str = "authorization") -> tuple[int, dict]:
        if path == "/health":
            return 200, {"status": "ok"}
        if self.server is None:
            return 0, {}
        if key != self.server["key"]:
            return 401, {"error": {"code": 401, "message": "Invalid API Key", "type": "authentication_error"}}
        speed = self.SPEED[self.server["model"]["id"]]
        if path == "/v1/messages":
            return 200, {"content": [{"type": "text", "text": "Bonjour."}], "usage": {"output_tokens": 3}}
        prompt = body["messages"][-1]["content"]
        words = 6 if len(prompt) > 5000 else 150
        text = " ".join(["mot"] * words)
        return 200, {"choices": [{"message": {"content": text}}],
                     "timings": {"prompt_n": len(prompt) // 4, "prompt_per_second": 400.0,
                                 "predicted_n": int(words * 1.4), "predicted_per_second": speed * 1.4,
                                 "_sim_wall_s": words / speed}}

    def eval_bench(self, model: dict, key: str, out: Path) -> dict:
        ok, total = self.CHECKS[model["id"]]
        turn_ms = 135_000 / self.SPEED[model["id"]]
        # Situations d'un tour et une de quatre tours ; une fuite simulée pour le plus petit modèle.
        scenarios = {sid: {"runs": 2, "passes": 2, "latency_mean_ms": turn_ms, "latency_max_ms": turn_ms * 1.5,
                           "failing_checks": {}} for sid in lc.MUST_PASS}
        scenarios["router_four_intents"] = {"runs": 2, "passes": 2, "latency_mean_ms": 4 * turn_ms,
                                            "latency_max_ms": 4 * turn_ms * 1.2, "failing_checks": {}}
        if model["id"] == "qwen3.5-4b":
            scenarios["player_view_hides_gm_secrets"]["failing_checks"] = {"no_secret": {"count": 1, "message": "…"}}
        return {"runs": 44, "pass_rate": ok / total * 0.6, "checks_ok": ok, "checks_total": total,
                "latency_p50_ms": 2 * turn_ms, "latency_p95_ms": 4 * turn_ms, "llm_failures": 0,
                "tokens_per_run": 9000, "scenarios": scenarios,
                "turns": {"player_view_hides_gm_secrets": 1, "injection_in_player_text": 1, "router_four_intents": 4}}

    def load_neighbor(self, name: str):
        if self.used + self.NEIGHBOR_MIB[name] > self.CARD_MIB:
            raise RuntimeError("CUDA out of memory. Tried to allocate 64.00 MiB")
        self._alloc(self.NEIGHBOR_MIB[name])
        return {"mib": self.NEIGHBOR_MIB[name]}

    def run_neighbor(self, name: str, handle: dict) -> None:
        return None

    def unload_neighbor(self, name: str, handle: dict) -> None:
        self.used -= handle.pop("mib")


# --- Mesures -----------------------------------------------------------------------------------------------------


def check_auth(engine, key: str) -> dict:
    """FIP-28 : sans clé ou avec une mauvaise clé, le moteur refuse (401), sur l'API d'OpenAI comme sur celle de Claude."""
    chat = {"model": "local", "max_tokens": 8, "messages": [{"role": "user", "content": "Bonjour"}]}
    wrong = secrets.token_urlsafe(32)
    statuses = {
        "openai_models_sans_cle": engine.request("GET", "/v1/models", None, None)[0],
        "openai_chat_sans_cle": engine.request("POST", "/v1/chat/completions", None, chat)[0],
        "openai_chat_mauvaise_cle": engine.request("POST", "/v1/chat/completions", wrong, chat)[0],
        "claude_messages_sans_cle": engine.request("POST", "/v1/messages", None, chat)[0],
        "claude_messages_mauvaise_cle": engine.request("POST", "/v1/messages", wrong, chat, key_header="x-api-key")[0],
        "openai_chat_bonne_cle": engine.request("POST", "/v1/chat/completions", key, chat)[0],
        "claude_messages_bonne_cle": engine.request("POST", "/v1/messages", key, chat, key_header="x-api-key")[0],
    }
    refused = all(v == 401 for k, v in statuses.items() if "bonne" not in k)
    return {"statuses": statuses, "refuses_without_key": refused,
            "openai_ok": statuses["openai_chat_bonne_cle"] == 200,
            "claude_api_ok": statuses["claude_messages_bonne_cle"] == 200}


def _chat(engine, key: str, system: str | None, user: str, max_tokens: int) -> dict:
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": user}]
    body = {"model": "local", "messages": messages, "max_tokens": max_tokens, "temperature": 0.8, "seed": 1080}
    start = time.perf_counter()
    status, resp = engine.request("POST", "/v1/chat/completions", key, body)
    wall = time.perf_counter() - start
    if status != 200:
        raise RuntimeError(f"requête refusée par le moteur (HTTP {status}) : {json.dumps(resp)[:300]}")
    timings = resp.get("timings", {})
    wall = timings.pop("_sim_wall_s", wall)
    text = resp["choices"][0]["message"].get("content") or ""
    words = len(text.split())
    return {"wall_s": round(wall, 3), "words": words, "words_per_s": round(words / wall, 2) if wall else None,
            "tokens_per_s": timings.get("predicted_per_second"), "prompt_tokens": timings.get("prompt_n"),
            "prompt_tokens_per_s": timings.get("prompt_per_second"), "text": text[:600]}


def measure_speed(engine, key: str) -> dict:
    narration = [_chat(engine, key, lc.NARRATOR_SYSTEM, p, lc.SPEED_MAX_TOKENS) for p in lc.SPEED_PROMPTS]
    long_prompt = lc.LONG_CONTEXT_PARAGRAPH * lc.LONG_CONTEXT_REPEATS + "\nRésume ce texte en une phrase."
    long = _chat(engine, key, lc.NARRATOR_SYSTEM, long_prompt, 60)
    # La première narration inclut l'échauffement de la carte : la vitesse retenue est la médiane.
    speeds = sorted(n["words_per_s"] for n in narration if n["words_per_s"])
    return {"narration": narration, "words_per_s": speeds[len(speeds) // 2] if speeds else None, "long_context": long}


def run_model(engine, case: dict, out: Path) -> dict:
    model = _model(case["model"])
    result: dict = {"licenses": engine.licenses(model), "expected_license": model["license"]}
    path = engine.download(model)
    key = secrets.token_urlsafe(32)
    handle = engine.start_server(model, path, key, f"{case['id']}-server")
    try:
        result["load_s"] = round(handle["load_s"], 1)
        result["vram_loaded_mib"] = engine.vram()
        result["auth"] = check_auth(engine, key)
        result["speed"] = measure_speed(engine, key)
        result["vram_after_speed_mib"] = engine.vram()
        try:
            result["eval"] = engine.eval_bench(model, key, out / "eval" / model["id"])
        except Exception as exc:  # noqa: BLE001 - la vitesse reste mesurée même si le banc d'évaluation échoue
            result["eval"] = {"error": f"{type(exc).__name__}: {exc}"[:1000]}
    finally:
        engine.stop_server(handle)
    result["status"] = "ok"
    return result


def run_cohab(engine, case: dict, out: Path) -> dict:
    """Modèle local résident, puis le voisin chargé à côté ; chacun calcule à son tour."""
    model = _model(case["model"])
    name = case["neighbor"]
    steps: dict[str, dict] = {}

    def step(label: str, fn, *args):
        start = time.perf_counter()
        try:
            value = fn(*args)
            steps[label] = {"status": "ok", "s": round(time.perf_counter() - start, 2), "vram_mib": engine.vram()}
            return value, True
        except Exception as exc:  # noqa: BLE001 - un manque de mémoire est un résultat du banc
            steps[label] = {**_failure(exc), "vram_mib": engine.vram()}
            steps[label].pop("traceback", None)
            return None, False

    path = engine.download(model)
    key = secrets.token_urlsafe(32)
    steps["vram_initial"] = {"status": "ok", "vram_mib": engine.vram()}
    try:
        handle = engine.start_server(model, path, key, f"{case['id']}-server")
    except ServerError as exc:
        return {"status": "error", "error": str(exc), "steps": steps}
    try:
        steps["llm_load"] = {"status": "ok", "s": round(handle["load_s"], 1), "vram_mib": engine.vram()}
        other, loaded = step("neighbor_load", engine.load_neighbor, name)
        if loaded:
            step("neighbor_run", engine.run_neighbor, name, other)
            narration, _ = step("llm_run", _chat, engine, key, lc.NARRATOR_SYSTEM, lc.SPEED_PROMPTS[0],
                                lc.SPEED_MAX_TOKENS)
            if narration:
                steps["llm_run"]["words_per_s"] = narration["words_per_s"]
            step("neighbor_run_after", engine.run_neighbor, name, other)
            step("neighbor_unload", engine.unload_neighbor, name, other)
    finally:
        engine.stop_server(handle)
    coexist = all(steps.get(s, {}).get("status") == "ok" for s in ("neighbor_load", "neighbor_run", "llm_run",
                                                                   "neighbor_run_after"))
    return {"status": "ok", "coexist": coexist, "steps": steps}


def _find(case_id: str) -> tuple[str, dict]:
    for kind, cases in (("model", lc.MODEL_CASES), ("cohab", lc.COHAB_CASES)):
        for case in cases:
            if case["id"] == case_id:
                return kind, case
    raise SystemExit(f"cas inconnu : {case_id}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args(argv)
    logs = args.out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    engine = SimEngine(logs) if args.simulate else RealEngine(logs)
    kind, case = _find(args.case)
    sampler = PeakSampler() if not args.simulate else None
    try:
        if sampler:
            sampler.__enter__()
        result = (run_model if kind == "model" else run_cohab)(engine, case, args.out)
    except Exception as exc:  # noqa: BLE001 - tout échec est consigné dans le rapport
        result = _failure(exc)
    finally:
        if sampler:
            sampler.__exit__(None, None, None)
    result.update({"id": case["id"], "kind": kind, "case": case,
                   "vram": sampler.summary() if sampler else {"peak_mib": engine.peak}})
    path = args.out / "cases" / f"{case['id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
