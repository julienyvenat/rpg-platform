"""Banc VibeVoice-ASR (bench/gpu, CDC Saisie vocale v1.1, SV-6) : vérité terrain du salon, mesures, choix, et tout le
kit en mode simulé, sans GPU."""

import json
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench" / "gpu"
sys.path.insert(0, str(BENCH))

from gpubench import vibe_case, vibe_config as vc, vibe_eval as ev, vibe_report as report, vibe_run  # noqa: E402

AUDIO_SUFFIXES = {".wav", ".m4a", ".mp3", ".ogg", ".flac", ".opus", ".webm"}


def _line(speaker, start, end, text="un deux", rep=0):
    return {"id": f"{speaker}{start}", "speaker": speaker, "text": text, "start": start, "end": end, "rep": rep}


def _seg(speaker, start, end, chunk=0, text="un deux"):
    return {"speaker": speaker, "start": start, "end": end, "chunk": chunk, "text": text}


def test_dialogue_uses_every_voice_known_names_and_no_digits():
    speakers = {speaker for speaker, _ in vc.DIALOGUE}
    assert speakers == set(vc.VOICES)
    for _, text in vc.DIALOGUE:
        assert not any(ch.isdigit() for ch in text), text
    named = {noun for noun in vc.VOCABULARY if any(noun in text for _, text in vc.DIALOGUE)}
    assert len(named) >= 8


def test_timeline_is_deterministic_and_never_overlaps():
    durations = {line["id"]: 2.0 for line in vc.lines()}
    first, total = ev.timeline(durations)
    assert (first, total) == ev.timeline(durations)
    assert first[0]["start"] == ev.LEAD_S
    for before, after in zip(first, first[1:]):
        gap = after["start"] - before["end"]
        if before["speaker"] == after["speaker"]:
            assert abs(gap - vc.SAME_SPEAKER_GAP_S) < 1e-6
        else:
            assert vc.GAP_S[0] - 1e-6 <= gap <= vc.GAP_S[1] + 1e-6
    assert total == round(first[-1]["end"] + 1.0, 3)


def test_hour_repeats_the_dialogue_and_chunks_cover_it():
    lines = [_line("mj", 0.5, 2.0)]
    hour, count = ev.repeat(lines, 400.0, vc.HOUR_S)
    assert count == 9 and hour[-1]["start"] == 0.5 + 8 * 400.0 and hour[-1]["rep"] == 8
    pieces = ev.chunks(3600.0, 60.0)
    assert len(pieces) == 60 and pieces[-1] == (3540.0, 3600.0)
    assert ev.chunks(130.0, 60.0)[-1] == (120.0, 130.0)
    assert ev.chunks(420.0, None) == [(0.0, 420.0)]


def test_word_errors_by_repetition_ignore_noise_tags():
    ref = [_line("mj", 0, 1, "je lance un sort", 0), _line("mj", 10, 11, "je lance un sort", 1)]
    hyp = [_seg(0, 0, 1, text="je lance un sort"), _seg(None, 2, 3, text="[Silence]"),
           _seg(0, 10, 11, text="je lance sort")]
    words = ev.word_errors(ref, hyp, period=10.0)
    assert (words["errors"], words["words"]) == (1, 8)


def test_speaker_scores_per_chunk_and_across_the_session():
    ref = [_line("mj", 0, 10), _line("lea", 10, 20), _line("mj", 60, 70), _line("lea", 70, 80)]
    # Dans le second morceau, le modèle renumérote : lea devient la voix 0.
    hyp = [_seg(0, 0, 10, 0), _seg(1, 10, 20, 0), _seg(1, 0 + 60, 70, 1), _seg(0, 70, 80, 1)]
    scores = ev.speaker_scores(ref, hyp)
    assert scores["per_chunk"] == 1.0
    assert scores["global"] == 0.5
    assert scores["voices_found"] == 2 and scores["voices_true"] == 2 and scores["unlabelled_s"] == 0


