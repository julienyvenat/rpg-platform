"""Orchestrateur du banc du modèle local : chaque modèle seul, puis avec ses voisins de la carte, puis le rapport.

`--simulate` fait tout le parcours sans GPU, sans moteur ni modèle (CI).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import llm_config as lc
from . import llm_report
from .llm_case import LLAMA_SERVER
from .vram import gpu_info


def run_case(out: Path, case_id: str, extra: list[str], timeout: int) -> dict:
    path = out / "cases" / f"{case_id}.json"
    path.unlink(missing_ok=True)  # jamais le résultat d'un lancement précédent
    print(f"\n=== {case_id} ===", flush=True)
    start = time.perf_counter()
    with (out / "logs" / f"{case_id}.log").open("w", encoding="utf-8") as log:
        # Groupe de processus à part : au délai dépassé, llama-server part avec le cas (sinon il garde port et VRAM).
        proc = subprocess.Popen([sys.executable, "-m", "gpubench.llm_case", "--case", case_id, "--out", str(out),
                                 *extra], stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                cwd=Path(__file__).resolve().parents[1])
        try:
            proc.wait(timeout=timeout)
            status, detail = "crash", f"code de sortie {proc.returncode}, voir logs/{case_id}.log"
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            status, detail = "timeout", f"plus de {timeout} s"
    if not path.exists():
        path.write_text(json.dumps({"id": case_id, "status": status, "error": detail}, ensure_ascii=False),
                        encoding="utf-8")
    result = json.loads(path.read_text(encoding="utf-8"))
    print(f"    -> {result['status']} en {time.perf_counter() - start:.0f} s", flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Banc du modèle local GTX 1080 : vitesse, qualité, partage de la carte")
    parser.add_argument("--out", type=Path, default=Path("/resultats"))
    parser.add_argument("--only", choices=["all", "modeles", "cohab"], default="all")
    parser.add_argument("--timeout", type=int, default=5 * 3600, help="secondes maximum par cas")
    parser.add_argument("--simulate", action="store_true", help="sans GPU, moteur ni modèle (CI)")
    args = parser.parse_args(argv)
    for sub in ("cases", "logs"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)

    meta = {"date": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "simulate": args.simulate,
            "gpu": {} if args.simulate else gpu_info(), "llama_cpp": lc.LLAMA_CPP_TAG,
            "gm_agents": lc.GM_AGENTS_REF, "cpu_count": os.cpu_count()}
    print(json.dumps(meta, indent=2, ensure_ascii=False), flush=True)
    if not args.simulate and not shutil.which(LLAMA_SERVER):
        print("ERREUR : llama-server est introuvable dans l'image (Dockerfile.llm).", file=sys.stderr)
        return 2
    if not args.simulate and not meta["gpu"]:
        print("ERREUR : nvidia-smi ne voit aucune carte (vérifie --gpus all et le pilote NVIDIA).", file=sys.stderr)
        return 2

    extra = ["--simulate"] if args.simulate else []
    start = time.perf_counter()
    if args.only in ("all", "modeles"):
        for case in lc.MODEL_CASES:
            run_case(args.out, case["id"], extra, args.timeout)
    if args.only in ("all", "cohab"):
        for case in lc.COHAB_CASES:
            run_case(args.out, case["id"], extra, 3600)
    meta["elapsed_s"] = round(time.perf_counter() - start)

    report = llm_report.build(args.out, meta)
    print("\nVerdict :", json.dumps(report["choice"], ensure_ascii=False))
    print(f"Rapport : {args.out / 'rapport-llm.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
