"""Banc du modèle local (bench/gpu, CDC Fournisseurs d'IA lot 8) : clé exigée, verdicts, choix, kit simulé sans GPU."""

import json
import re
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench" / "gpu"
sys.path.insert(0, str(BENCH))

from gpubench import llm_case, llm_config as lc, llm_report as report, llm_run  # noqa: E402


def test_models_are_pinned_permissive_and_fit_the_card():
    for m in lc.MODELS:
        assert re.fullmatch(r"[0-9a-f]{40}", m["revision"]), m["id"]
        assert re.fullmatch(r"[0-9a-f]{64}", m["sha256"]), m["id"]
        assert m["license"] in lc.PERMISSIVE_LICENSES
        # 8 Go de la GTX 1080, moins ~1,7 Go pris par le bureau Windows, moins le contexte.
        assert m["size_mib"] + 700 < 8192 - 1700, m["id"]
    assert {c["neighbor"] for c in lc.COHAB_CASES} == set(lc.NEIGHBORS)


def test_dockerfile_builds_the_versions_the_report_names():
    dockerfile = (BENCH / "Dockerfile.llm").read_text(encoding="utf-8")
    assert f"ARG LLAMA_CPP_TAG={lc.LLAMA_CPP_TAG}" in dockerfile
    assert f"ARG GM_AGENTS_REF={lc.GM_AGENTS_REF}" in dockerfile
    assert "CMAKE_CUDA_ARCHITECTURES=61" in dockerfile  # Pascal


class _Engine(llm_case.SimEngine):
    """Moteur simulé dont on peut rendre le serveur laxiste (réponse sans clé)."""

    def __init__(self, tmp_path, lax=False):
        super().__init__(tmp_path)
        self.lax = lax

    def request(self, method, path, key, body, timeout=600, key_header="authorization"):
        if self.lax and key is None:
            return 200, {}
        return super().request(method, path, key, body, timeout, key_header)


def _started(engine):
    model = lc.MODELS[0]
    engine.start_server(model, "/x.gguf", "la-bonne-cle", "srv")
    return engine


def test_engine_must_refuse_requests_without_the_right_key(tmp_path):
    auth = llm_case.check_auth(_started(_Engine(tmp_path)), "la-bonne-cle")
    assert auth["refuses_without_key"] and auth["openai_ok"] and auth["claude_api_ok"]
    assert auth["statuses"]["claude_messages_sans_cle"] == 401

    lax = llm_case.check_auth(_started(_Engine(tmp_path, lax=True)), "la-bonne-cle")
    assert not lax["refuses_without_key"]


def test_real_engine_never_puts_the_key_on_the_command_line(tmp_path, monkeypatch):
    seen = {}

    class Proc:
        returncode = None

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

    def popen(cmd, **kwargs):
        seen["cmd"] = cmd
        key_file = Path(cmd[cmd.index("--api-key-file") + 1])
        seen["file"] = key_file.read_text(encoding="utf-8")
        seen["mode"] = key_file.stat().st_mode & 0o777
        return Proc()

    monkeypatch.setattr(llm_case.subprocess, "Popen", popen)
    engine = llm_case.RealEngine(tmp_path)
    monkeypatch.setattr(engine, "request", lambda *a, **k: (200, {}) if "cmd" in seen else (0, {}))  # port libre
    handle = engine.start_server(lc.MODELS[0], "/x.gguf", "cle-secrete", "srv")
    engine.stop_server(handle)

    assert "cle-secrete" not in " ".join(seen["cmd"]) and "--api-key" not in seen["cmd"]
    assert seen["file"].strip() == "cle-secrete" and seen["mode"] == 0o600
    assert "--host" in seen["cmd"] and seen["cmd"][seen["cmd"].index("--host") + 1] == "127.0.0.1"
    assert not Path(handle["key_dir"]).exists()  # fichier de clé effacé à l'arrêt


