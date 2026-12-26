"""Banc d'identité v1.2 (bench/gpu, CDC Identité des PNJ lot 0, ID-13) : verdicts, recettes ComfyUI, kit simulé."""

import json
import re
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench" / "gpu"
sys.path.insert(0, str(BENCH))

from gpubench import ident_case, ident_config as ic, ident_report as report, ident_run  # noqa: E402

MEDIA_SUFFIXES = {".wav", ".ogg", ".png", ".mp4"}


def test_candidates_are_pinned_and_licences_noted():
    for name, model in ic.MODELS.items():
        assert model["license_url"].startswith("https://") and model["license_note"], name
        for key in ("code_commit", "revision", "design_revision"):
            if model.get(key):
                assert re.fullmatch(r"[0-9a-f]{40}", model[key]), (name, key)
    # ID-13 : la licence non commerciale de Fish Speech est vérifiée et notée, acceptable pour l'usage privé.
    assert ic.FISH["license"] == "cc-by-nc-sa-4.0" and ic.FISH["license_ok"]
    assert "non commercial" in ic.FISH["license_note"] and "privé" in ic.FISH["license_note"]


def test_voice_lines_cover_the_cdc_emotions():
    assert {line["emotion"] for line in ic.LINES} >= {"peur", "colère", "menace"}
    assert all(line["marker"] for line in ic.LINES if line["emotion"] != "neutre")
    assert ic.fish_text(ic.LINES[1], True).startswith("(scared) ") and ic.fish_text(ic.LINES[1], False) == ic.LINES[1]["text"]


def test_workflow_keeps_the_seed_and_the_settings_of_the_gpu_server():
    recipe = ic.workflow("old dwarf", 42, "nain")
    sampler = recipe["5"]["inputs"]
    assert sampler["seed"] == 42 and sampler["steps"] == 25 and sampler["denoise"] == 1.0
    assert recipe["1"]["inputs"]["ckpt_name"] == ic.COMFY["checkpoint"]
    assert recipe["2"]["inputs"]["text"].startswith("old dwarf, ") and recipe["7"]["inputs"]["filename_prefix"] == "nain"
    assert json.loads(json.dumps(recipe)) == recipe  # la recette s'enregistre telle quelle dans le PNG


def _voice(engine="fish", rtf_gen=10.0, missing=0, status="ok"):
    case = next(c for c in ic.VOICE_CASES if c["engine"] == engine)
    samples = []
    for voice in ic.VOICES:
        for line in ic.LINES:
            for marker in ([False, True] if engine == "fish" and line["marker"] else [False]):
                samples.append({"voice": voice["id"], "line": line["id"], "emotion": line["emotion"],
                                "marker": line["marker"] if marker else None, "status": "ok",
                                "gen_s": rtf_gen, "audio_s": 4.0})
    for sample in samples[:missing]:
        sample.update(status="error", error="boom")
    return {"id": case["id"], "case": case, "status": status, "load_s": 20.0, "samples": samples,
            "vram": {"delta_mib": 3000}}


def test_voice_metrics_rtf_and_universe_estimate():
    m = report.voice_metrics(_voice(rtf_gen=10.0))
    assert m["lines"] == m["lines_ok"] == 14 and m["rtf"] == 2.5
    assert m["universe_s"] == 2.5 * ic.LINES_PER_UNIVERSE * ic.LINE_SECONDS
    assert report.voice_usable(m)


@pytest.mark.parametrize("over", [{"missing": 1}, {"rtf_gen": 4.0 * (ic.MAX_RTF + 1)}, {"status": "error"}])
def test_voice_not_usable_when_a_line_fails_or_too_slow(over):
    assert not report.voice_usable(report.voice_metrics(_voice(**over)))


def test_qwen_counts_one_take_per_line():
    assert report.voice_metrics(_voice("qwen"))["lines"] == len(ic.VOICES) * len(ic.LINES)


def _comfy(**over):
    sample = {"portrait": "nain", "seed": 11, "status": "ok", "gen_s": 18.0, "reproduce_s": 18.0, "black": False,
              "recipe_seed": 11, "reproduction_diff": 0.0, "variant_diff": 20.0}
    samples = [{**sample, "seed": seed, "recipe_seed": seed, "portrait": p["id"]} for p in ic.PORTRAITS for seed in ic.SEEDS]
    samples[0].update(over)
    return report.comfy_metrics({"id": ic.COMFY_CASE["id"], "case": ic.COMFY_CASE, "status": "ok", "samples": samples})


