"""Orchestrateur du banc d'identité v1.2 : voix (Qwen3-TTS puis Fish Speech), ComfyUI, LivePortrait, rapport.

Chaque candidat a son image : `run-identite.ps1` enchaîne `--only qwen` (image du banc des PNJ, voix de référence et
clonage Qwen3-TTS), `--only fish`, `--only comfy` puis `--only liveportrait`. Le rapport est reconstruit à la fin de
chaque étape à partir de tous les cas déjà mesurés.

`--simulate` fait tout le parcours sans GPU ni modèle (CI).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import ident_config as ic
from . import ident_report
from . import portrait_config as pc
from .vram import gpu_info

STAGES = {"qwen": [ic.QWEN_CASE["id"]], "fish": [c["id"] for c in ic.FISH_CASES], "comfy": [ic.COMFY_CASE["id"], *[c["id"] for c in pc.CASES]],
          "liveportrait": [c["id"] for c in ic.LP_CASES]}
ALL_CASES = [*ic.VOICE_CASES, ic.COMFY_CASE, *pc.CASES, *ic.LP_CASES]
STAGES["all"] = [case for stage in list(STAGES.values()) for case in stage]


def _cuda_ok(simulate: bool, device: str) -> bool:
    if simulate or device == "cpu":
        return True
    try:
        import torch

        return torch.cuda.is_available()
    except Exception:  # noqa: BLE001
        return False


def _record_failure(out: Path, case_id: str, status: str, detail: str) -> None:
    path = out / "cases" / f"{case_id}.json"
    if path.exists():
        return
    case = next(c for c in ALL_CASES if c["id"] == case_id)
    path.write_text(json.dumps({"id": case_id, "case": case, "status": status, "error": detail}, indent=2,
                               ensure_ascii=False), encoding="utf-8")


def run_case(out: Path, case_id: str, extra: list[str], timeout: int) -> dict:
    log_path = out / "logs" / f"{case_id}.log"
    (out / "cases" / f"{case_id}.json").unlink(missing_ok=True)  # jamais le résultat d'un lancement précédent
    print(f"\n=== {case_id} ===", flush=True)
    start = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log:
        # Groupe de processus à part : au dépassement, le serveur ComfyUI et LivePortrait meurent aussi.
        proc = subprocess.Popen([sys.executable, "-m", "gpubench.ident_case", "--case", case_id, "--out", str(out),
                                 *extra], stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                cwd=Path(__file__).resolve().parents[1])
        try:
            if proc.wait(timeout=timeout) != 0:
                _record_failure(out, case_id, "crash", f"code de sortie {proc.returncode}, voir logs/{case_id}.log")
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            _record_failure(out, case_id, "timeout", f"plus de {timeout} s")
    result = json.loads((out / "cases" / f"{case_id}.json").read_text(encoding="utf-8"))
    print(f"    -> {result.get('status')} en {time.perf_counter() - start:.0f} s", flush=True)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Banc d'identité v1.2 : Fish Speech, ComfyUI, LivePortrait")
    parser.add_argument("--out", type=Path, default=Path("/resultats"))
    parser.add_argument("--cache", type=Path, default=Path("/cache/identite"))
    parser.add_argument("--only", choices=list(STAGES), default="all")
    parser.add_argument("--timeout", type=int, default=2 * 3600, help="secondes maximum par cas")
    parser.add_argument("--device", default="cuda", help="cpu : vérifier le chemin réel sans carte (très lent)")
    parser.add_argument("--simulate", action="store_true", help="sans GPU ni modèle (CI)")
    args = parser.parse_args(argv)
    for sub in ("cases", "logs"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)

    meta = {"date": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "simulate": args.simulate,
            "gpu": {} if args.simulate else gpu_info(), "stage": args.only, "device": args.device}
    print(json.dumps(meta, indent=2, ensure_ascii=False), flush=True)
    if not _cuda_ok(args.simulate, args.device):
        print("ERREUR : PyTorch ne voit aucune carte CUDA (vérifie --gpus all et le pilote NVIDIA).", file=sys.stderr)
        return 2

    common = ["--cache", str(args.cache), "--device", args.device] + (["--simulate"] if args.simulate else [])
    start = time.perf_counter()
    for case_id in STAGES[args.only]:
        case = next(c for c in ALL_CASES if c["id"] == case_id)
        run_case(args.out, case_id, common, min(args.timeout, case.get("timeout", args.timeout)))
    meta["elapsed_s"] = time.perf_counter() - start

    report = ident_report.build(args.out, meta)
    print("\nVoix utilisables :", [m["id"] for m in report["voices"] if ident_report.voice_usable(m)])
    print("ComfyUI :", json.dumps(report["comfy_verdict"], ensure_ascii=False))
    print(f"Rapport : {args.out / 'rapport-identite.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
