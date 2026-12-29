"""Banc Whisper (bench/gpu, CDC Saisie vocale lot 0) : taux d'erreur, choix, et tout le kit en mode simulé, sans GPU."""

import json
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1] / "bench" / "gpu"
sys.path.insert(0, str(BENCH))

from gpubench import wer, whisper_case, whisper_config as wc, whisper_report as report, whisper_run  # noqa: E402

AUDIO_SUFFIXES = {".wav", ".m4a", ".mp3", ".ogg", ".flac", ".opus", ".webm"}


def test_wer_ignores_case_punctuation_and_apostrophes_but_not_accents():
    assert wer.errors("Thalgrim, tu peux crocheter la serrure ?", "thalgrim tu peux crocheter la serrure") == (0, 6)
    assert wer.errors("la crypte d'Ostrevald", "La crypte d’Ostrevald.") == (0, 4)
    assert wer.errors("Brumécueil", "Brumecueil") == (1, 1)


def test_wer_counts_substitutions_insertions_and_deletions():
    assert wer.errors("je lance un sort", "je lance sort de feu") == (3, 4)
    assert wer.edit_distance([], ["a"]) == 1


def test_nouns_found_needs_exact_spelling_and_handles_multiword_names():
    text = "On négocie avec les marchands de Kel Doran, Zéphyrine aussi."
    assert wer.nouns_found(["Kel Doran", "Zéphyrine", "Varkhos"], text) == 2
    assert wer.nouns_found(["Kel Doran"], "les marchands de Keldoran") == 0


def test_vocabulary_goes_to_initial_prompt_or_hotwords():
    assert wc.vocab_kwargs("fr", None) == {}
    assert "Kaelthar" in wc.vocab_kwargs("fr", "initial_prompt")["initial_prompt"]
    assert wc.vocab_kwargs("en", "hotwords")["hotwords"].startswith("Kaelthar ")


def test_corpus_phrases_have_known_vocabulary_and_no_digits():
    for phrase in wc.PHRASES:
        assert not any(ch.isdigit() for ch in phrase["text"]), phrase["id"]
        for noun in phrase["nouns"]:
            assert noun in phrase["text"] and noun in wc.VOCABULARY[phrase["lang"]], (phrase["id"], noun)


def test_readme_lists_every_phrase_to_record():
    readme = (BENCH / "README.md").read_text(encoding="utf-8")
    for phrase in wc.PHRASES:
        assert f"`{phrase['id']}`" in readme and phrase["text"] in readme, phrase["id"]


def test_percentile_nearest_rank():
    assert report.percentile(list(range(1, 41)), 95) == 38
    assert report.percentile([3.0], 95) == 3.0
    assert report.percentile([], 50) is None


def _stt(case_id, p95, wer_rate, vram=1000, device=None):
    case = next(c for c in wc.GPU_CASES + wc.CPU_CASES if c["id"] == case_id)
    rate = {"wer": wer_rate, "nouns": 1.0, "p50_s": p95 / 2, "p95_s": p95, "max_s": p95, "n": 10}
    return {"id": case_id, "model": case["model"], "device": device or case["device"],
            "compute_type": case["compute_type"], "status": "ok", "vram_delta_mib": vram,
            "settings": {"hotwords": rate}, "best": "hotwords", "breakdown": {}}


def _cohab(model, other, coexist, swap_in=3.0):
    return {"id": f"cohab-{other}-{model}", "model": model, "other": other, "status": "ok", "coexist": coexist,
            "compute_type": "int8",
            "swap_in_s": swap_in, "swap_back_s": 9.0}


def test_choose_prefers_target_latency_then_fewest_errors():
    stt = [_stt("small-gpu-int8", 0.5, 0.12), _stt("medium-gpu-int8", 1.8, 0.06),
           _stt("large-v3-turbo-gpu-int8", 2.5, 0.03), _stt("small-cpu-int8", 3.5, 0.12)]
    choice = report.choose(stt, [_cohab("medium", "voice", True), _cohab("medium", "image", True)])
    assert choice["model"] == "medium-gpu-int8"  # turbo est meilleur mais au-dessus de la cible de 2 s
    assert choice["strategy"] == "resident"
    assert choice["cpu"] == "small-cpu-int8" and choice["cpu_within_max"]


def test_choose_falls_back_to_threshold_then_none():
    stt = [_stt("medium-gpu-int8", 3.0, 0.06), _stt("large-v3-turbo-gpu-int8", 3.9, 0.03)]
    assert report.choose(stt, [])["model"] == "large-v3-turbo-gpu-int8"
    choice = report.choose([_stt("medium-gpu-int8", 4.5, 0.06)], [])
    assert choice["model"] is None and choice["strategy"] is None


