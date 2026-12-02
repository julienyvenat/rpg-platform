"""Orchestrateur du banc : lance chaque cas dans un sous-processus puis produit les rapports."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
import time
from pathlib import Path

from . import config, report
from .vram import gpu_info


def _torch_meta() -> dict:
    try:
        import torch

        meta = {"torch": torch.__version__, "cuda": torch.version.cuda, "cuda_available": torch.cuda.is_available()}
        if torch.cuda.is_available():
            meta["capability"] = "sm_%d%d" % torch.cuda.get_device_capability(0)
            meta["arch_list"] = torch.cuda.get_arch_list()
        return meta
    except Exception as exc:  # noqa: BLE001
        return {"torch_error": str(exc)}


def _record_failure(out: Path, kind: str, case: dict, status: str, detail: str) -> None:
    path = out / "cases" / f"{case['id']}.json"
    if path.exists():
        return
    path.write_text(json.dumps({"id": case["id"], "kind": kind, "case": case, "status": status, "error": detail},
                               indent=2, ensure_ascii=False), encoding="utf-8")


def run_case(out: Path, kind: str, case: dict, timeout: int) -> None:
    log_path = out / "logs" / f"{case['id']}.log"
    print(f"\n=== {kind} : {case['id']} ({case['model']}) ===", flush=True)
    start = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log:
        try:
            proc = subprocess.run([sys.executable, "-m", "gpubench.case", "--kind", kind, "--case", case["id"],
                                   "--out", str(out)], stdout=log, stderr=subprocess.STDOUT, timeout=timeout)
            if proc.returncode != 0:
                _record_failure(out, kind, case, "crash", f"code de sortie {proc.returncode}, voir logs/{case['id']}.log")
        except subprocess.TimeoutExpired:
            _record_failure(out, kind, case, "timeout", f"plus de {timeout} s")
    result = json.loads((out / "cases" / f"{case['id']}.json").read_text(encoding="utf-8"))
    print(f"    -> {result['status']} en {time.perf_counter() - start:.0f} s", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Banc GTX 1080 : Qwen3-TTS et modèles d'image")
    parser.add_argument("--out", type=Path, default=Path("/resultats"))
    parser.add_argument("--only", choices=["all", "tts", "image"], default="all")
    parser.add_argument("--timeout", type=int, default=2400, help="secondes maximum par cas")
    args = parser.parse_args()
    for sub in ("cases", "logs"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)

    meta = {"date": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "gpu": gpu_info(), **_torch_meta()}
    print(json.dumps(meta, indent=2, ensure_ascii=False), flush=True)
    if not meta.get("cuda_available"):
        print("ERREUR : CUDA indisponible dans le conteneur (vérifie --gpus all et le pilote NVIDIA).", file=sys.stderr)
        sys.exit(2)

    start = time.perf_counter()
    if args.only in ("all", "tts"):
        for case in config.TTS_CASES:
            run_case(args.out, "tts", case, args.timeout)
    if args.only in ("all", "image"):
        for case in config.IMAGE_CASES:
            run_case(args.out, "image", case, args.timeout)
    meta["elapsed_s"] = time.perf_counter() - start

    result = report.build(args.out, meta)
    print("\nChoix proposé :", json.dumps(result["choices"], ensure_ascii=False))
    print(f"Rapport : {args.out / 'rapport.md'}")


if __name__ == "__main__":
    main()
