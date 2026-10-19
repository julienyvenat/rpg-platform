"""Tests of the local dev issuer (scripts/dev-identity.py).

The identity reference tests (signature, claims, headers, JWKS...) moved to rpg-kit
(rpg-kit/tests/test_identity.py, 2026-10-16 decision: shared library). The script imports
``rpg_kit.identity``: run these tests with a Python where rpg-kit is installed, e.g.
``rpg-kit/.venv/bin/python -m pytest tests``. ``permits`` is per-service policy, tested in each service.
"""
from __future__ import annotations

import json
from pathlib import Path
import stat
import subprocess
import sys

from rpg_kit import identity

ROOT = Path(__file__).resolve().parents[1]


def run_script(directory, *args):
    return subprocess.run([sys.executable, str(ROOT/"scripts/dev-identity.py"),
                           "--directory", str(directory), *args], text=True, capture_output=True)


def test_dev_issuer_round_trip_and_exclusive_files(tmp_path):
    directory = tmp_path / "identity"
    result = run_script(directory, "init")
    assert result.returncode == 0, result.stderr
    key = directory / "private.pem"
    before = key.read_bytes()
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    token_file = directory / "user.token"
    result = run_script(directory, "issue", "--subject", "user/alice", "--audience", "rpg-characters",
                        "--scope", "characters:read", "--campaign", "campaign/demo=player",
                        "--output", str(token_file))
    assert result.returncode == 0, result.stderr
    token = token_file.read_text().strip()
    assert token not in result.stdout + result.stderr
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    verified = identity.verify_token(token, json.loads((directory/"jwks.json").read_text()),
                                    issuer="urn:rpg:dev:local", audience="rpg-characters", development=True)
    assert verified["campaigns"] == {"campaign/demo":"player"}
    assert run_script(directory, "init").returncode != 0
    assert key.read_bytes() == before
    assert run_script(directory, "issue", "--subject", "user/alice", "--audience", "rpg-characters",
                      "--output", str(token_file)).returncode != 0
    assert token_file.read_text().strip() == token


def test_dev_issuer_rejects_shared_directory_and_invalid_grant(tmp_path):
    directory = tmp_path / "identity"
    directory.mkdir(mode=0o755)
    assert run_script(directory, "init").returncode != 0
    directory.chmod(0o700)
    assert run_script(directory, "init").returncode == 0
    for extra in (("--ttl", "901"), ("--scope", "media:generate"),
                  ("--campaign", "campaign/demo=admin")):
        output = directory / "bad.token"
        assert run_script(directory, "issue", "--subject", "user/alice", "--audience", "rpg-characters",
                          "--output", str(output), *extra).returncode != 0
        assert not output.exists()
