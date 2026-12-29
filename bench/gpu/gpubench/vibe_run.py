"""Orchestrateur du banc VibeVoice-ASR, en trois étapes lancées par run-whisper.ps1 -Only vibevoice :

- `salon` (image du banc) : synthèse du salon, puis Whisper large-v3-turbo int8 en référence ;
- `vibevoice` (image VibeVoice) : contrôle bitsandbytes, téléchargement, puis les cas NF4 ;
- `rapport` : tableau et choix proposé.

`--simulate --stage all` fait tout le parcours sans GPU ni modèle (CI).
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

from . import vibe_config as vc
from . import vibe_report
from .vibe_case import salon_key
from .vram import gpu_info

TIMEOUTS = {"salon": 2 * 3600, "preflight": 900, "download": 2 * 3600, "whisper-60s": 3600, "nf4-long": 3600,
            "nf4-60s": int(4.5 * 3600)}


def _versions() -> dict:
    out = {}
    for package in ("torch", "transformers", "bitsandbytes", "faster-whisper", "qwen-tts"):
        try:
            out[package] = metadata.version(package)
        except metadata.PackageNotFoundError:
            pass
    return out


def run_case(out: Path, case_id: str, extra: list[str]) -> dict:
    log_path = out / "logs" / f"{case_id}.log"
    result_path = out / "cases" / f"{case_id}.json"
    result_path.unlink(missing_ok=True)  # jamais le résultat d'un lancement précédent
    print(f"\n=== {case_id} ===", flush=True)
    start = time.perf_counter()
    failure = None
    with log_path.open("w", encoding="utf-8") as log:
        try:
            proc = subprocess.run([sys.executable, "-m", "gpubench.vibe_case", "--case", case_id, "--out", str(out),
                                   *extra], stdout=log, stderr=subprocess.STDOUT, timeout=TIMEOUTS[case_id],
                                  env=os.environ.copy(), cwd=Path(__file__).resolve().parents[1])
            if proc.returncode != 0:
                failure = ("crash", f"code de sortie {proc.returncode}, voir logs/{case_id}.log")
        except subprocess.TimeoutExpired:
            failure = ("timeout", f"plus de {TIMEOUTS[case_id]} s")
    if failure and not result_path.exists():
        result_path.write_text(json.dumps({"id": case_id, "status": failure[0], "error": failure[1]},
                                          indent=2, ensure_ascii=False), encoding="utf-8")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    print(f"    -> {result['status']} en {time.perf_counter() - start:.0f} s", flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Banc VibeVoice-ASR GTX 1080 : salon à voix connues")
    parser.add_argument("--out", type=Path, default=Path("/resultats"))
    parser.add_argument("--corpus-dir", type=Path, default=Path("/cache/vibevoice-corpus"))
    parser.add_argument("--stage", choices=["salon", "vibevoice", "rapport", "all"], required=True)
    parser.add_argument("--simulate", action="store_true", help="sans GPU ni modèle (CI)")
    args = parser.parse_args(argv)
    for sub in ("cases", "logs"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)
    corpus_dir = args.corpus_dir / f"{'simulation-' if args.simulate else ''}{salon_key()}"
    common = ["--corpus-dir", str(corpus_dir)] + (["--simulate"] if args.simulate else [])
    stages = ["salon", "vibevoice", "rapport"] if args.stage == "all" else [args.stage]
    code = 0

    if "salon" in stages:
        if run_case(args.out, "salon", common)["status"] != "ok":
            print("ERREUR : le salon n'a pas pu être préparé, voir logs/salon.log", file=sys.stderr)
            return 3
        run_case(args.out, "whisper-60s", common)
    if "vibevoice" in stages:
        if not (args.out / "cases" / "salon.json").exists():
            print("ERREUR : lancer d'abord l'étape salon", file=sys.stderr)
            return 3
        if run_case(args.out, "preflight", common)["status"] != "ok":
            print("ERREUR : bitsandbytes ne calcule pas en NF4 sur cette carte, voir logs/preflight.log", file=sys.stderr)
            code = 4
        elif run_case(args.out, "download", common)["status"] != "ok":
            print("ERREUR : VibeVoice-ASR n'a pas pu être téléchargé, voir logs/download.log", file=sys.stderr)
            code = 5
        else:
            for case in vc.CASES:
                if case["engine"] == "vibevoice":
                    run_case(args.out, case["id"], common)
    if "rapport" in stages:
        meta_path = args.out / "meta-vibevoice.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        meta.update({"date": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "simulate": args.simulate})
        report = vibe_report.build(args.out, meta)
        print("\nChoix proposé :", json.dumps(report["choice"], ensure_ascii=False))
        print(f"Rapport : {args.out / 'rapport-vibevoice.md'}")
    else:
        # Chaque étape note sa carte et ses versions : le rapport les réunit.
        meta_path = args.out / "meta-vibevoice.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        meta.setdefault("gpu", {} if args.simulate else gpu_info())
        meta.setdefault("versions", {}).update({args.stage: _versions()})
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return code


if __name__ == "__main__":
    sys.exit(main())