def test_speaker_scores_count_merged_voices_and_whisper_has_none():
    ref = [_line("mj", 0, 10), _line("lea", 10, 20)]
    merged = ev.speaker_scores(ref, [_seg(0, 0, 20)])
    assert merged["per_chunk"] == 0.5 and merged["voices_found"] == 1
    assert ev.speaker_scores(ref, [_seg(None, 0, 20)]) is None


def _m(case_id, rtf=0.8, wer=0.08, chunk=0.95, glob=0.95, status="ok", overflow=False):
    return {"id": case_id, "status": status, "error": None if status == "ok" else "boom", "rtf": rtf, "wer": wer,
            "overflow": overflow, "speaker_chunk": chunk, "speaker_global": glob}


def test_choice_retains_one_minute_pieces_and_flags_renumbering():
    whisper = _m("whisper-60s", rtf=0.05, wer=0.07, chunk=None, glob=None)
    choice = report.choose([whisper, _m("nf4-60s", glob=0.4), _m("nf4-long")])
    assert choice["retained"] and choice["mode"] == "morceaux d'une minute" and not choice["stable_numbering"]


def test_choice_falls_back_to_long_blocks_then_to_whisper():
    whisper = _m("whisper-60s", rtf=0.05, wer=0.07, chunk=None, glob=None)
    choice = report.choose([whisper, _m("nf4-60s", rtf=2.5), _m("nf4-long")])
    assert choice["mode"] == "blocs longs" and "trop lent" in choice["reasons"][0]
    choice = report.choose([whisper, _m("nf4-60s", status="oom"), _m("nf4-long", overflow=True, wer=0.2)])
    assert not choice["retained"]
    assert any("déborde" in r for r in choice["reasons"]) and any("moins bon que Whisper" in r for r in choice["reasons"])


def test_simulated_bench_runs_end_to_end_without_writing_audio(tmp_path):
    out, corpus = tmp_path / "out", tmp_path / "corpus"
    (out / "cases").mkdir(parents=True)
    (out / "cases" / "nf4-60s.json").write_text('{"stale": true}', encoding="utf-8")  # lancement précédent

    code = vibe_run.main(["--simulate", "--stage", "all", "--out", str(out), "--corpus-dir", str(corpus)])

    assert code == 0
    data = json.loads((out / "rapport-vibevoice.json").read_text(encoding="utf-8"))
    assert [m["id"] for m in data["cases"]] == [c["id"] for c in vc.CASES]
    assert all(m["status"] == "ok" for m in data["cases"])
    by_id = {m["id"]: m for m in data["cases"]}
    assert by_id["whisper-60s"]["speaker_chunk"] is None
    assert by_id["nf4-60s"]["audio_s"] >= vc.HOUR_S and by_id["nf4-60s"]["speaker_chunk"] > 0.95
    assert by_id["nf4-long"]["speaker_global"] > 0.95 and by_id["nf4-long"]["nouns_found"] < by_id["nf4-long"]["nouns"]
    # Le simulateur numérote les voix par ordre d'apparition dans chaque morceau : la numérotation n'est pas stable.
    assert data["choice"]["retained"] and data["choice"]["mode"] == "morceaux d'une minute"
    markdown = (out / "rapport-vibevoice.md").read_text(encoding="utf-8")
    assert "simulation" in markdown and "Choix proposé" in markdown and "Extrait reconnu (nf4-long)" in markdown
    written = [p for p in (*out.rglob("*"), *corpus.rglob("*")) if p.suffix.lower() in AUDIO_SUFFIXES]
    assert written == []


def test_salon_key_changes_with_the_dialogue(monkeypatch):
    key = vibe_case.salon_key()
    monkeypatch.setattr(vc, "DIALOGUE", vc.DIALOGUE + [("mj", "Une réplique de plus.")])
    assert vibe_case.salon_key() != key


