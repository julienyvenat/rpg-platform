"""Banc musique (bench/gpu, CDC Musique générée en local lot 0) : jointures, chant, choix, et tout le kit simulé."""

import json
import re
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench" / "gpu"
sys.path.insert(0, str(BENCH))

from gpubench import music_case, music_config as mc, music_report as report, music_run  # noqa: E402

AUDIO_SUFFIXES = {".wav", ".ogg", ".flac", ".mp3", ".opus"}


def _track(item="taverne", kind="instrumental", **over):
    track = {"item": item, "kind": kind, "status": "ok", "requested_s": 150.0, "gen_s": 300.0, "finite": True,
             "level_dbfs": -14.0, "duration_s": 150.0, "start_silence_s": 0.1, "end_silence_s": 0.2, "jump_db": 2.0,
             "similarity": 0.9}
    return {**track, **over}


@pytest.mark.parametrize("over,expected", [
    ({}, True),
    ({"end_silence_s": 3.0}, False),  # fondu de fin : on entendrait un trou à chaque tour
    ({"jump_db": 9.0}, False),
    ({"similarity": 0.5}, False),
    ({"level_dbfs": -60.0}, False),  # muet (NaN du fp16 ramené à zéro, par exemple)
    ({"finite": False}, False),
    ({"status": "error"}, False),
])
def test_loop_ok(over, expected):
    assert report.loop_ok(_track(**over)) is expected


def test_sung_text_drops_section_tags():
    assert mc.sung_text("[Verse 1]\nAu Sanglier d'or\n\n[Chorus]\nLevez vos chopes") == "Au Sanglier d'or Levez vos chopes"
    for song in mc.SONGS:
        assert "[" not in mc.sung_text(song["lyrics"]) and len(mc.sung_text(song["lyrics"]).split()) >= 30


@pytest.mark.parametrize("rates,expected", [
    ({"fr": 0.2, "en": 0.3}, "oui"),
    ({"fr": 0.5, "en": 0.1}, "partiel"),
    ({"fr": 0.2, "en": 0.9}, "non"),
    ({"fr": 0.2}, None),
    (None, None),
])
def test_sung_verdict_needs_both_languages(rates, expected):
    assert report.sung_verdict(rates) == expected


def test_models_are_pinned_and_licences_documented():
    for model in mc.MODELS.values():
        assert re.fullmatch(r"[0-9a-f]{40}", model["revision"]) and re.fullmatch(r"[0-9a-f]{40}", model["code_commit"])
        assert model["license_url"].startswith("https://") and model["license_note"]
    assert mc.ACE15["license"] == "mit"
    assert {c["engine"] for c in mc.GEN_CASES} == set(mc.MODELS)


def test_durations_follow_the_cdc():
    assert 120 <= mc.DURATION_S <= 180  # MG-8 : boucles de 2 à 3 minutes
    assert mc.TARGET_GEN_S < mc.MAX_GEN_S
    assert {s["lang"] for s in mc.SONGS} == {"fr", "en"}
    assert all("instrumental" in p["caption"] for p in mc.PROMPTS)  # instrumental par défaut


def _gen(case_id, gen_max=300.0, loops=3, muted=0, ok=3, licence=True, vram=5000):
    engine = next(c["engine"] for c in mc.GEN_CASES if c["id"] == case_id)
    return {"id": case_id, "engine": engine, "status": "ok", "license_ok": licence, "instrumental": 3,
            "instrumental_ok": ok, "muted": muted, "loops_ok": loops, "gen_max_s": gen_max, "vram_delta_mib": vram}


def test_choose_prefers_target_then_loops_then_speed():
    gen = [_gen("ace15-turbo", 500, loops=2), _gen("ace15-turbo-offload", 550, loops=3),
           _gen("ace15-turbo-lm06", 1200, loops=3)]
    choice = report.choose(gen)
    assert choice["model"] == "ace15-turbo-offload" and choice["within_target"]
    gen = [_gen("ace15-turbo", 900, loops=2), _gen("ace15-turbo-lm06", 1200, loops=3)]
    assert report.choose(gen)["model"] == "ace15-turbo-lm06" and not report.choose(gen)["within_target"]


@pytest.mark.parametrize("bad", [
    {"licence": False}, {"muted": 1}, {"ok": 2}, {"gen_max": mc.MAX_GEN_S + 1}, {"loops": 0},
])
def test_choose_rejects_licence_mute_missing_too_slow_or_no_loop(bad):
    assert report.choose([_gen("ace15-turbo", **bad)])["model"] is None


