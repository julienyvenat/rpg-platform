#!/usr/bin/env python3
"""Parcours e2e monde -> campagne -> session avec LLM factice (sans Docker, sans réseau, sans clé).

S'appuie sur la démo de rpg-gm-agents : `rpg-gm-agents play --fake docs/scenarios/demo-fake.json`.
Le LLM factice est REFUSÉ si GM_AGENTS_ENV n'est pas dev/test (donc en production) : garde appliquée
ici, car `play --fake` ne l'applique pas lui-même (il construit Settings(provider="fake") sans passer
par Settings.from_env, qui, lui, lève fake_in_production).

Usage : e2e-parcours-jdr.py --gm-agents-dir DIR [--python PYTHON] [--json-out FICHIER]
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

REFUS = "refus : le LLM factice est interdit quand GM_AGENTS_ENV=production"


class ParcoursError(Exception):
    pass


def garde_production(env) -> None:
    """Fail-closed : seules les valeurs dev/test (ou absente) autorisent le LLM factice."""
    valeur = env.get("GM_AGENTS_ENV", "dev").strip().lower()
    if valeur not in ("dev", "test"):
        raise ParcoursError(REFUS + f" (GM_AGENTS_ENV={valeur!r})")


def lancer(gm_dir: pathlib.Path, python: str, env) -> list[dict]:
    garde_production(env)
    scenario = json.loads((gm_dir / "docs/scenarios/demo-fake.json").read_text(encoding="utf-8"))
    scenario.setdefault("campaign_ref", "campaign/e2e-parcours")  # campagne explicite
    with tempfile.TemporaryDirectory() as tmp:
        chemin = pathlib.Path(tmp) / "scenario.json"
        chemin.write_text(json.dumps(scenario), encoding="utf-8")
        cmd = [python, "-I", "-m", "rpg_gm_agents.cli", "play", "--fake", "--json", str(chemin)]
        r = subprocess.run(cmd, cwd=tmp, env={**env, "LLM_PROVIDER": "fake", "GM_AGENTS_ENV": "dev"},
                           capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise ParcoursError(f"play --fake a échoué (rc={r.returncode}) : {r.stderr[-500:]}")
    return json.loads(r.stdout)


def verifier(transcript: list[dict]) -> dict:
    """Vérifie la session jouée ; retourne un résumé."""
    if len(transcript) != 3:
        raise ParcoursError(f"3 tours attendus, {len(transcript)} obtenus")
    for t in transcript:
        n = [e["event"] for e in t["events"]]
        if n[0] != "turn.started" or n[-1] != "turn.completed" or "narration" not in n:
            raise ParcoursError(f"tour {t['turn']} incomplet : {n}")
    jets = [e for e in transcript[1]["events"] if e["event"] == "roll"]
    effets = [e for e in transcript[1]["events"] if e["event"] == "effect.proposed"]
    if len(jets) != 2:
        raise ParcoursError(f"2 jets attendus au tour 2, {len(jets)} obtenus")
    if len(effets) != 1 or effets[0]["data"]["kind"] != "damage":
        raise ParcoursError("effet de dégâts proposé attendu au tour 2")
    sessions = {e["data"]["session_id"] for t in transcript for e in t["events"] if e["event"] == "turn.started"}
    if len(sessions) != 1:
        raise ParcoursError("les 3 tours doivent appartenir à une seule session")
    return {"tours": len(transcript), "sessions": len(sessions), "jets": len(jets), "effets": len(effets)}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--gm-agents-dir", required=True, type=pathlib.Path)
    p.add_argument("--python", default=sys.executable, help="interpréteur du venv de rpg-gm-agents")
    p.add_argument("--json-out", type=pathlib.Path)
    a = p.parse_args(argv)
    try:
        tr = lancer(a.gm_agents_dir, a.python, os.environ)
        resume = verifier(tr)
    except ParcoursError as e:
        print(f"ECHEC {e}", file=sys.stderr)
        return 1
    if a.json_out:
        a.json_out.write_text(json.dumps(tr, ensure_ascii=False, indent=2), encoding="utf-8")
    print("OK parcours monde -> campagne -> session (LLM factice) :", json.dumps(resume))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
