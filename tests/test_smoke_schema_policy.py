"""Exercise the real smoke one-shot branch with Docker replaced by inert shell functions."""
import os
from pathlib import Path
import subprocess

import pytest

ROOT = Path(__file__).parents[1]
SOURCE = (ROOT / 'scripts/smoke-test.sh').read_text()
BRANCH = 'for s in hub-init codex-migrate; do' + SOURCE.split(
    'for s in hub-init codex-migrate; do', 1)[1].split('\ndone\n', 1)[0] + '\ndone\n'
HARNESS = r'''
FAILS=0
pass() { printf 'PASS %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1"; FAILS=$((FAILS+1)); }
cid() {
  case "$1" in
    rpg-hub-init|rpg-codex-migrate) [ "$PRESENT" = 1 ] && printf oneshot ;;
    *) printf running-app ;;
  esac
}
docker_run() {
  case "$1" in
    inspect) printf '%s' "$STATE" ;;
    exec) printf '%s\n' "$*" >> "$CALLS"; return "$SCHEMA_RESULT" ;;
    *) return 99 ;;
  esac
}
'''


@pytest.mark.parametrize('present,state,result,passes,failures,checks', [
    ('0', '', '0', 2, 0, 2),
    ('0', '', '1', 0, 2, 2),
    ('1', 'exited/1', '0', 0, 2, 0),
    ('1', 'running/0', '0', 0, 2, 0),
    ('1', 'exited/0', '1', 2, 0, 0),
])
def test_missing_history_uses_readonly_check_but_real_failure_stays_failed(
        tmp_path, present, state, result, passes, failures, checks):
    calls = tmp_path / 'calls'
    env = {**os.environ, 'ROOT': str(ROOT), 'SCRIPTS': str(ROOT / 'scripts'), 'PRESENT': present, 'STATE': state,
           'SCHEMA_RESULT': result, 'CALLS': str(calls)}
    completed = subprocess.run(['bash'], input=HARNESS + BRANCH, env=env,
                               capture_output=True, text=True, timeout=10)
    assert completed.returncode == 0
    assert completed.stdout.count('PASS ') == passes
    assert completed.stdout.count('FAIL ') == failures
    commands = calls.read_text().splitlines() if calls.exists() else []
    assert len(commands) == checks
    assert all(command.startswith('exec -i running-app python - ') for command in commands)
    assert not any(word in '\n'.join(commands) for word in ('migrate', 'db-upgrade', 'create_app'))


def test_smoke_waits_a_bounded_time_for_traefik_routes_before_judging():
    """Passage YVE-223 : 404 transitoires juste après le redémarrage, Traefik n'ayant pas encore publié les routes."""
    section = SOURCE.split('== 2. Routage Traefik')[1].split('== 3.')[0]
    assert 'ROUTE_WAIT="${SMOKE_ROUTE_WAIT:-90}"' in section
    assert '404|000|502|503|504) ok=0 ;;' in section and '[ "$waited" -lt "$ROUTE_WAIT" ]' in section
    assert 'SETTLE="${SMOKE_ROUTE_SETTLE:-20}"' in section
