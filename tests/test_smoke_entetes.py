"""Contrôle 10 du smoke (en-têtes de sécurité), avec curl remplacé par une suite de réponses scriptées."""
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).parents[1]
SOURCE = (ROOT / 'scripts/smoke-test.sh').read_text()
BLOCK = 'echo "== 10.' + SOURCE.split('echo "== 10.', 1)[1].split('\nif [ "$LOCAL" = 1 ]; then', 1)[0]
HARNESS = r'''
set -uo pipefail
FAILS=0
pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; FAILS=$((FAILS+1)); }
sleep() { :; }
hdrs() {  # rejoue RESPONSES (séparées par « | »), la dernière indéfiniment ; appelée dans $(…), compte dans COUNT
  local all r n=0
  [ -f "$COUNT" ] && read -r n < "$COUNT"
  IFS='|' read -ra all <<< "$RESPONSES"
  r="${all[$(( n < ${#all[@]} ? n : ${#all[@]} - 1 ))]}"
  n=$((n + 1)); printf '%s\n' "$n" > "$COUNT"
  printf '%b' "$r"
}
APPS="rules"
'''
FULL = ('http/2 200\\ncontent-type: application/json\\nreferrer-policy: strict-origin-when-cross-origin\\n'
        'strict-transport-security: max-age=31536000; includesubdomains\\nx-content-type-options: nosniff\\n'
        'x-frame-options: deny\\n')
# Réponse du passage YVE-322 : HSTS, X-Frame-Options et Referrer-Policy, mais pas nosniff.
PARTIAL = FULL.replace('x-content-type-options: nosniff\\n', '').replace('200', '404')


def run(tmp_path, responses):
    count = tmp_path / 'count'
    out = subprocess.run(['bash', '-c', HARNESS + BLOCK + 'echo "FAILS=$FAILS"'], capture_output=True, text=True,
                         env={'PATH': '/usr/bin:/bin', 'RESPONSES': '|'.join(responses), 'COUNT': str(count)},
                         timeout=10, check=True)
    return out.stdout, int(count.read_text())


@pytest.mark.parametrize('responses,calls', [
    ([FULL], 1),
    # YVE-356 : juste après deployer, une réponse transitoire sans nosniff, puis la route du service.
    ([PARTIAL, FULL], 2),
    ([PARTIAL, PARTIAL, PARTIAL, FULL], 4),
])
def test_entetes_presents_apres_une_reponse_transitoire(tmp_path, responses, calls):
    out, n = run(tmp_path, responses)
    assert 'FAILS=0' in out and 'PASS rules : HSTS, nosniff' in out, out
    assert n == calls
    assert ('NOTE  rules : en-têtes complets à l\'essai n° %d' % calls in out) == (calls > 1), out


@pytest.mark.parametrize('response,missing', [(PARTIAL, 'nosniff'), ('\\n', 'HSTS nosniff frame-deny referrer-policy')])
def test_absence_durable_reste_un_echec_avec_le_statut(tmp_path, response, missing):
    """Une absence qui dure n'est pas masquée : échec après 5 essais, avec le statut de la dernière réponse."""
    out, n = run(tmp_path, [response])
    assert 'FAILS=1' in out, out
    assert f'FAIL rules : en-têtes manquants : {missing}' in out
    assert ('http/2 404' if response == PARTIAL else 'aucune réponse') in out
    assert n == 5
    if response == PARTIAL:
        assert 'reçus : content-type referrer-policy strict-transport-security x-frame-options' in out, out
    else:
        assert 'reçus : aucun' in out, out