def test_powershell_script_runs_vibevoice_in_its_own_image_after_the_salon():
    script = (BENCH / "run-whisper.ps1").read_text(encoding="utf-8-sig")
    assert '[ValidateSet("all", "gpu", "cpu", "cohab", "vibevoice")]' in script
    salon = script.index("gpubench.vibe_run --out /resultats --stage salon")
    vibevoice = script.index("--stage vibevoice")
    assert salon < vibevoice < script.index("--stage rapport")
    assert script.index("docker ps -q") < salon
    compose = (BENCH / "compose.yaml").read_text(encoding="utf-8")
    assert "dockerfile: Dockerfile.vibevoice" in compose
    dockerfile = (BENCH / "Dockerfile.vibevoice").read_text(encoding="utf-8")
    assert "whl/cu126 torch==2.7.1" in dockerfile  # roues encore compatibles Pascal


def test_overlapping_segments_never_count_the_same_time_twice():
    ref = [_line("mj", 0, 10)]
    scores = ev.speaker_scores(ref, [_seg(0, 0, 10), _seg(0, 2, 8)])
    assert scores["per_chunk"] == 1.0 and scores["global"] == 1.0


def test_slow_case_stops_early_with_partial_measures(monkeypatch):
    monkeypatch.setattr(vc, "STOP_RTF", 0.5)  # le simulateur calcule VibeVoice à 0,9 × la durée
    durations = {line["id"]: 2.0 for line in vc.lines()}
    lines, dialogue_s = ev.timeline(durations)
    case = next(c for c in vc.CASES if c["id"] == "nf4-60s")
    result = vibe_case.run_transcription(vibe_case.SimEngine(), case, {"lines": lines, "dialogue_s": dialogue_s},
                                         Path("absent"))
    assert result["stopped"] and len(result["pieces"]) == 5 and result["audio_s"] == 300.0
    assert result["planned_s"] >= vc.HOUR_S and result["words"]["words"] > 0


def test_salon_lasts_exactly_one_period_at_both_rates(tmp_path):
    np = pytest.importorskip("numpy")
    sf = pytest.importorskip("soundfile")
    pytest.importorskip("torchaudio")
    (tmp_path / "repliques").mkdir()
    placed = []
    for index, speaker in enumerate(("mj", "lea")):
        sf.write(tmp_path / "repliques" / f"x{index}.wav", np.full(22050, 0.1, dtype=np.float32), 22050)
        placed.append({"id": f"x{index}", "speaker": speaker, "start": 0.5 + 1.6 * index, "end": 1.5 + 1.6 * index})
    total_s = 4.123
    vibe_case.RealEngine().mix(tmp_path, placed, total_s)
    for rate in (vc.VIBE_RATE, vc.WHISPER_RATE):
        assert sf.info(str(tmp_path / f"salon-{rate // 1000}k.wav")).frames == round(total_s * rate)
    looped = vibe_case.RealEngine().load_audio(tmp_path, vc.WHISPER_RATE, 3, total_s)
    assert len(looped) == 3 * round(total_s * vc.WHISPER_RATE)


def test_vibevoice_loads_without_hub_kernels(monkeypatch):
    """transformers 5 remplace RMSNorm par un noyau Triton du Hub, que Pascal et l'image sans compilateur C refusent."""
    import types

    calls = {}

    class Model:
        config = types.SimpleNamespace()

        @classmethod
        def from_pretrained(cls, *args, **kwargs):
            calls.update(kwargs)
            return cls()

        def eval(self):
            return self

    fake_torch = types.SimpleNamespace(float16="fp16", cuda=types.SimpleNamespace(synchronize=lambda: None))
    fake_tf = types.SimpleNamespace(AutoProcessor=types.SimpleNamespace(from_pretrained=lambda *a, **k: None),
                                    BitsAndBytesConfig=lambda **k: k, VibeVoiceAsrForConditionalGeneration=Model)
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    monkeypatch.setitem(sys.modules, "transformers", fake_tf)
    engine = vibe_case.RealEngine()
    monkeypatch.setattr(engine, "cap_torch", lambda: None)
    engine.load_vibevoice()
    assert calls["use_kernels"] is False
