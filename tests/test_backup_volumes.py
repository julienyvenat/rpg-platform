"""backup.sh archive les volumes pendant que la pile tourne (YVE-493).

Échec d'origine (passage YVE-492) : `tar: ./gm-agents.sqlite: file changed as we read it`, code 1 : rpg-gm-agents écrivait
dans sa base SQLite pendant l'archive de `gm_agents_data`, la sauvegarde était supprimée. Les services qui ont le volume
monté sont figés (`docker pause`) le temps de son archive, puis relancés, y compris quand l'archive échoue.

`docker` est une fonction : son `tar` échoue comme en préprod si un service démarré qui écrit dans le volume n'est pas figé ;
`age` factice : le « chiffré » est le flux lui-même."""
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
RECIPIENT = 'age1' + 'q' * 58

FAKE_DOCKER = '''() { echo "$*" >> "$STATE/docker.log"; case "$1" in
  info) return 0 ;;
  ps) case "$*" in *service=rpg-postgres*) echo pg ;; *volume=rpgplat_gm_agents_data*) printf 'gm1\\ngm2\\n' ;; esac ;;
  inspect) echo image ;;
  volume) return 0 ;;
  exec) echo dump ;;
  pause) shift; for c in "$@"; do touch "$STATE/paused-$c"; done ;;
  unpause) shift; for c in "$@"; do rm -f "$STATE/paused-$c"; done ;;
  run) case "$*" in *rpgplat_gm_agents_data:*)
         [ -z "${FAIL_TAR:-}" ] || { echo "tar: erreur de lecture" >&2; return 2; }
         [ -e "$STATE/paused-gm1" ] && [ -e "$STATE/paused-gm2" ] || {
           echo "tar: ./gm-agents.sqlite: file changed as we read it" >&2; return 1; } ;; esac
       echo archive ;;
  *) echo "docker inattendu : $*" >&2; return 1 ;;
esac; }'''


def backup(tmp_path, **extra):
    state = tmp_path / 'state'
    state.mkdir()
    age = tmp_path / 'age'
    age.write_text('#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done\ncat > "$out"\n')
    age.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != 'BASH_ENV'}  # BASH_ENV du runner réécrit PATH
    env.update({'AGE_BIN': str(age), 'RPG_SG': '1', 'RPG_PLATFORM_ROOT': str(tmp_path), 'STATE': str(state),
                'BACKUP_AGE_RECIPIENT': RECIPIENT, 'BACKUP_AGE_RECIPIENTS_FILE': '', 'BASH_FUNC_docker%%': FAKE_DOCKER,
                **extra})
    dest = tmp_path / 'backup'
    result = subprocess.run([ROOT / 'scripts/backup.sh', dest], capture_output=True, text=True, env=env)
    return result, dest, state


def test_volume_written_during_backup_is_archived_with_its_writers_paused(tmp_path):
    result, dest, state = backup(tmp_path)
    assert result.returncode == 0, result.stderr
    assert (dest / 'volumes/gm_agents_data.tar.age').read_text() == 'archive\n'
    log = (state / 'docker.log').read_text().splitlines()
    tar = next(i for i, line in enumerate(log) if line.startswith('run ') and 'rpgplat_gm_agents_data:' in line)
    assert log[tar - 1] == 'pause gm1 gm2'
    assert log[tar + 1] == 'unpause gm1 gm2'
    assert [line for line in log if line.startswith(('pause', 'unpause'))] == ['pause gm1 gm2', 'unpause gm1 gm2']
    assert not list(state.glob('paused-*'))


def test_failed_archive_still_resumes_the_paused_services(tmp_path):
    result, dest, state = backup(tmp_path, FAIL_TAR='1')
    assert result.returncode != 0
    assert 'sauvegarde partielle supprimée' in result.stderr
    assert not dest.exists()
    assert not list(state.glob('paused-*'))
