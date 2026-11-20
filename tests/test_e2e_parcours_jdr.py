"""E2E monde -> campagne -> session avec LLM factice (sans Docker ni réseau).

Variables : RPG_GM_AGENTS_DIR (clone de rpg-gm-agents) et RPG_GM_AGENTS_PYTHON (python de son venv).
Sans elles, les tests qui lancent la démo sont ignorés avec la raison ; les tests de garde tournent toujours.
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "e2e-parcours-jdr.py"
spec = importlib.util.spec_from_file_location("e2e_parcours_jdr", SCRIPT)
e2e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e2e)

GM_DIR = os.environ.get("RPG_GM_AGENTS_DIR")
GM_PY = os.environ.get("RPG_GM_AGENTS_PYTHON")
needs_gm = pytest.mark.skipif(not (GM_DIR and GM_PY),
                              reason="RPG_GM_AGENTS_DIR et RPG_GM_AGENTS_PYTHON non définis (clone + venv de rpg-gm-agents)")


@pytest.mark.parametrize("valeur", ["production", "PRODUCTION", " production ", "prod", "staging", ""])
def test_garde_refuse_hors_dev(valeur):
    with pytest.raises(e2e.ParcoursError, match="interdit"):
        e2e.garde_production({"GM_AGENTS_ENV": valeur})


@pytest.mark.parametrize("env", [{}, {"GM_AGENTS_ENV": "dev"}, {"GM_AGENTS_ENV": "test"}])
def test_garde_accepte_dev(env):
    e2e.garde_production(env)


def test_cli_refuse_en_production():
    env = {**os.environ, "GM_AGENTS_ENV": "production"}
    r = subprocess.run([sys.executable, str(SCRIPT), "--gm-agents-dir", "/inexistant"],
                       env=env, capture_output=True, text=True)
    assert r.returncode == 1
    assert "interdit" in r.stderr


@needs_gm
def test_gm_agents_refuse_fake_en_production():
    """Contrôle côté rpg-gm-agents : Settings.from_env refuse fake en production."""
    code = ("from rpg_gm_agents.config import Settings\n"
            "try:\n Settings.from_env()\nexcept Exception as e:\n print(getattr(e,'reason',None))\n")
    r = subprocess.run([GM_PY, "-I", "-c", code], capture_output=True, text=True,
                       env={**os.environ, "GM_AGENTS_ENV": "production", "LLM_PROVIDER": "fake"})
    assert r.stdout.strip() == "fake_in_production", r.stderr[-300:]


@needs_gm
def test_parcours_monde_campagne_session_fake():
    tr = e2e.lancer(pathlib.Path(GM_DIR), GM_PY, {**os.environ, "GM_AGENTS_ENV": "dev"})
    resume = e2e.verifier(tr)
    assert resume == {"tours": 3, "sessions": 1, "jets": 2, "effets": 1}
    narrations = [e["data"]["text"] for t in tr for e in t["events"] if e["event"] == "narration"]
    assert any("tavernier" in n for n in narrations)
    assert json.dumps(tr)  # sérialisable


@needs_gm
def test_parcours_refuse_en_production_meme_avec_gm_agents():
    with pytest.raises(e2e.ParcoursError):
        e2e.lancer(pathlib.Path(GM_DIR), GM_PY, {**os.environ, "GM_AGENTS_ENV": "production"})