@pytest.mark.parametrize("cohab", [{"residual_mib": 900, "voice_back": True}, {"residual_mib": 0, "voice_back": False}])
def test_choose_rejects_a_model_that_leaks_or_keeps_the_voice_out(cohab):
    gen = [_gen("ace15-turbo", 300), _gen("ace15-turbo-offload", 400)]
    choice = report.choose(gen, None, [{"music_case": "ace15-turbo", **cohab}])
    assert choice["model"] == "ace15-turbo-offload"
    assert report.choose(gen, None, [{"music_case": "ace15-turbo", "residual_mib": 0, "voice_back": True}])[
        "model"] == "ace15-turbo"


def test_choose_reports_singing_of_the_chosen_case():
    choice = report.choose([_gen("ace15-turbo")], {"ace15-turbo": {"fr": 0.5, "en": 0.2}})
    assert choice["singing"] == "partiel"


def test_cohab_metrics_detects_unload_leak():
    steps = {"vram_initial": {"status": "ok", "vram_mib": 1700},
             "voice_load": {"status": "ok", "s": 9.0, "vram_mib": 7400},
             "swap_voice_unload": {"status": "ok", "s": 1.0}, "vram_without_voice": {"status": "ok", "vram_mib": 1750},
             "swap_music_load": {"status": "ok", "s": 40.0}, "swap_music_run": {"status": "ok", "s": 90.0},
             "swap_music_unload": {"status": "ok", "s": 1.0}, "vram_after_music": {"status": "ok", "vram_mib": 2650},
             "swap_voice_reload": {"status": "ok", "s": 9.0}, "swap_voice_run": {"status": "ok", "s": 30.0}}
    m = report.cohab_metrics({"id": "cohab-voix", "status": "ok", "music_case": "ace15-turbo", "coexist": False,
                              "steps": steps})
    assert m["vram_voice_mib"] == 5700 and m["residual_mib"] == 900 > report.UNLOAD_RESIDUAL_MAX_MIB
    assert m["swap_in_s"] == 41.0 and m["swap_back_s"] == 10.0 and m["voice_back"]


class _FlakyEngine(music_case.SimEngine):
    """Le deuxième morceau ne s'écrit pas, le troisième est trop lent."""

    def __init__(self):
        super().__init__()
        self.unloaded = False

    def save(self, path, audio, sr):
        if audio["item"] == mc.PROMPTS[1]["id"]:
            raise OSError("écriture OGG refusée")

    def gen_seconds(self, handle, duration):
        return mc.MAX_GEN_S + 1 if self.calls > 2 else 60.0

    def generate(self, handle, item, duration):
        self.calls = getattr(self, "calls", 0) + 1
        return super().generate(handle, item, duration)

    def unload(self, handle):
        self.unloaded = True
        super().unload(handle)


def test_generation_keeps_going_after_a_track_error_and_stops_after_a_slow_track(tmp_path):
    engine, partial = _FlakyEngine(), []
    result = music_case.run_generation(engine, mc.GEN_CASES[0], tmp_path, progress=partial.append)
    status = [t["status"] for t in result["tracks"]]
    assert status[:3] == ["ok", "error", "ok"] and set(status[3:]) == {"skipped"}
    assert engine.unloaded and len(partial) == len(result["tracks"])


def test_timeout_keeps_the_tracks_already_measured(tmp_path):
    (tmp_path / "cases").mkdir()
    (tmp_path / "cases" / "ace15-turbo.json").write_text(json.dumps(
        {"id": "ace15-turbo", "kind": "gen", "case": mc.GEN_CASES[0], "status": "partial", "tracks": [_track()]}))
    music_run._record_failure(tmp_path, "ace15-turbo", "timeout", "plus de 10 s")
    data = json.loads((tmp_path / "cases" / "ace15-turbo.json").read_text())
    assert data["status"] == "timeout" and data["tracks"] == [_track()]


def test_simulated_bench_runs_end_to_end_without_writing_audio(tmp_path):
    out = tmp_path / "out"
    (out / "cases").mkdir(parents=True)
    (out / "cases" / "ace15-turbo.json").write_text('{"stale": true}', encoding="utf-8")  # lancement précédent

    assert music_run.main(["--simulate", "--out", str(out), "--cache", str(tmp_path / "cache")]) == 0

    data = json.loads((out / "rapport-musique.json").read_text(encoding="utf-8"))
    assert {m["id"] for m in data["gen"]} == {c["id"] for c in mc.GEN_CASES}
    assert all(m["status"] == "ok" for m in data["gen"] + data["cohab"])
    assert data["choice"]["model"] in {c["id"] for c in mc.ACE_CASES}
    assert data["choice"]["singing"] in {"oui", "partiel", "non"}
    assert data["licences"]["cards"] == {"ace15": "mit", "flash": "other"}
    cohab = data["cohab"][0]
    assert cohab["coexist"] is False and cohab["residual_mib"] == 0 and cohab["voice_back"]
    flash = next(m for m in data["gen"] if m["engine"] == "flash")
    assert flash["failed"]  # trop lent en simulation : les morceaux suivants sont sautés, pas attendus des heures
    markdown = (out / "rapport-musique.md").read_text(encoding="utf-8")
    assert "Choix proposé" in markdown and "simulation" in markdown and "ACE Music v1 Flash" in markdown
    assert "taverne" in (out / "ecoute-musique.md").read_text(encoding="utf-8")
    assert [p for p in out.rglob("*") if p.suffix.lower() in AUDIO_SUFFIXES] == []


