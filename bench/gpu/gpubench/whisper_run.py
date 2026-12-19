"""Orchestrateur du banc Whisper : corpus, transcription GPU puis CPU, cohabitation, puis rapport.

`--simulate` fait tout le parcours sans GPU ni modèle (CI).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

from . import whisper_config as wc
from . import whisper_report
from .vram import gpu_info
from .whisper_case import corpus_key


def _versions() -> dict:
    out = {}
    for package, key in (("faster-whisper", "faster_whisper"), ("ctranslate2", "ctranslate2"), ("torch", "torch")):
        try:
            out[key] = metadata.version(package)
        except metadata.PackageNotFoundError:
            out[key] = None
    return out


def _cuda_devices(simulate: bool) -> int:
    if simulate:
        return 1
    try:
        import ctranslate2

        return ctranslate2.get_cuda_device_count()
    except Exception:  # noqa: BLE001
        return 0


def _record_failure(out: Path, case_id: str, kind: str, case: dict, status: str, detail: str) -> None:
    path = out / "cases" / f"{case_id}.json"
    if not path.exists():
        path.write_text(json.dumps({"id": case_id, "kind": kind, "case": case, "status": status, "error": detail},
                                   indent=2, ensure_ascii=False), encoding="utf-8")


def run_case(out: Path, case_id: str, kind: str, case: dict, extra: list[str], timeout: int,
             env: dict | None = None) -> dict:
    log_path = out / "logs" / f"{case_id}.log"
    (out / "cases" / f"{case_id}.json").unlink(missing_ok=True)  # jamais le résultat d'un lancement précédent
    print(f"\n=== {case_id} ===", flush=True)
    start = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log:
        try:
            proc = subprocess.run([sys.executable, "-m", "gpubench.whisper_case", "--case", case_id, "--out", str(out),
                                   *extra], stdout=log, stderr=subprocess.STDOUT, timeout=timeout,
                                  env={**os.environ, **(env or {})}, cwd=Path(__file__).resolve().parents[1])
            if proc.returncode != 0:
                _record_failure(out, case_id, kind, case, "crash", f"code de sortie {proc.returncode}, voir logs/{case_id}.log")
        except subprocess.TimeoutExpired:
            _record_failure(out, case_id, kind, case, "timeout", f"plus de {timeout} s")
    result = json.loads((out / "cases" / f"{case_id}.json").read_text(encoding="utf-8"))
    print(f"    -> {result['status']} en {time.perf_counter() - start:.0f} s", flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Banc Whisper GTX 1080 : vitesse, français, mémoire")
    parser.add_argument("--out", type=Path, default=Path("/resultats"))
    parser.add_argument("--corpus-dir", type=Path, default=Path("/cache/whisper-corpus"))
    parser.add_argument("--recordings", type=Path, default=Path("/enregistrements"))
    parser.add_argument("--only", choices=["all", "gpu", "cpu", "cohab"], default="all")
    parser.add_argument("--timeout", type=int, default=2400, help="secondes maximum par cas")
    parser.add_argument("--simulate", action="store_true", help="sans GPU ni modèle (CI)")
    args = parser.parse_args(argv)
    for sub in ("cases", "logs"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)

    meta = {"date": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "simulate": args.simulate,
            "gpu": {} if args.simulate else gpu_info(), **_versions(), "cpu_count": os.cpu_count()}
    print(json.dumps(meta, indent=2, ensure_ascii=False), flush=True)
    if not _cuda_devices(args.simulate):
        print("ERREUR : CTranslate2 ne voit aucune carte CUDA (vérifie --gpus all et le pilote NVIDIA).", file=sys.stderr)
        return 2

    # Le corpus de synthèse est rangé par empreinte : il n'est régénéré que si les phrases ou les voix changent.
    corpus_dir = args.corpus_dir / f"{'simulation-' if args.simulate else ''}{corpus_key()}"
    common = ["--corpus-dir", str(corpus_dir), "--recordings", str(args.recordings)]
    common += ["--simulate"] if args.simulate else []

    start = time.perf_counter()
    if args.only != "cpu":
        preflight = run_case(args.out, "preflight", "preflight", {}, common, 900)
        if preflight["status"] != "ok":
            print("ERREUR : CTranslate2 ne calcule pas sur la carte, voir logs/preflight.log :",
                  json.dumps(preflight.get("checks"), ensure_ascii=False), file=sys.stderr)
            return 4
        meta["preflight"] = preflight.get("checks")
    # Corpus : 40 synthèses VoiceDesign fp32 et le téléchargement du modèle au premier lancement.
    corpus = run_case(args.out, "corpus", "corpus", {}, common, 3 * args.timeout)
    if corpus["status"] != "ok":
        print("ERREUR : le corpus n'a pas pu être préparé, voir logs/corpus.log", file=sys.stderr)
        return 3
    if args.only in ("all", "gpu"):
        for case in wc.GPU_CASES:
            run_case(args.out, case["id"], "stt", case, common, args.timeout)
    if args.only in ("all", "cpu"):
        for case in wc.CPU_CASES:
            run_case(args.out, case["id"], "stt", case, common, args.timeout)
    if args.only in ("all", "cohab"):
        stt = [whisper_report.stt_metrics(json.loads(p.read_text(encoding="utf-8")))
               for p in sorted((args.out / "cases").glob("*.json"))
               if p.stem in {c["id"] for c in wc.GPU_CASES}]
        for case in wc.COHAB_CASES:
            compute_type = whisper_report.cohab_compute_type(stt, case["model"])
            # Allocateur qui rend la mémoire au pilote : sans lui, Whisper déchargé garde sa VRAM en cache.
            run_case(args.out, case["id"], "cohab", case, [*common, "--compute-type", compute_type], args.timeout,
                     env={"CT2_CUDA_ALLOCATOR": "cuda_malloc_async"})
    meta["elapsed_s"] = time.perf_counter() - start

    report = whisper_report.build(args.out, meta)
    print("\nChoix proposé :", json.dumps(report["choice"], ensure_ascii=False))
    print(f"Rapport : {args.out / 'rapport-whisper.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
