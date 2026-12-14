"""E2E « Lancer une partie » (lot 3) : univers -> partie avec MJ IA factice -> un joueur rejoint -> 3 tours.

Lance les vrais services (hub, rules, codex, characters, table, gm-agents) en processus locaux. Variables :
RPG_SERVICES_ROOT (dossier contenant les clones rpg-*, chacun avec son .venv). Sans eux, le parcours est ignoré
avec la raison ; les tests de garde tournent toujours.
"""
import importlib.util
import os
import pathlib
import subprocess
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "e2e-lancer-partie.py"
spec = importlib.util.spec_from_file_location("e2e_lancer_partie", SCRIPT)
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)

MISSING = e2e.missing_reason()


@pytest.mark.parametrize("valeur", ["production", " PRODUCTION ", "staging", ""])
def test_garde_refuse_hors_dev(valeur):
    with pytest.raises(e2e.ParcoursError, match="interdit"):
        e2e.garde_production({"GM_AGENTS_ENV": valeur})


def test_cli_refuse_en_production():
    r = subprocess.run([sys.executable, str(SCRIPT)], env={**os.environ, "GM_AGENTS_ENV": "production"},
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 1 and "interdit" in r.stderr


def test_services_introuvables_expliques(tmp_path):
    assert "rpg-hub" in e2e.missing_reason({"RPG_SERVICES_ROOT": str(tmp_path)})


@pytest.mark.skipif(MISSING is not None, reason=MISSING or "")
def test_lancer_partie_rejoindre_trois_tours(tmp_path):
    out = tmp_path / "resume.json"
    r = subprocess.run([sys.executable, str(SCRIPT), "--json-out", str(out)], capture_output=True, text=True,
                       timeout=600, env={**os.environ, "GM_AGENTS_ENV": "dev"})
    assert r.returncode == 0, r.stderr[-3000:]
    import json
    resume = json.loads(out.read_text(encoding="utf-8"))
    assert resume["tours"] == 3 and resume["narrations"] == 3
    assert [statut for _, statut, _ in resume["joueurs"]] == ["ready"]
    assert len(resume["code_tele"]) == 4
