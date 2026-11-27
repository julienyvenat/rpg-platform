"""Banc GTX 1080 (bench/gpu) : agrégation, choix des modèles et rapports, sans GPU."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench" / "gpu"))

from gpubench import config, report  # noqa: E402

CASES = {c["id"]: c for c in config.TTS_CASES + config.IMAGE_CASES}


def tts(case_id, status="ok", gen=(6.0, 6.0), audio=(4.0, 4.0)):
    samples = [{"file": f"audio/{case_id}/s{i}.wav", "gen_s": g, "audio_s": a} for i, (g, a) in enumerate(zip(gen, audio))]
    return {"id": case_id, "kind": "tts", "case": CASES[case_id], "status": status, "load_s": 12.0,
            "vram": {"baseline_mib": 2000, "peak_mib": 6000, "delta_mib": 4000},
            "samples": samples if status == "ok" else []}


def image(case_id, status="ok", seconds=(20.0, 22.0), black=False):
    samples = [{"file": f"images/{case_id}/p{i}.png", "gen_s": s, "black": black} for i, s in enumerate(seconds)]
    return {"id": case_id, "kind": "image", "case": CASES[case_id], "status": status, "load_s": 30.0,
            "vram": {"baseline_mib": 2000, "peak_mib": 7000, "delta_mib": 5000},
            "samples": samples if status == "ok" else []}


def test_case_metrics_computes_rtf_and_seconds_per_image():
    m = report.case_metrics(tts("base-0.6b-fp32", gen=(3.0, 5.0), audio=(4.0, 4.0)))
    assert m["rtf"] == 1.0 and m["samples"] == 2 and m["vram_delta_mib"] == 4000
    m = report.case_metrics(image("sd15-fp32", seconds=(10.0, 20.0)))
    assert m["s_per_image"] == 15.0 and m["black_images"] == 0


def test_all_black_images_are_not_usable():
    m = report.case_metrics(image("sd15-fp16", black=True))
    assert m["status"] == "black"


def test_choose_prefers_fastest_working_precision_and_1_7b_for_batch():
    metrics = [report.case_metrics(r) for r in [
        tts("voicedesign-1.7b-fp32", status="oom"),
        tts("voicedesign-1.7b-fp16", gen=(8.0, 8.0)),
        tts("base-0.6b-fp32", gen=(2.0, 2.0)),
        tts("base-0.6b-fp16", gen=(5.0, 5.0)),
        tts("base-1.7b-fp32", status="oom"),
        tts("base-1.7b-fp16", gen=(7.0, 7.0)),
        image("sd15-fp32", seconds=(15.0, 15.0)),
        image("sd15-fp16", black=True),
        image("sdxl-fp16-offload", seconds=(60.0, 70.0)),
        image("sdxl-fp32-offload", status="timeout"),
    ]]
    assert report.choose(metrics) == {
        "voice_design": "voicedesign-1.7b-fp16",
        "clone_batch": "base-1.7b-fp16",
        "clone_live": "base-0.6b-fp32",
        "image": "sdxl-fp16-offload",
    }


def test_choose_falls_back_to_sd15_when_sdxl_too_slow_and_to_0_6b_when_1_7b_fails():
    metrics = [report.case_metrics(r) for r in [
        tts("base-0.6b-fp32"),
        tts("base-1.7b-fp32", status="oom"),
        tts("base-1.7b-fp16", status="oom"),
        image("sd15-fp32"),
        image("sdxl-fp16-offload", seconds=(200.0, 200.0)),
    ]]
    choices = report.choose(metrics)
    assert choices["clone_batch"] == "base-0.6b-fp32"
    assert choices["image"] == "sd15-fp32"
    assert choices["voice_design"] is None


def test_estimate_universe_uses_chosen_cases():
    metrics = [report.case_metrics(r) for r in [
        tts("voicedesign-1.7b-fp32", gen=(8.0,), audio=(4.0,)),  # RTF 2
        tts("base-1.7b-fp32", gen=(4.0,), audio=(4.0,)),  # RTF 1
        image("sd15-fp32", seconds=(10.0,)),
    ]]
    universe = {"npcs": 2, "speaking_monster_types": 1, "voice_candidates": 2, "ref_seconds": 10.0,
                "portrait_candidates": 3, "signature_lines": 4, "scenario_lines": 5, "line_seconds": 5.0}
    est = report.estimate_universe(metrics, report.choose(metrics), universe)
    assert est["voices"] == 3
    assert est["voice_design_s"] == 3 * 2 * 10.0 * 2  # 120 s
    assert est["lines"] == 3 * 4 + 2 * 5
    assert est["clone_lines_s"] == (3 * 4 + 2 * 5) * 5.0 * 1
    assert est["portraits_s"] == 3 * 3 * 10.0
    assert est["complete"] and est["total_s"] == 120 + 110 + 90


def test_estimate_is_incomplete_when_a_step_has_no_working_model():
    metrics = [report.case_metrics(tts("base-0.6b-fp32"))]
    est = report.estimate_universe(metrics, report.choose(metrics))
    assert est["complete"] is False and est["total_s"] is None


def test_build_writes_reports_from_case_files(tmp_path):
    (tmp_path / "cases").mkdir()
    for result in [tts("voicedesign-1.7b-fp32"), tts("base-0.6b-fp32"), image("sd15-fp32"),
                   image("sdxl-fp32-offload", status="crash")]:
        (tmp_path / "cases" / f"{result['id']}.json").write_text(json.dumps(result), encoding="utf-8")
    meta = {"date": "2026-11-27T18:00:00+01:00", "gpu": {"name": "NVIDIA GeForce GTX 1080", "memory_total_mib": 8192,
                                                         "driver": "582.78"}, "elapsed_s": 3725.0}
    built = report.build(tmp_path, meta)

    assert [m["id"] for m in built["metrics"]] == ["voicedesign-1.7b-fp32", "base-0.6b-fp32", "sd15-fp32",
                                                   "sdxl-fp32-offload"]
    md = (tmp_path / "rapport.md").read_text(encoding="utf-8")
    assert "GTX 1080" in md and "1 h 02 min" in md and "**sdxl-fp32-offload** (crash)" in md
    assert json.loads((tmp_path / "rapport.json").read_text(encoding="utf-8"))["choices"]["image"] == "sd15-fp32"
    sheet = (tmp_path / "ecoute.md").read_text(encoding="utf-8")
    assert "audio/base-0.6b-fp32/s0.wav" in sheet and "sdxl-fp32-offload" not in sheet


def test_config_cases_are_consistent():
    ids = [c["id"] for c in config.TTS_CASES + config.IMAGE_CASES]
    assert len(ids) == len(set(ids))
    # VoiceDesign doit passer avant le clonage, qui réutilise ses voix de référence.
    modes = [c["mode"] for c in config.TTS_CASES]
    assert modes.index("clone") > max(i for i, m in enumerate(modes) if m == "design")
    assert {c["dtype"] for c in config.TTS_CASES + config.IMAGE_CASES} <= {"float32", "float16"}
