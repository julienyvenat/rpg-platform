"""Orchestrateur du banc musique : licences, génération (ACE-Step 1.5 puis Flash), cohabitation, chant, rapport.

ACE-Step 1.5 et ACE Music v1 Flash n'ont pas les mêmes dépendances : chacun a son image, et `run-music.ps1` enchaîne
`--only ace` (image musique), `--only flash` (image Flash) puis `--only intelligibilite` (image musique). Le rapport est
reconstruit à la fin de chaque étape à partir de tous les cas déjà mesurés.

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
from importlib import metadata
from pathlib import Path

from . import music_config as mc
from . import music_report
from .vram import gpu_info

STAGES = {"ace": ["licences", *[c["id"] for c in mc.ACE_CASES], mc.COHAB_CASE["id"]],
          "flash": [c["id"] for c in mc.FLASH_CASES], "intelligibilite": ["intelligibilite"]}
STAGES["all"] = STAGES["ace"] + STAGES["flash"] + STAGES["intelligibilite"]


def _versions() -> dict:
    out = {}
    for package, key in (("torch", "torch"), ("transformers", "transformers"), ("ace-step", "ace_step"),
                         ("acemusic", "acemusic"), ("faster-whisper", "faster_whisper")):
        try:
            out[key] = metadata.version(package)
        except metadata.PackageNotFoundError:
            out[key] = None
    return out


def _cuda_ok(simulate: bool, device: str) -> bool:
    if simulate or device == "cpu":
        return True
    try:
        import torch

        return torch.cuda.is_available()
    except Exception:  # noqa: BLE001
        return False


def _record_failure(out: Path, case_id: str, status: str, detail: str) -> None:
    """Consigne l'échec ; un résultat partiel (morceaux déjà mesurés) est gardé, seul son statut change."""
    path = out / "cases" / f"{case_id}.json"
    if path.exists():
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("status") != "partial":
            return
    else:
        case = next((c for c in [*mc.GEN_CASES, mc.COHAB_CASE] if c["id"] == case_id), {"id": case_id})
        kind = "gen" if case in mc.GEN_CASES else "cohab" if case_id == mc.COHAB_CASE["id"] else case_id
        result = {"id": case_id, "kind": kind, "case": case}
    result.update({"status": status, "error": detail})
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


def run_case(out: Path, case_id: str, extra: list[str], timeout: int) -> dict:
    log_path = out / "logs" / f"{case_id}.log"
    (out / "cases" / f"{case_id}.json").unlink(missing_ok=True)  # jamais le résultat d'un lancement précédent
    print(f"\n=== {case_id} ===", flush=True)
    start = time.perf_counter()
    with log_path.open("w", encoding="utf-8") as log:
        # Groupe de processus à part : au dépassement, les sous-processus (acemusic.generate) meurent aussi.
        proc = subprocess.Popen([sys.executable, "-m", "gpubench.music_case", "--case", case_id, "--out", str(out),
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


def cohab_music_case(out: Path) -> str:
    """Cas ACE-Step que le choix retiendrait ; à défaut, le cas avec déchargement CPU (le plus économe)."""
    gen = [music_report.gen_metrics(json.loads((out / "cases" / f"{c['id']}.json").read_text(encoding="utf-8")))
           for c in mc.ACE_CASES if (out / "cases" / f"{c['id']}.json").exists()]
    return music_report.choose(gen)["model"] or mc.ACE_CASES[1]["id"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Banc musique GTX 1080 : modèle, licence, boucles, chant, mémoire")
    parser.add_argument("--out", type=Path, default=Path("/resultats"))
    parser.add_argument("--cache", type=Path, default=Path("/cache/musique"))
    parser.add_argument("--only", choices=list(STAGES), default="all")
    parser.add_argument("--timeout", type=int, default=3 * 3600, help="secondes maximum par cas")
    parser.add_argument("--device", default="cuda", help="cpu : vérifier le chemin réel sans carte (très lent)")
    parser.add_argument("--simulate", action="store_true", help="sans GPU ni modèle (CI)")
    args = parser.parse_args(argv)
    for sub in ("cases", "logs"):
        (args.out / sub).mkdir(parents=True, exist_ok=True)

    meta = {"date": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "simulate": args.simulate,
            "gpu": {} if args.simulate else gpu_info(), **_versions(), "stage": args.only, "device": args.device}
    print(json.dumps(meta, indent=2, ensure_ascii=False), flush=True)
    if not _cuda_ok(args.simulate, args.device):
        print("ERREUR : PyTorch ne voit aucune carte CUDA (vérifie --gpus all et le pilote NVIDIA).", file=sys.stderr)
        return 2

    common = ["--cache", str(args.cache), "--device", args.device] + (["--simulate"] if args.simulate else [])
    start = time.perf_counter()
    for case_id in STAGES[args.only]:
        extra = list(common)
        if case_id == mc.COHAB_CASE["id"]:
            extra += ["--music-case", cohab_music_case(args.out)]
        run_case(args.out, case_id, extra, args.timeout)
    meta["elapsed_s"] = time.perf_counter() - start

    report = music_report.build(args.out, meta)
    print("\nChoix proposé :", json.dumps({k: v for k, v in report["choice"].items() if k != "singing_by_case"},
                                         ensure_ascii=False))
    print(f"Rapport : {args.out / 'rapport-musique.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
