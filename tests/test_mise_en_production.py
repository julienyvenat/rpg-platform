"""Mise en production et retour arrière en une commande (CDC « Documentation de mise en préprod et en production », lot 2).

`scripts/platform.sh deploy` et `rollback` sont lancés pour de vrai sur des dépôts git jetables (un par service) ; Docker,
la sauvegarde, la restauration et le contrôle de santé sont remplacés par des faux qui notent leurs appels. Aucun conteneur.
"""
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).parents[1]
SERVICES = ['rpg-rules', 'rpg-media', 'rpg-characters', 'rpg-codex', 'rpg-gm-agents', 'rpg-hub', 'rpg-table']
RECIPIENT = 'age1' + 'q' * 58
APPS = 'rpg-table rpg-gm-agents-identities rpg-gm-agents-prepare rpg-gm-agents rpg-characters rpg-codex rpg-media rpg-hub rpg-rules'

# Faux scripts : ils notent leur appel dans $FAKE_LOG ; la fausse sauvegarde écrit un MANIFEST avec les versions que
# verrait le vrai backup.sh au moment de l'appel.
FAKE_BACKUP = '''#!/usr/bin/env bash
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
echo "backup $*" >> "$FAKE_LOG"
[ "${FAKE_BACKUP_RC:-0}" = 0 ] || exit "$FAKE_BACKUP_RC"
mkdir -p "$1/db"
{ echo "projet=$RPG_PROJECT"; echo "version_rpg-platform=$(git -C "$ROOT" rev-parse HEAD)"
  for s in rpg-rules rpg-media rpg-characters rpg-codex rpg-gm-agents rpg-hub rpg-table; do
    echo "version_$s=$(git -C "$ROOT/$s" rev-parse HEAD)"; done; } > "$1/MANIFEST"
'''
FAKE_RESTORE = '#!/usr/bin/env bash\necho "restore $*" >> "$FAKE_LOG"\nexit "${FAKE_RESTORE_RC:-0}"\n'
# `docker compose config --services` : les services du compose.yaml en place, sans noter l'appel (lecture seule).
FAKE_SERVICES = (r"""case "$*" in *" config --services") sed -nE '/^services:/,/^[a-z]+:$/ s/^  ([a-z-]+):$/\1/p' compose.yaml; return 0 ;; esac; """)
FAKE_SMOKE = '#!/usr/bin/env bash\necho "smoke $RPG_PROJECT" >> "$FAKE_LOG"\nexit "${FAKE_SMOKE_RC:-0}"\n'


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(repo, message):
    git(repo, 'add', '-A')
    git(repo, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-qm', message)
    return git(repo, 'rev-parse', 'HEAD')


@pytest.fixture
def platform(tmp_path):
    """rpg-platform et ses sept services en dépôts git, chacun avec une version 1 (déployée) et une version 2."""
    root = tmp_path / 'prod'
    root.mkdir()
    for name in ('compose.yaml', '.env.example', '.gitignore'):
        shutil.copy(ROOT / name, root / name)
    shutil.copytree(ROOT / 'scripts', root / 'scripts', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(ROOT / 'docs', root / 'docs')
    for name, body in (('backup.sh', FAKE_BACKUP), ('restore.sh', FAKE_RESTORE), ('smoke-test.sh', FAKE_SMOKE)):
        (root / 'scripts' / name).write_text(body)
    (root / '.env').write_text(f'PLATFORM_DOMAIN=jdr.yvenat.eu\nBACKUP_AGE_RECIPIENT={RECIPIENT}\n'
                               'LLM_PROVIDER=none\nGM_AGENTS_FREE_ONLY=false\n')  # aucun fournisseur de la plateforme
    git(root, 'init', '-q')
    versions = {'rpg-platform': [commit(root, 'v1')]}
    for service in SERVICES:
        (root / service).mkdir()
        git(root / service, 'init', '-q')
        (root / service / 'VERSION').write_text('1\n')
        versions[service] = [commit(root / service, 'v1')]
        (root / service / 'VERSION').write_text('2\n')
        versions[service].append(commit(root / service, 'v2'))
        git(root / service, 'checkout', '-q', versions[service][0])
    (root / 'docs/deploiement/NOUVEAU.md').write_text('version 2 de rpg-platform\n')
    versions['rpg-platform'].append(commit(root, 'v2'))
    git(root, 'checkout', '-q', versions['rpg-platform'][0])
    return root, versions


def run(root, *args, env=None):
    log = root.parent / 'appels.log'
    environ = {key: value for key, value in os.environ.items() if not key.startswith(('RPG_', 'COMPOSE_', 'PLATFORM_'))}
    environ.update({'FAKE_LOG': str(log), 'BASH_FUNC_docker%%': f'() {{ {FAKE_SERVICES}echo "docker $*" >> {log}; return 0; }}'})
    environ.update(env or {})
    result = subprocess.run([str(root / 'scripts/platform.sh'), *args], cwd=root, env=environ, stdin=subprocess.DEVNULL,
                            capture_output=True, text=True, timeout=120)
    calls = log.read_text().splitlines() if log.exists() else []
    return result, [call for call in calls if call != 'docker info']


def heads(root):
    return {'rpg-platform': git(root, 'rev-parse', 'HEAD'),
            **{service: git(root / service, 'rev-parse', 'HEAD') for service in SERVICES}}


def backup_folder(calls):
    return Path(next(call for call in calls if call.startswith('backup ')).split()[1])


# ------------------------------------------------------------------------------------------------ mise en production
def test_deploy_backs_up_first_then_updates_services_in_order_and_checks_health(platform):
    root, versions = platform
    result, calls = run(root, 'deploy', '--yes', f'rpg-hub={versions["rpg-hub"][1]}',
                        f'rpg-table={versions["rpg-table"][1][:12]}')
    assert result.returncode == 0, result.stderr
    assert calls[0].endswith(f' stop {APPS}') and calls[1].startswith('backup ')  # sauvegarde à froid, avant tout
    manifest = (backup_folder(calls) / 'MANIFEST').read_text()
    assert f'version_rpg-hub={versions["rpg-hub"][0]}' in manifest  # la version d'avant, pas la nouvelle
    compose = [call.split(' -f compose.yaml ', 1)[1] for call in calls if call.startswith('docker compose')]
    assert compose == [f'stop {APPS}', 'build', 'run --rm --no-deps rpg-hub-init', 'up -d --wait --wait-timeout 300 --no-deps rpg-hub',
                       'run --rm --no-deps rpg-codex-migrate', 'up -d --wait --wait-timeout 300 --no-deps rpg-codex',
                       'up -d --wait --wait-timeout 300 --no-deps rpg-rules rpg-media rpg-characters',
                       'up -d --wait --wait-timeout 300 --no-deps rpg-table',
                       'up -d --wait --wait-timeout 300 --no-deps rpg-gm-agents',
                       'up -d --wait --wait-timeout 300']
    assert calls[-1] == 'smoke rpgplat'
    after = heads(root)
    assert after['rpg-hub'] == versions['rpg-hub'][1] and after['rpg-table'] == versions['rpg-table'][1]
    assert after['rpg-codex'] == versions['rpg-codex'][0]
    assert f'scripts/platform.sh rollback {backup_folder(calls)}' in result.stdout


def test_deploy_of_rpg_platform_continues_with_the_new_scripts_after_the_backup(platform):
    root, versions = platform
    result, calls = run(root, 'deploy', '--yes', f'rpg-platform={versions["rpg-platform"][1]}',
                        f'rpg-codex={versions["rpg-codex"][1]}')
    assert result.returncode == 0, result.stderr
    manifest = (backup_folder(calls) / 'MANIFEST').read_text()
    assert f'version_rpg-platform={versions["rpg-platform"][0]}' in manifest
    assert heads(root)['rpg-platform'] == versions['rpg-platform'][1]
    assert (root / 'docs/deploiement/NOUVEAU.md').exists()
    assert heads(root)['rpg-codex'] == versions['rpg-codex'][1]
    assert calls[-1] == 'smoke rpgplat'


@pytest.mark.parametrize('backup_rc', ['0', '1'])
def test_deploy_of_a_version_that_adds_services_only_stops_those_already_defined(platform, backup_rc):
    """YVE-514 : la copie des scripts connaît rpg-gm-agents-identities et -prepare, le compose.yaml en place pas encore ;
    compose refuse toute la commande pour un seul service inconnu."""
    root, versions = platform
    old = (root / 'compose.yaml').read_text()
    start, end = old.index('  rpg-gm-agents-identities:\n'), old.index('  # ---------------------------------------------------------------- table')
    (root / 'compose.yaml').write_text(old[:start] + old[end:])
    before = commit(root, 'version en place, sans les deux services')
    log = root.parent / 'appels.log'
    docker = (f'() {{ {FAKE_SERVICES}echo "docker $*" >> {log}; case "$*" in *" stop "*|*" start "*) '
              'for s in $(printf "%s\n" "$@" | grep "^rpg-"); do [ "$s" = "$PROJECT" ] || grep -q "^  $s:$" compose.yaml '
              '|| { echo "no such service: $s" >&2; return 1; }; done ;; esac; return 0; }')
    result, calls = run(root, 'deploy', '--yes', f'rpg-platform={versions["rpg-platform"][1]}',
                        env={'BASH_FUNC_docker%%': docker, 'FAKE_BACKUP_RC': backup_rc})
    present = 'rpg-table rpg-gm-agents rpg-characters rpg-codex rpg-media rpg-hub rpg-rules'
    assert calls[0].endswith(f' stop {present}') and calls[1].startswith('backup '), result.stderr
    if backup_rc == '1':  # sauvegarde en échec : les mêmes services sont relancés, rien n'est mis à jour
        assert result.returncode == 1 and calls[-1].endswith(f' start {present}')
        assert heads(root)['rpg-platform'] == before
    else:
        assert result.returncode == 0, result.stderr
        assert heads(root)['rpg-platform'] == versions['rpg-platform'][1] and calls[-1] == 'smoke rpgplat'


def test_deploy_stops_nothing_when_the_services_in_place_cannot_be_read(platform):
    root, versions = platform
    before = heads(root)
    log = root.parent / 'appels.log'
    docker = f'() {{ case "$*" in *" config --services") return 15 ;; esac; echo "docker $*" >> {log}; return 0; }}'
    result, calls = run(root, 'deploy', '--yes', f'rpg-hub={versions["rpg-hub"][1]}', env={'BASH_FUNC_docker%%': docker})
    assert result.returncode == 1 and 'services du compose.yaml en place illisibles' in result.stderr
    assert calls == [] and heads(root) == before


def test_failed_health_check_stops_and_gives_the_rollback_command(platform):
    root, versions = platform
    result, calls = run(root, 'deploy', '--yes', f'rpg-hub={versions["rpg-hub"][1]}', env={'FAKE_SMOKE_RC': '1'})
    assert result.returncode == 4
    assert 'vérification de santé en échec' in result.stderr
    assert f'scripts/platform.sh rollback {backup_folder(calls)} --identity' in result.stderr


def test_any_failure_after_the_backup_keeps_its_code_and_gives_the_rollback_command(platform):
    root, versions = platform
    log = root.parent / 'appels.log'
    failing = f'() {{ {FAKE_SERVICES}echo "docker $*" >> {log}; case "$*" in *" build"*) return 17 ;; esac; return 0; }}'
    result, calls = run(root, 'deploy', '--yes', f'rpg-platform={versions["rpg-platform"][1]}',
                        f'rpg-hub={versions["rpg-hub"][1]}', env={'BASH_FUNC_docker%%': failing})
    assert result.returncode == 17
    assert f'scripts/platform.sh rollback {backup_folder(calls)} --identity' in result.stderr
    assert 'unbound variable' not in result.stderr


def test_the_internal_resume_option_cannot_skip_the_backup(platform):
    root, versions = platform
    result, calls = run(root, 'deploy', '--apres-sauvegarde', str(root), f'rpg-hub={versions["rpg-hub"][1]}')
    assert result.returncode == 1 and 'interne à deploy' in result.stderr
    assert calls == [] and heads(root)['rpg-hub'] == versions['rpg-hub'][0]


def test_deploy_refuses_a_platform_version_that_cannot_resume_after_the_backup(platform):
    root, versions = platform
    script = root / 'scripts/platform.sh'
    script.write_text(script.read_text().replace('--apres-sauvegarde', '--autre-option'))
    old = commit(root, 'rpg-platform sans deploy')
    git(root, 'checkout', '-q', versions['rpg-platform'][0])
    result, calls = run(root, 'deploy', '--yes', f'rpg-platform={old}')
    assert result.returncode == 1 and "ne connaît pas 'deploy'" in result.stderr
    assert calls == []


def test_failed_backup_restarts_the_services_and_updates_nothing(platform):
    root, versions = platform
    before = heads(root)
    result, calls = run(root, 'deploy', '--yes', f'rpg-platform={versions["rpg-platform"][1]}',
                        f'rpg-hub={versions["rpg-hub"][1]}', env={'FAKE_BACKUP_RC': '1'})
    assert result.returncode == 1 and 'sauvegarde en échec' in result.stderr
    assert calls[-1].endswith(f' start {APPS}') and heads(root) == before


@pytest.mark.parametrize('target, message', [
    ('rpg-inconnu=abcdef1', 'dépôt inconnu'),
    ('rpg-hub=0000000000000000000000000000000000000000', 'commit absent de rpg-hub'),
    ('rpg-hub=main', 'commit attendu'),
    ('rpg-hub', 'commit attendu'),
])
def test_deploy_refuses_a_bad_target_before_any_backup(platform, target, message):
    root, versions = platform
    before = heads(root)
    result, calls = run(root, 'deploy', '--yes', target)
    assert result.returncode == 1 and message in result.stderr
    assert calls == [] and heads(root) == before


def test_deploy_refuses_local_changes_before_any_backup(platform):
    root, versions = platform
    (root / 'rpg-table/VERSION').write_text('modifié\n')
    result, calls = run(root, 'deploy', '--yes', f'rpg-hub={versions["rpg-hub"][1]}')
    assert result.returncode == 1 and 'rpg-table : modifications locales' in result.stderr
    assert calls == []


def test_deploy_without_target_or_confirmation_does_nothing(platform):
    root, versions = platform
    result, calls = run(root, 'deploy')
    assert result.returncode == 1 and 'usage' in result.stderr and calls == []
    result, calls = run(root, 'deploy', f'rpg-hub={versions["rpg-hub"][1]}')  # pas de terminal, pas de --yes
    assert result.returncode == 1 and 'confirmation' in result.stderr and calls == []


def test_deploy_refuses_a_platform_version_whose_documentation_lags_behind(platform):
    """DOC-25 : la documentation de la version visée est contrôlée avant la sauvegarde, pas seulement celle en place."""
    root, versions = platform
    git(root, 'checkout', '-q', versions['rpg-platform'][1])
    with (root / '.env.example').open('a') as env:
        env.write('HUB_SMTP_PASSWORD=\n')
    lagging = commit(root, 'secret non documenté')
    git(root, 'checkout', '-q', versions['rpg-platform'][0])
    result, calls = run(root, 'deploy', '--yes', f'rpg-platform={lagging}')
    assert result.returncode == 3
    assert 'secret absent de docs/deploiement/04-secrets.md : HUB_SMTP_PASSWORD' in result.stderr
    assert calls == [] and heads(root)['rpg-platform'] == versions['rpg-platform'][0]


def test_rehearsal_shows_on_the_preprod_that_a_lagging_documentation_blocks_the_deployment(platform):
    """Lot 6 : `preprod doc-en-retard` essaie de déployer un commit jetable (version en place + secret non documenté) ;
    deploy le refuse (code 3) sans sauvegarde ni mise à jour, et le commit n'est ni extrait ni rattaché à une branche."""
    root, versions = platform
    (root / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n')
    branches = git(root, 'for-each-ref', '--format=%(refname) %(objectname)')
    result, calls = run(root, '-p', 'rpgplat-preprod', 'preprod', 'doc-en-retard')
    assert result.returncode == 0, result.stdout + result.stderr
    assert 'PASS  documentation en retard : mise en production refusée (code 3)' in result.stdout
    assert "PASS  rien n'a été sauvegardé ni mis à jour" in result.stdout
    assert 'secret absent de docs/deploiement/04-secrets.md : REPETITION_DOC_EN_RETARD_API_KEY' in result.stderr
    assert '1 écart(s) : mettre docs/deploiement/ à jour' in result.stderr
    assert calls == [] and heads(root)['rpg-platform'] == versions['rpg-platform'][0]
    assert git(root, 'for-each-ref', '--format=%(refname) %(objectname)') == branches
    assert git(root, 'status', '--porcelain', '--untracked-files=no') == ''


def test_rehearsal_reports_a_deployment_that_ignores_a_lagging_documentation(platform):
    root, versions = platform
    (root / '.env').write_text('PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n')
    (root / 'scripts/check-deploiement-doc.py').write_text('import sys\nsys.exit(0)\n')  # contrôle retiré
    commit(root, 'contrôle retiré')
    result, calls = run(root, '-p', 'rpgplat-preprod', 'preprod', 'doc-en-retard')
    assert result.returncode == 1
    assert 'FAIL  documentation en retard : mise en production refusée (code 3)' in result.stdout


def test_preprod_deploy_keeps_its_project(platform):
    root, versions = platform
    (root / '.env').write_text(f'PLATFORM_DOMAIN=preprod.jdr.yvenat.eu\nRPG_IMAGE_TAG=preprod\n')
    result, calls = run(root, '-p', 'rpgplat-preprod', 'deploy', '--yes', f'rpg-platform={versions["rpg-platform"][1]}')
    assert result.returncode == 0, result.stderr
    assert backup_folder(calls).name.startswith('rpgplat-preprod-')
    assert all(' -p rpgplat-preprod ' in call for call in calls if call.startswith('docker compose'))
    assert calls[-1] == 'smoke rpgplat-preprod'


# ------------------------------------------------------------------------------------------------ retour arrière
def deployed(root, versions):
    result, calls = run(root, 'deploy', '--yes', f'rpg-platform={versions["rpg-platform"][1]}',
                        f'rpg-hub={versions["rpg-hub"][1]}', f'rpg-table={versions["rpg-table"][1]}')
    assert result.returncode == 0, result.stderr
    (root.parent / 'appels.log').unlink()
    return backup_folder(calls)


def test_rollback_restores_the_data_then_the_code_and_restarts_the_previous_version(platform, tmp_path):
    root, versions = platform
    backup = deployed(root, versions)
    identity = tmp_path / 'identite.txt'
    result, calls = run(root, 'rollback', str(backup), '--identity', str(identity), '--yes')
    assert result.returncode == 0, result.stderr
    assert calls[0] == f'restore {backup} --yes --identity {identity}'
    assert heads(root) == {repo: shas[0] for repo, shas in versions.items()}
    assert not (root / 'docs/deploiement/NOUVEAU.md').exists()
    compose = [call.split(' -f compose.yaml ', 1)[1] for call in calls if call.startswith('docker compose')]
    assert compose == ['build', 'up -d --wait --wait-timeout 300']
    assert calls[-1] == 'smoke rpgplat'
    assert 'retour arrière terminé en' in result.stdout


def test_rollback_stops_before_touching_the_code_when_the_restore_fails(platform):
    root, versions = platform
    backup = deployed(root, versions)
    before = heads(root)
    result, calls = run(root, 'rollback', str(backup), '--yes', env={'FAKE_RESTORE_RC': '1'})
    assert result.returncode == 1 and heads(root) == before
    assert not any(call.startswith('docker compose') for call in calls)


@pytest.mark.parametrize('manifest, message', [
    ('projet=rpgplat-preprod\nversion_rpg-platform={sha}\n', "sauvegarde du projet 'rpgplat-preprod'"),
    ('projet=rpgplat\n', 'version déployée absente'),
    ('projet=rpgplat\nversion_rpg-platform=../../etc\n', 'version invalide'),
    ('projet=rpgplat\nversion_rpg-platform={sha}\nversion_rpg-inconnu={sha}\n', 'dépôt inconnu'),
])
def test_rollback_refuses_a_backup_it_cannot_trust_before_any_restore(platform, tmp_path, manifest, message):
    root, versions = platform
    backup = tmp_path / 'sauvegarde'
    backup.mkdir()
    (backup / 'MANIFEST').write_text(manifest.format(sha=versions['rpg-platform'][0]))
    result, calls = run(root, 'rollback', str(backup), '--yes')
    assert result.returncode == 1 and message in result.stderr
    assert calls == []


def test_rollback_without_confirmation_does_nothing(platform):
    root, versions = platform
    backup = deployed(root, versions)
    result, calls = run(root, 'rollback', str(backup))
    assert result.returncode == 1 and 'confirmation' in result.stderr and calls == []


def test_rollback_is_never_blocked_by_the_documentation_check(platform):
    root, versions = platform
    backup = deployed(root, versions)
    with (root / '.env.example').open('a') as env:
        env.write('HUB_SMTP_PASSWORD=\n')
    commit(root, 'documentation en retard')
    result, _ = run(root, 'rollback', str(backup), '--yes')
    assert result.returncode == 0, result.stderr


# ------------------------------------------------------------------------------------------------ version dans la sauvegarde
def test_backup_records_the_deployed_version_of_every_repository(platform, tmp_path):
    """DOC-21 / CDC §9 : chaque sauvegarde est horodatée et porte la version déployée (vrai backup.sh)."""
    root, versions = platform
    shutil.copy(ROOT / 'scripts/backup.sh', root / 'scripts/backup.sh')
    fake_age = tmp_path / 'age'
    fake_age.write_text('#!/usr/bin/env bash\nwhile [ "$1" != -o ]; do shift; done\ncat > "$2"\n')
    fake_age.chmod(0o755)
    log = tmp_path / 'docker.log'
    docker = ('() { echo "$*" >> %s; case "$1" in ps) echo pg1 ;; inspect) echo postgres:16 ;; exec) echo dump ;; '
              'volume) return 1 ;; esac; return 0; }' % log)
    destination = tmp_path / 'sauvegarde'
    environ = {key: value for key, value in os.environ.items() if not key.startswith(('RPG_', 'COMPOSE_', 'PLATFORM_'))}
    environ.update({'AGE_BIN': str(fake_age), 'BASH_FUNC_docker%%': docker})
    result = subprocess.run([str(root / 'scripts/platform.sh'), 'backup', str(destination)], cwd=root, env=environ,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    manifest = (destination / 'MANIFEST').read_text().splitlines()
    for repo, shas in versions.items():
        assert f'version_{repo}={shas[0]}' in manifest
    assert 'projet=rpgplat' in manifest


# ------------------------------------------------------------------------------------------------ documentation
DOCS = ROOT / 'docs/deploiement'


def test_production_and_rollback_procedures_give_the_one_line_commands():
    migration = (DOCS / '07-migration-production.md').read_text()
    assert 'scripts/platform.sh deploy rpg-platform=<sha>' in migration and 'point de retour arrière' in migration
    rollback = (DOCS / '08-retour-arriere.md').read_text()
    assert 'scripts/platform.sh rollback backups/rpgplat-<horodatage> --identity' in rollback
    assert 'moins de 15 minutes' in rollback and '## Répétition en préprod' in rollback
    report = (DOCS / 'modele-rapport-production.md').read_text()
    assert 'scripts/platform.sh deploy <dépôt>=<sha>' in report and 'scripts/platform.sh rollback' in report


def test_backup_part_documents_the_deployed_version_and_the_regular_restore_test():
    text = (DOCS / '09-sauvegardes-restauration.md').read_text()
    assert 'version_<dépôt>=<commit>' in text
    assert 'preprod restore-test --identity' in text and 'une fois par semaine' in text
    assert 'À compléter' not in text and 'Le lot 2' not in (DOCS / '07-migration-production.md').read_text()


def test_vault_note_points_to_the_documentation_without_copying_it():
    note = (DOCS / 'NOTE-VAULT.md').read_text()
    for part in sorted(DOCS.glob('[0-9][0-9]-*.md')):
        assert f'docs/deploiement/{part.name}' in note
    assert len(note.splitlines()) < 60  # une synthèse, pas une copie
    assert '```' not in note  # aucune commande recopiée : elles vivent dans la documentation


def test_rehearsal_procedure_never_targets_the_production_and_covers_the_whole_chain():
    """Lot 6 : la répétition à blanc ne lance aucune commande sur le projet de production (DOC-20)."""
    text = (ROOT / 'docs/deploiement/repetition.md').read_text()
    commands = [line for line in text.splitlines() if 'scripts/platform.sh ' in line and '`scripts/platform.sh`' not in line]
    assert commands and all('scripts/platform.sh -p rpgplat-preprod ' in line for line in commands)
    for step in ('restore-test --identity', 'deploy $T', 'preprod roles', 'preprod doc-en-retard', 'rollback "$B"'):
        assert step in text
    assert 'repetition.md' in (ROOT / 'docs/deploiement/README.md').read_text()


def _rehearsal_step(number):
    """Bloc bash de l'étape `number` de repetition.md, tel que Julien le copie."""
    text = (ROOT / 'docs/deploiement/repetition.md').read_text()
    step = text.split(f'\n{number}. ', 1)[1].split(f'\n{number + 1}. ', 1)[0]
    return '\n'.join(line[3:] for line in step.split('```bash\n', 1)[1].split('```', 1)[0].splitlines())


@pytest.mark.parametrize('env, recipients, expected', [
    (f'BACKUP_AGE_RECIPIENT={RECIPIENT}\nBACKUP_AGE_RECIPIENTS_FILE=\n', None, 'identite-ok'),  # .env de la préprod au 03/12
    ('BACKUP_AGE_RECIPIENTS_FILE=recipients.txt\n', f'age1autre\n{RECIPIENT}  # préprod\n', 'identite-ok'),
    ('BACKUP_AGE_RECIPIENT=age1autre\n', None, ''),
    ('', None, ''),  # aucun destinataire : la ligne vide d'env-value.py ne doit pas passer pour la clé
    ('BACKUP_AGE_RECIPIENTS_FILE=recipients.txt\n', f'\n{RECIPIENT}\n', 'identite-ok'),
])
def test_rehearsal_identity_check_reads_both_recipient_variables(tmp_path, env, recipients, expected, keygen=RECIPIENT):
    """Écart B de la répétition du 03/12/2026 : l'étape 2 lit les deux variables de backup.sh."""
    (tmp_path / 'scripts').mkdir()
    shutil.copy(ROOT / 'scripts/env-value.py', tmp_path / 'scripts')
    (tmp_path / '.env').write_text(env)
    if recipients:
        (tmp_path / 'recipients.txt').write_text(recipients)
    fake = tmp_path / 'bin'
    fake.mkdir()
    (fake / 'sudo').write_text('#!/bin/sh\necho AGE-SECRET-KEY-FAUSSE\n')
    (fake / 'age-keygen').write_text(f'#!/bin/sh\necho {keygen}\n' if keygen else '#!/bin/sh\nexit 1\n')
    for f in fake.iterdir():
        f.chmod(0o755)
    environ = {k: v for k, v in os.environ.items() if k not in ('BASH_ENV', 'BACKUP_AGE_RECIPIENT', 'BACKUP_AGE_RECIPIENTS_FILE',
                                                          'COMPOSE_ENV_FILES', 'RPG_PLATFORM_ROOT')}
    environ['PATH'] = f'{fake}:{environ["PATH"]}'
    out = subprocess.run(['bash', '-c', _rehearsal_step(2)], cwd=tmp_path, env=environ, capture_output=True, text=True)
    assert out.stdout.strip() == expected, out.stderr


@pytest.mark.parametrize('env, recipients', [
    (f'BACKUP_AGE_RECIPIENT={RECIPIENT}\n', None),
    ('BACKUP_AGE_RECIPIENTS_FILE=recipients.txt\n', f'# clés\n\n{RECIPIENT}\n'),
    ('', None),
])
def test_rehearsal_identity_check_fails_when_the_identity_is_unreadable(tmp_path, env, recipients):
    """Identité illisible (age-keygen en échec, rien d'affiché) : jamais de faux identite-ok sur une ligne vide."""
    test_rehearsal_identity_check_reads_both_recipient_variables(tmp_path, env, recipients, '', keygen='')


def test_rehearsal_expects_the_production_checkouts_as_they_are():
    """Écart C : la production a aussi rpg-kit extrait ; l'étape 3 ne fige pas le nombre de lignes à huit."""
    step = (ROOT / 'docs/deploiement/repetition.md').read_text().split('\n3. ', 1)[1].split('\n4. ', 1)[0]
    assert 'deux fois huit lignes' not in step and 'rpg-kit' in step