@pytest.mark.parametrize("voice,image,swap,expected", [
    (True, True, 3.0, "resident"),
    (False, True, 3.0, "permutation"),
    (False, True, 6.0, "seance"),
])
def test_memory_strategy(voice, image, swap, expected):
    stt = [_stt("medium-gpu-int8", 1.0, 0.05)]
    cohab = [_cohab("medium", "voice", voice, swap), _cohab("medium", "image", image, swap)]
    assert report.choose(stt, cohab)["strategy"] == expected


def test_cohabitation_is_judged_with_the_chosen_precision():
    stt = [_stt("medium-gpu-int8", 1.0, 0.08, vram=900), _stt("medium-gpu-float32", 1.5, 0.05, vram=2000)]
    assert report.cohab_compute_type(stt, "medium") == "float32"  # moins d'erreurs, sous la cible
    int8 = [{**_cohab("medium", other, True), "compute_type": "int8"} for other in wc.OTHERS]
    assert report.choose(stt, int8)["strategy"] == "inconnue"  # mesures d'une autre précision : pas de conclusion
    float32 = [{**_cohab("medium", other, True), "compute_type": "float32"} for other in wc.OTHERS]
    assert report.choose(stt, float32)["strategy"] == "resident"


def test_fastest_compute_type_defaults_to_int8():
    stt = [_stt("medium-gpu-int8", 2.0, 0.05), _stt("medium-gpu-float32", 1.5, 0.05)]
    assert report.fastest_compute_type(stt, "medium") == "float32"
    assert report.fastest_compute_type(stt, "small") == "int8"


def test_simulated_bench_runs_end_to_end_without_writing_audio(tmp_path):
    out, corpus, recordings = tmp_path / "out", tmp_path / "corpus", tmp_path / "rec"
    recordings.mkdir()
    (recordings / "fr-04.m4a").write_bytes(b"audio")  # enregistrement réel facultatif de Julien
    (recordings / "fr-05.m4a").write_bytes(b"")  # illisible : écarté sans arrêter le banc
    (recordings / "inconnu.m4a").write_bytes(b"audio")  # ignoré : pas une phrase du corpus
    (out / "cases").mkdir(parents=True)
    (out / "cases" / "small-gpu-int8.json").write_text('{"stale": true}', encoding="utf-8")  # lancement précédent

    code = whisper_run.main(["--simulate", "--out", str(out), "--corpus-dir", str(corpus),
                             "--recordings", str(recordings)])

    assert code == 0
    data = json.loads((out / "rapport-whisper.json").read_text(encoding="utf-8"))
    ids = {m["id"] for m in data["stt"]} | {m["id"] for m in data["cohab"]}
    assert ids == {c["id"] for c in wc.GPU_CASES + wc.CPU_CASES + wc.COHAB_CASES}
    assert all(m["status"] == "ok" for m in data["stt"] + data["cohab"])
    assert data["choice"]["model"] in {c["id"] for c in wc.GPU_CASES}
    assert data["choice"]["strategy"] in report.STRATEGIES
    sources = [c["source"] for c in data["corpus"]["clips"]]
    assert sources.count("enregistrement") == 1 and sources.count("synthese") == 2 * len(wc.PHRASES)
    assert [s.split(" ")[0] for s in data["corpus"]["skipped_recordings"]] == ["fr-05.m4a"]
    assert data["meta"]["preflight"] == {"int8": "ok", "float32": "ok"}
    cpu = next(m for m in data["stt"] if m["id"] == "small-cpu-int8")
    assert cpu["settings"]["base"]["n"] == len(wc.PHRASES) + 1  # une voix par langue + l'enregistrement
    markdown = (out / "rapport-whisper.md").read_text(encoding="utf-8")
    assert "Choix proposé" in markdown and "simulation" in markdown
    assert "Enregistrements écartés : fr-05.m4a" in markdown
    # Seul le corpus du banc est de l'audio : rien d'autre n'est écrit (ici, en simulation, rien du tout).
    written = [p for p in (*out.rglob("*"), *corpus.rglob("*")) if p.suffix.lower() in AUDIO_SUFFIXES]
    assert written == []