def test_comfy_reproducible_from_its_recipe():
    verdict = report.comfy_verdict(_comfy())
    assert verdict["usable"] and verdict["reproducible"] and verdict["speed_vs_diffusers"] == pytest.approx(18 / 17.4)


@pytest.mark.parametrize("over", [{"reproduction_diff": 12.0}, {"recipe_seed": 99}, {"status": "error"}])
def test_comfy_not_reproducible_when_the_copy_differs_or_the_seed_is_lost(over):
    verdict = report.comfy_verdict(_comfy(**over))
    assert not verdict["reproducible"] and not verdict["usable"]


def test_comfy_black_image_is_not_usable():
    verdict = report.comfy_verdict(_comfy(black=True))
    assert verdict["reproducible"] and not verdict["usable"]


def test_liveportrait_measure():
    m = report.lp_metrics({"id": "liveportrait-fp32", "case": ic.LP_CASES[0], "status": "ok", "video_s": 4.0,
                           "gen_s": 20.0, "vram": {"delta_mib": 2000}})
    assert m["s_per_video_s"] == 5.0 and m["usable"]
    slow = report.lp_metrics({"id": "liveportrait-fp32", "case": ic.LP_CASES[0], "status": "ok", "video_s": 1.0,
                              "gen_s": ic.LP_MAX_S_PER_VIDEO_S + 1})
    assert not slow["usable"]
    failed = report.lp_metrics({"id": "liveportrait-fp16", "case": ic.LP_CASES[1], "status": "error", "error": "x"})
    assert failed["s_per_video_s"] is None and not failed["usable"]


def test_recipe_round_trip_through_a_real_png(tmp_path):
    """ID-13 : la recette (workflow et graine) voyage avec le portrait, dans le PNG, comme l'écrit ComfyUI."""
    Image = pytest.importorskip("PIL.Image")
    PngImagePlugin = pytest.importorskip("PIL.PngImagePlugin")
    recipe = ic.workflow("young thief", 22, "voleuse")
    info = PngImagePlugin.PngInfo()
    info.add_text("prompt", json.dumps(recipe))
    original, copy, other = tmp_path / "a.png", tmp_path / "b.png", tmp_path / "c.png"
    Image.new("RGB", (8, 8), (120, 30, 30)).save(original, pnginfo=info)
    Image.new("RGB", (8, 8), (120, 30, 30)).save(copy)
    Image.new("RGB", (8, 8), (100, 30, 30)).save(other)
    engine = ident_case.RealEngine(tmp_path)
    assert engine.recipe_from_png(original) == recipe
    assert engine.mean_diff(original, copy) == 0.0 and engine.mean_diff(original, other) == pytest.approx(20 / 3)
    assert not engine.black(original)


class _FlakyVoice(ident_case.SimEngine):
    """La colère ne sort pas, une fois sur deux."""

    def speak(self, handle, voice_id, text, out):
        if "Dehors" in text and voice_id == ic.VOICES[0]["id"]:
            raise RuntimeError("aucun audio")
        return super().speak(handle, voice_id, text, out)


def test_a_failed_line_is_recorded_and_the_others_continue(tmp_path):
    result = ident_case.run_voice(_FlakyVoice(), ic.FISH_CASES[0], tmp_path)
    failed = [s for s in result["samples"] if s["status"] != "ok"]
    assert len(failed) == 2 and {s["line"] for s in failed} == {"colere"}  # avec et sans marqueur
    assert len(result["samples"]) == 14


def test_liveportrait_falls_back_to_its_sample_when_the_portrait_has_no_face(tmp_path, monkeypatch):
    """Un portrait peint sans visage détecté : la mesure se refait sur l'exemple livré avec LivePortrait."""
    monkeypatch.setenv("LIVEPORTRAIT_HOME", str(tmp_path / "lp"))
    made = tmp_path / "images" / ic.COMFY_CASE["id"] / f"{ic.PORTRAITS[0]['id']}-seed1_.png"
    made.parent.mkdir(parents=True)
    made.write_bytes(b"png")
    seen = []

    class NoFace(ident_case.SimEngine):
        def first_run_warm(self, case, source, out):
            seen.append(source)
            if source == made:
                raise RuntimeError("No face detected")

    result = ident_case.run_liveportrait(NoFace(), ic.LP_CASES[0], tmp_path)
    assert seen == [made, ident_case.lp_fallback()] and result["source"] == ic.LP_SOURCE_FALLBACK.split("/")[-1]


