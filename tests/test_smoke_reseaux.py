"""Contrôle 9 du smoke (réseaux des services), avec Docker remplacé par des fonctions shell inertes."""
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).parents[1]
SOURCE = (ROOT / 'scripts/smoke-test.sh').read_text()
BLOCK = 'echo "== 9.' + SOURCE.split('echo "== 9.', 1)[1].split('echo "== 10.', 1)[0]
HARNESS = r'''
FAILS=0
pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; FAILS=$((FAILS+1)); }
env_value() { :; }
cid() { printf '%s' "$1"; }
docker_run() {
  case "$1 $2" in
    "network inspect") [ -n "$SANTE_INTERNAL" ] && printf '%s\n' "$SANTE_INTERNAL" || return 1 ;;
    "inspect -f") printf '%s' "$NETS" ;;
    *) return 99 ;;
  esac
}
APPS="hub table"
PROJECT=rpgplat-preprod
TRAEFIK_NETWORK=proxy-rpg-preprod
'''


def run(nets, sante_internal):
    out = subprocess.run(['bash', '-c', HARNESS + BLOCK + 'echo "FAILS=$FAILS"'], capture_output=True, text=True,
                         env={'PATH': '/usr/bin:/bin', 'NETS': nets, 'SANTE_INTERNAL': sante_internal}, check=True)
    return out.stdout


@pytest.mark.parametrize('nets,internal,fails', [
    ('proxy-rpg-preprod rpgplat-preprod_db ', 'true', 0),
    # Réseau interne de la page santé (YVE-289 : refusé à tort par le smoke de deployer).
    ('proxy-rpg-preprod rpgplat-preprod_db rpgplat-preprod_sante ', 'true', 0),
    ('proxy-rpg-preprod rpgplat-preprod_sante ', 'true', 0),
    # Un réseau sante non interne, ou absent, reste refusé.
    ('proxy-rpg-preprod rpgplat-preprod_sante ', 'false', 2),
    ('proxy-rpg-preprod rpgplat-preprod_sante ', '', 2),
    ('proxy-rpg-preprod net-multimedia ', 'true', 2),
    ('proxy-rpg-preprod autre_sante ', 'true', 2),
])
def test_reseaux_admis(nets, internal, fails):
    out = run(nets, internal)
    assert f'FAILS={fails}' in out, out
    if fails:
        assert 'réseau(x) non autorisé(s)' in out