def test_stages_add_up_to_one_report(tmp_path):
    """run-music.ps1 enchaîne trois étapes dans deux images : le rapport final contient tout."""
    out = tmp_path / "out"
    for stage in ("ace", "flash", "intelligibilite"):
        assert music_run.main(["--simulate", "--out", str(out), "--only", stage]) == 0
    data = json.loads((out / "rapport-musique.json").read_text(encoding="utf-8"))
    assert len(data["gen"]) == len(mc.GEN_CASES) and data["cohab"] and data["sung"]


def test_readme_and_script_cover_the_music_bench():
    readme = (BENCH / "README.md").read_text(encoding="utf-8")
    script = (BENCH / "run-music.ps1").read_text(encoding="utf-8")
    assert "run-music.ps1" in readme and "YVE-441" in script
    for stage in ("ace", "intelligibilite"):
        assert f'"--only", "{stage}"' in script
    assert '"--only", "flash"' in (BENCH / "Dockerfile.flash").read_text(encoding="utf-8")


def test_seam_on_real_signals():
    np = pytest.importorskip("numpy")
    from gpubench import loop

    sr = 8000
    t = np.arange(int(20 * sr)) / sr
    tone = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    steady = loop.seam(np.stack([tone, tone]), sr)
    assert report.loop_ok({**_track(), **steady})
    faded = tone * np.clip((t[-1] - t) / 4, 0, 1)  # fondu de 4 s puis silence
    faded[-3 * sr:] = 0
    seam = loop.seam(faded, sr)
    assert seam["end_silence_s"] >= 2.9 and not report.loop_ok({**_track(), **seam})
    assert loop.seam(np.full(sr * 5, np.nan, dtype=np.float32), sr)["finite"] is False
    excerpt = loop.excerpt(np.stack([tone, tone]), sr)
    assert excerpt.shape == (2, int((2 * mc.EXCERPT_S + mc.LOOP_XFADE_S) * sr))


def test_save_writes_a_long_ogg_without_crashing(tmp_path):
    """libsndfile 1.2 plante (segfault) sur un seul `sf.write` OGG de 150 s : le banc du 22/12 n'a laissé que
    des en-têtes de 4 Ko. L'écriture se fait donc par blocs, dans un processus à part ici pour survivre au plantage."""
    pytest.importorskip("numpy")
    pytest.importorskip("soundfile")
    import subprocess

    code = ("import numpy as np, pathlib, sys; from gpubench import music_case;"
            "sr = 48000; t = np.arange(int(150 * sr)) / sr;"
            "a = (0.3 * np.sin(2 * np.pi * 440 * t) + 0.05 * np.random.default_rng(0).standard_normal(t.size));"
            "music_case.RealEngine(pathlib.Path(sys.argv[1]), 'cpu').save(pathlib.Path(sys.argv[1]) / 'a.ogg',"
            " np.stack([a, a]).astype(np.float32), sr)")
    proc = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=BENCH, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr[-2000:]
    import soundfile as sf

    info = sf.info(str(tmp_path / "a.ogg"))
    assert info.channels == 2 and abs(info.duration - 150.0) < 0.1


def test_download_retries_a_broken_transfer(tmp_path, monkeypatch):
    """Le téléchargement de Flash s'est arrêté sur une erreur réseau du CDN : on reprend, les fichiers déjà là restent."""
    import types

    calls = []

    def snapshot_download(repo, **kwargs):
        calls.append(repo)
        if len(calls) < 3:
            raise RuntimeError("CAS Client Error: error sending request")

    monkeypatch.setitem(sys.modules, "huggingface_hub", types.SimpleNamespace(snapshot_download=snapshot_download))
    monkeypatch.setattr(music_case.time, "sleep", lambda s: None)
    assert music_case.RealEngine(tmp_path, "cpu").download("flash") == tmp_path / "flash"
    assert calls == [mc.FLASH["repo"]] * 3

    calls.clear()
    monkeypatch.setattr(music_case, "DOWNLOAD_ATTEMPTS", 2)
    with pytest.raises(RuntimeError, match="CAS"):
        music_case.RealEngine(tmp_path, "cpu").download("flash")