def test_simulated_bench_runs_end_to_end_without_writing_media(tmp_path):
    out = tmp_path / "out"
    (out / "cases").mkdir(parents=True)
    (out / "cases" / "comfy-sd15-fp32.json").write_text('{"stale": true}', encoding="utf-8")  # lancement précédent

    assert ident_run.main(["--simulate", "--out", str(out), "--cache", str(tmp_path / "cache")]) == 0

    data = json.loads((out / "rapport-identite.json").read_text(encoding="utf-8"))
    assert {m["id"] for m in data["voices"]} == {c["id"] for c in ic.VOICE_CASES}
    assert all(m["status"] == "ok" for m in data["voices"] + data["liveportrait"]) and data["comfy"]["status"] == "ok"
    assert data["comfy_verdict"]["reproducible"] and data["comfy"]["identical"] == 4
    markdown = (out / "rapport-identite.md").read_text(encoding="utf-8")
    assert "simulation" in markdown and "cc-by-nc-sa-4.0" in markdown and "LivePortrait" in markdown
    listening = (out / "ecoute-identite.md").read_text(encoding="utf-8")
    assert "(scared)" in listening and "qwen-base-1.7b-fp32" in listening
    assert [p for p in out.rglob("*") if p.suffix.lower() in MEDIA_SUFFIXES] == []


def test_stages_add_up_to_one_report(tmp_path):
    """run-identite.ps1 enchaîne quatre étapes dans quatre images : le rapport final contient tout."""
    out = tmp_path / "out"
    for stage in ("qwen", "fish", "comfy", "liveportrait"):
        assert ident_run.main(["--simulate", "--out", str(out), "--only", stage]) == 0
    data = json.loads((out / "rapport-identite.json").read_text(encoding="utf-8"))
    assert len(data["voices"]) == len(ic.VOICE_CASES) and data["comfy"] and len(data["liveportrait"]) == 2


def test_readme_script_and_compose_cover_the_identity_bench():
    readme = (BENCH / "README.md").read_text(encoding="utf-8")
    script = (BENCH / "run-identite.ps1").read_text(encoding="utf-8")
    compose = (BENCH / "compose.yaml").read_text(encoding="utf-8")
    assert "run-identite.ps1" in readme and "YVE-461" in script
    for stage in ("qwen", "fish", "comfy", "liveportrait"):
        assert f'"--only", "{stage}"' in script and f"  {stage}:" in compose
    # Le jeton Hugging Face reste en mémoire : saisi masqué, passé par l'environnement, effacé à la fin.
    assert "-AsSecureString" in script and "ZeroFreeBSTR" in script and "$env:HF_TOKEN = $null" in script
    assert "HF_TOKEN" in compose and "hf_" not in script + compose
    # Build renvoie un booléen : la sortie de docker part à l'écran, jamais dans la valeur de retour (sinon le banc
    # lancerait une étape dont l'image n'a pas été construite).
    build = script.split("function Build", 1)[1].split("\nfunction ", 1)[0]
    assert "build $service 2>&1 | Tee-Object -FilePath $console -Append | Out-Host" in build


def test_fish_image_installs_its_source_only_dependencies_and_click():
    dockerfile = (BENCH / "Dockerfile.fish").read_text(encoding="utf-8")
    assert "antlr4-python3-runtime==4.9.3" in dockerfile.split("--only-binary")[0]
    assert "click" in (BENCH / "requirements-fish.txt").read_text(encoding="utf-8").split()


def test_comfy_image_removes_triton_after_its_requirements():
    # comfy-kitchen initialise triton à l'import, qui compile un module C : sans compilateur, ComfyUI s'arrête au
    # démarrage (banc du 26/12). Triton ne sert pas sur Pascal ; sans lui, comfy-kitchen se rabat sur ses autres moteurs.
    dockerfile = (BENCH / "Dockerfile.comfy").read_text(encoding="utf-8")
    requirements = dockerfile.index("/opt/comfyui/requirements.txt")
    assert dockerfile.index("pip uninstall -y triton") > requirements


def test_fish_cases_have_a_shorter_timeout():
    assert all(case["timeout"] <= 3600 for case in ic.FISH_CASES)