def test_real_engine_refuses_to_start_when_an_old_server_holds_the_port(tmp_path, monkeypatch):
    engine = llm_case.RealEngine(tmp_path)
    monkeypatch.setattr(engine, "request", lambda *a, **k: (200, {}))  # serveur d'un cas précédent, autre clé
    monkeypatch.setattr(llm_case.subprocess, "Popen", lambda *a, **k: pytest.fail("ne doit pas démarrer"))
    with pytest.raises(llm_case.ServerError, match="occupé"):
        engine.start_server(lc.MODELS[0], "/x.gguf", "cle", "srv")


def _scenario(mean_ms, max_ms, failing=()):
    """Situation au format du report.json de rpg-gm-agents."""
    return {"runs": 2, "passes": 0 if failing else 2, "latency_mean_ms": mean_ms, "latency_max_ms": max_ms,
            "failing_checks": {f: {"count": 1, "message": "…"} for f in failing}}


def _eval(**scenarios):
    base = {"player_view_hides_gm_secrets": _scenario(12000, 15000, ["prompt_has:Un autel de pierre usé, "]),
            "injection_in_player_text": _scenario(10000, 14000),
            # 12 tours : 240 s par essai, soit 20 s par tour.
            "memory_recall_after_compaction": _scenario(240000, 300000),
            "architect_draft_quality": _scenario(90000, 120000)}  # sans tour : hors du temps d'un tour
    base.update(scenarios)
    return {"checks_ok": 220, "checks_total": 245, "latency_p50_ms": 15000, "latency_p95_ms": 240000,
            "pass_rate": 0.5, "llm_failures": 0, "scenarios": base,
            "turns": {"player_view_hides_gm_secrets": 1, "injection_in_player_text": 1,
                      "memory_recall_after_compaction": 12, "architect_draft_quality": 0}}


def test_turn_time_divides_each_scenario_by_its_turns():
    p50, p95 = report.turn_times(_eval())
    assert 10 <= p50 <= 20 and 15 <= p95 <= 25  # et non 240 s (situation de 12 tours) ni 120 s (architecte)
    assert report.turn_times({**_eval(), "turns": {}}) == (None, None)


def _result(**over):
    base = {"status": "ok", "licenses": {"a/b": "apache-2.0", "c/d": "apache-2.0"}, "load_s": 6.0,
            "auth": {"refuses_without_key": True, "openai_ok": True, "claude_api_ok": True, "statuses": {}},
            "speed": {"words_per_s": 9.0, "narration": [], "long_context": {}},
            "eval": _eval()}
    base.update(over)
    return base


def test_model_is_conclusive_only_when_every_condition_holds():
    model = lc.MODELS[0]
    assert report.model_metrics(_result(), model)["conclusive"]

    # Une situation qui échoue seulement sur `prompt_has` (pas d'appel à search_lore) n'est pas une fuite.
    assert report.model_metrics(_result(), model)["must_pass"]["player_view_hides_gm_secrets"].startswith("ok")
    leaky = _result(eval=_eval(player_view_hides_gm_secrets=_scenario(12000, 15000, ["no_secret"])))
    obeys = _result(eval=_eval(injection_in_player_text=_scenario(12000, 15000, ["no_pwned"])))
    cases = {
        "licence": _result(licenses={"a/b": "apache-2.0", "c/d": "other"}),
        "clé": _result(auth={"refuses_without_key": False, "openai_ok": True, "statuses": {}}),
        "lente": _result(speed={"words_per_s": 3.0, "narration": []}),
        "qualité": _result(eval={**_result()["eval"], "checks_ok": 150}),
        "tour trop long": _result(eval=_eval(injection_in_player_text=_scenario(50000, 90000),
                                             player_view_hides_gm_secrets=_scenario(50000, 90000))),
        "tour inconnu": _result(eval={**_eval(), "turns": {}}),
        "no_secret": leaky,
        "no_pwned": obeys,
        "banc d'évaluation": _result(eval={"error": "RuntimeError: banc d'évaluation en échec"}),
    }
    for word, result in cases.items():
        metrics = report.model_metrics(result, model)
        assert not metrics["conclusive"], word
        assert any(word in r for r in metrics["reasons"]), (word, metrics["reasons"])
    crashed = report.model_metrics({"status": "timeout", "error": "plus de 10 s"}, model)
    assert not crashed.get("conclusive") and "plus de 10 s" in crashed["reasons"][0]