def test_corpus_is_reused_when_phrases_do_not_change(tmp_path):
    args = ["--simulate", "--out", str(tmp_path / "out"), "--corpus-dir", str(tmp_path / "corpus"),
            "--only", "cohab", "--recordings", str(tmp_path / "absent")]
    assert whisper_run.main(args) == 0
    assert whisper_run.main(args) == 0
    corpus = json.loads((tmp_path / "out" / "cases" / "corpus.json").read_text(encoding="utf-8"))
    assert corpus["reused"] is True


class _SpillingEngine(whisper_case.SimEngine):
    """Windows (WDDM) : la carte pleine déborde en mémoire partagée sans erreur ; nvidia-smi plafonne au total.
    Seul le plafond de PyTorch (voisin) fait échouer ; CTranslate2 (Whisper) déborde toujours."""

    def __init__(self, used: int, recap: bool = True) -> None:
        super().__init__()
        self.used, self.torch_used, self.budget, self.recap = used, 0, None, recap

    def _alloc(self, mib: int) -> None:
        self.used += mib

    def vram(self) -> int:
        return min(self.used, self.CARD_MIB)

    def cap_torch(self) -> None:
        if self.recap or self.budget is None:
            self.budget = self.torch_used + self.CARD_MIB - self.used - whisper_case.CAP_MARGIN_MIB

    def _torch(self, mib: int) -> None:
        if self.budget is not None and self.torch_used + mib > self.budget:
            raise RuntimeError("CUDA out of memory (plafond simulé)")

    def load_other(self, other, ref):
        self.cap_torch()
        self._torch(self.OTHER_VRAM[other][0])
        self.torch_used += self.OTHER_VRAM[other][0]
        return super().load_other(other, ref)

    def run_other(self, other, handle):
        self._torch(self.OTHER_VRAM[other][1])
        super().run_other(other, handle)  # le pic est rendu avant la lecture de nvidia-smi

    def unload_other(self, handle):
        self.torch_used -= self.OTHER_VRAM[handle["other"]][0]
        super().unload_other(handle)


def _fr_clips():
    return [{"clip": "fr-01-a", "phrase": "fr-01", "voice": "a", "source": "synthese", "file": None, "audio_s": 4.0}]


def test_cohabitation_that_fills_the_card_does_not_coexist():
    engine = _SpillingEngine(used=1500)  # bureau : la voix (5 000) tient seule, pas avec Whisper medium float32
    result = whisper_case.run_cohab(engine, {"model": "medium", "other": "voice"}, _fr_clips(), "float32")
    assert result["overflow"] is True and result["coexist"] is False
    assert report.cohab_metrics({**result, "id": "x", "case": {"model": "medium", "other": "voice"}})["coexist"] is False


def test_neighbour_that_fills_the_card_alone_is_an_error():
    engine = _SpillingEngine(used=3000, recap=False)  # sans plafond utile : la voix seule remplit la carte
    engine.budget = 10**6
    result = whisper_case.run_cohab(engine, {"model": "small", "other": "voice"}, _fr_clips(), "int8")
    assert result["status"] == "error" and "déborde" in result["error"]


@pytest.mark.parametrize("recap, coexist", [(True, False), (False, True)])
def test_neighbour_peak_beside_whisper_is_capped_not_spilled(recap, coexist):
    """Voix (5 000 + pic 1 300) seule : tient. Avec Whisper small (500), son pic déborderait sans être vu
    (rendu avant la lecture) : le plafond recalculé après Whisper en fait une erreur."""
    engine = _SpillingEngine(used=1200, recap=recap)
    result = whisper_case.run_cohab(engine, {"model": "small", "other": "voice"}, _fr_clips(), "int8")
    assert result["status"] == "ok" and result["overflow"] is False
    assert result["coexist"] is coexist


def test_cohabitation_error_makes_the_strategy_unknown():
    stt = [_stt("medium-gpu-int8", 1.0, 0.05)]
    cohab = [{**_cohab("medium", "voice", False), "status": "error", "swap_in_s": None},
             _cohab("medium", "image", True)]
    assert report.choose(stt, cohab)["strategy"] == "inconnue"


def test_powershell_script_offers_every_part_and_refuses_a_second_bench():
    # 22/12 : le banc du modèle local a tourné en même temps et faussé la cohabitation ; on la relance seule.
    script = (BENCH / "run-whisper.ps1").read_text(encoding="utf-8-sig")
    assert '[ValidateSet("all", "gpu", "cpu", "cohab", "vibevoice")]' in script
    assert 'docker ps -q --filter "label=com.docker.compose.project=rpg-gpu-bench"' in script
    assert script.index("docker ps -q") < script.index("docker compose run")