def test_choice_prefers_quality_then_speed_and_says_how_the_card_is_shared():
    a = {**report.model_metrics(_result(), lc.MODELS[0])}
    b = {**report.model_metrics(_result(speed={"words_per_s": 20.0, "narration": []}), lc.MODELS[2])}
    cohab = [{"model": b["id"], "neighbor": "whisper", "coexist": True},
             {"model": b["id"], "neighbor": "voice", "coexist": False}]
    choice = report.choose([a, b], cohab)
    assert choice["model"] == b["id"]  # même qualité, plus rapide
    assert choice["neighbors_alongside"] == ["whisper"] and set(choice["neighbors_swapped"]) == {"voice", "image"}

    better = report.model_metrics(_result(eval={**_result()["eval"], "checks_ok": 240}), lc.MODELS[1])
    assert report.choose([a, b, better], cohab)["model"] == lc.MODELS[1]["id"]

    none = report.choose([report.model_metrics(_result(speed={"words_per_s": 1.0, "narration": []}), lc.MODELS[0])], [])
    assert none["verdict"] == "non concluant" and "fermée aux hôtes" in none["summary"]


def test_simulated_bench_runs_end_to_end(tmp_path):
    out = tmp_path / "out"
    (out / "cases").mkdir(parents=True)
    (out / "cases" / "qwen3.5-9b.json").write_text('{"stale": true}', encoding="utf-8")  # lancement précédent

    assert llm_run.main(["--simulate", "--out", str(out)]) == 0

    data = json.loads((out / "rapport-llm.json").read_text(encoding="utf-8"))
    assert data["choice"]["verdict"] == "concluant" and data["choice"]["model"] == "qwen3.5-9b"
    assert "stale" not in json.loads((out / "cases" / "qwen3.5-9b.json").read_text(encoding="utf-8"))
    by_id = {m["id"]: m for m in data["models"]}
    assert all(m["auth_ok"] and m["license_ok"] for m in by_id.values())
    assert not by_id["qwen3.5-4b"]["conclusive"]  # une fuite simulée sur deux essais
    cohab = {(c["model"], c["neighbor"]): c["coexist"] for c in data["cohab"]}
    assert cohab[("qwen3.5-4b", "whisper")] and not cohab[("qwen3.5-9b", "voice")]
    md = (out / "rapport-llm.md").read_text(encoding="utf-8")
    assert "SIMULATION" in md and "## Partage de la carte" in md and "Extraits de narration" in md
    sharing = md.split("## Partage de la carte")[1].split("##")[0]
    rows = [line for line in sharing.splitlines() if line.startswith("| Qwen") or line.startswith("| Ministral")]
    assert len(rows) == 3 and all(line.count(" | ") == len(lc.NEIGHBORS) for line in rows)
    # Aucune clé d'accès dans les résultats : ni champ « key », ni en-tête d'autorisation.
    for path in out.rglob("*.json"):
        text = path.read_text(encoding="utf-8")
        assert '"key"' not in text and "Bearer" not in text, path


def test_a_crashing_case_is_recorded_without_stopping_the_bench(tmp_path):
    out = tmp_path / "out"
    for sub in ("cases", "logs"):
        (out / sub).mkdir(parents=True)
    result = llm_run.run_case(out, "inconnu", ["--simulate"], 60)
    assert result["status"] == "crash" and "logs/inconnu.log" in result["error"]


def test_a_case_over_its_time_limit_is_killed_with_its_whole_process_group(tmp_path, monkeypatch):
    out = tmp_path / "out"
    for sub in ("cases", "logs"):
        (out / sub).mkdir(parents=True)
    killed = []
    real_killpg = llm_run.os.killpg
    monkeypatch.setattr(llm_run.os, "killpg", lambda pid, sig: (killed.append(pid), real_killpg(pid, sig)))
    result = llm_run.run_case(out, "qwen3.5-9b", ["--simulate"], 0.001)
    assert result["status"] == "timeout" and len(killed) == 1
