"""Vérification automatique de docs/deploiement/ (CDC Documentation de déploiement, DOC-24 et DOC-25).

Aucun conteneur n'est lancé : un faux `docker` prouve que la mise en production s'arrête avant lui.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('check_doc', ROOT / 'scripts/check-deploiement-doc.py')
check_doc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_doc)

PARTS = ['01-architecture.md', '02-environnements.md', '03-prerequis.md', '04-secrets.md', '05-mise-en-preprod.md',
         '06-checklist-production.md', '07-migration-production.md', '08-retour-arriere.md',
         '09-sauvegardes-restauration.md', '10-exploitation.md']


def copy_platform(tmp_path):
    """Copie minimale du dépôt : ce que lit la vérification et ce que lance la mise en production."""
    for name in ('compose.yaml', '.env.example'):
        shutil.copy(ROOT / name, tmp_path / name)
    shutil.copytree(ROOT / 'scripts', tmp_path / 'scripts')
    shutil.copytree(ROOT / 'docs', tmp_path / 'docs')
    return tmp_path


def test_repository_documentation_is_up_to_date():
    assert check_doc.problems(ROOT) == []


def test_documentation_has_the_ten_parts():
    folder = ROOT / 'docs/deploiement'
    assert sorted(path.name for path in folder.glob('[0-9][0-9]-*.md')) == PARTS
    index = (folder / 'README.md').read_text()
    assert all(f']({part})' in index for part in PARTS)


def test_inventory_reads_services_and_secrets_from_code():
    services, secrets = check_doc.inventory(ROOT)
    assert {'rpg-postgres', 'rpg-hub', 'rpg-hub-init', 'rpg-codex-migrate', 'rpg-table'} <= services
    assert {'HUB_DB_PASSWORD', 'OPENROUTER_API_KEY', 'GM_AGENTS_HUB_SECRET', 'TABLE_HUB_SECRET_FILE',
            'BACKUP_AGE_RECIPIENT', 'RESTORE_AGE_IDENTITY'} <= secrets
    assert 'MAX_TOKENS_PER_TURN' not in secrets and 'PLATFORM_DOMAIN' not in secrets


def test_secret_added_in_code_but_missing_from_documentation_is_reported(tmp_path):
    root = copy_platform(tmp_path)
    compose = root / 'compose.yaml'
    compose.write_text(compose.read_text().replace(
        '      HUB_DATA_DIR: /var/hub\n', '      HUB_DATA_DIR: /var/hub\n      HUB_SMTP_PASSWORD: ${HUB_SMTP_PASSWORD}\n'))
    assert check_doc.problems(root) == ['secret absent de docs/deploiement/04-secrets.md : HUB_SMTP_PASSWORD']


def test_secret_added_in_env_example_or_script_is_reported(tmp_path):
    root = copy_platform(tmp_path)
    with (root / '.env.example').open('a') as env:
        env.write('RULES_ADMIN_TOKEN=\n')
    with (root / 'scripts/backup.sh').open('a') as script:
        script.write('\n: "${BACKUP_S3_SECRET_KEY:-}"\n')
    assert check_doc.problems(root) == [
        'secret absent de docs/deploiement/04-secrets.md : BACKUP_S3_SECRET_KEY',
        'secret absent de docs/deploiement/04-secrets.md : RULES_ADMIN_TOKEN',
    ]


def test_service_added_in_compose_but_missing_from_documentation_is_reported(tmp_path):
    root = copy_platform(tmp_path)
    compose = root / 'compose.yaml'
    compose.write_text(compose.read_text().replace(
        '  rpg-rules:\n', '  rpg-forge:\n    image: rpgplat-forge:local\n\n  rpg-rules:\n', 1))
    assert check_doc.problems(root) == ['service absent de docs/deploiement/01-architecture.md : rpg-forge']


def test_no_secret_value_in_docs():
    assert check_doc.secret_leaks(ROOT / 'docs') == []


def test_secret_values_in_docs_are_detected(tmp_path):
    docs = tmp_path / 'docs'
    docs.mkdir()
    # Valeurs synthétiques au format des vrais secrets, assemblées ici pour ne jamais figurer telles quelles dans le dépôt.
    samples = {
        'openrouter.md': 'clé : sk-or-v1-' + 'a1b2c3d4' * 8,
        'anthropic.md': 'export ANTHROPIC_API_KEY=sk-ant-api03-' + 'Zz9_' * 12,
        'age.md': 'AGE-SECRET-KEY-1' + 'QWERTYUIOPASDFGHJKLZXCVBNM' * 2,
        'pem.md': '-----BEGIN ' + 'PRIVATE KEY-----\nMIIE\n',
        'github.md': 'ghp_' + 'x7' * 18,
        'jwt.md': 'Bearer eyJhbGciOiJSUzI1NiJ9.' + 'eyJzdWIiOiJ1c2VyIn0' + '.c2lnbmF0dXJlLXNpZ25hdHVyZQ',
        'env.md': '```\nHUB_DB_PASSWORD=' + 'f3a9' * 12 + '\n```\n',
        'yaml.md': 'GM_AGENTS_HUB_SECRET: "' + 'k' * 30 + '"\n',
    }
    for name, text in samples.items():
        (docs / name).write_text(text)
    assert {leak.split(':')[0] for leak in check_doc.secret_leaks(docs)} == set(samples)


def test_secret_names_and_placeholders_are_not_leaks(tmp_path):
    docs = tmp_path / 'docs'
    docs.mkdir()
    (docs / 'ok.md').write_text(
        '`OPENROUTER_API_KEY` dans `.env`\n'
        'HUB_DB_PASSWORD=\n'
        'OPENROUTER_API_KEY=<clé OpenRouter>\n'
        'GM_AGENTS_HUB_SECRET=${GM_AGENTS_HUB_SECRET}\n'
        'OPENROUTER_API_KEY=local-test-not-a-key\n'
        'BACKUP_AGE_RECIPIENT=age1...\n'
        'MEDIA_HUB_SECRET_FILE=/run/hub-identity/hub.secret\n'
        'TABLE_HUB_SECRET_DIRECTORY=./.local/hub-identity/table\n')
    assert check_doc.secret_leaks(docs) == []


def run_platform(root, *args, fake_docker=True):
    bin_dir = root / 'fake-bin'
    bin_dir.mkdir(exist_ok=True)
    marker = root / 'docker-called'
    docker = bin_dir / 'docker'
    docker.write_text(f'#!/bin/sh\ntouch {marker}\nexit 0\n')
    docker.chmod(0o755)
    env = {key: value for key, value in os.environ.items() if not key.startswith(('RPG_', 'COMPOSE_'))}
    env['PATH'] = f'{bin_dir}:{env["PATH"]}'
    result = subprocess.run([str(root / 'scripts/platform.sh'), *args], cwd=root, env=env,
                            capture_output=True, text=True, timeout=60)
    return result, marker.exists()


def test_production_deploy_refuses_to_start_when_documentation_is_late(tmp_path):
    root = copy_platform(tmp_path)
    with (root / '.env.example').open('a') as env:
        env.write('TABLE_WEBHOOK_SECRET=\n')
    for command in (['up'], ['up', '--no-deps', 'rpg-hub'], ['run', '--rm', '--no-deps', 'rpg-hub-init']):
        result, docker_called = run_platform(root, *command)
        assert result.returncode == 3, result.stderr
        assert 'documentation de déploiement en retard' in result.stderr
        assert 'TABLE_WEBHOOK_SECRET' in result.stderr
        assert not docker_called


def test_production_deploy_refuses_when_docs_contain_a_secret_value(tmp_path):
    root = copy_platform(tmp_path)
    (root / 'docs/deploiement/fuite.md').write_text('OPENROUTER_API_KEY=sk-or-v1-' + 'e5f6' * 16 + '\n')
    result, docker_called = run_platform(root, 'up')
    assert result.returncode == 3
    assert 'fuite.md' in result.stderr and 'sk-or-v1-' not in result.stderr
    assert not docker_called


def test_rollback_and_local_runs_are_not_blocked_by_the_documentation_check(tmp_path):
    root = copy_platform(tmp_path)
    with (root / '.env.example').open('a') as env:
        env.write('TABLE_WEBHOOK_SECRET=\n')
    # restore (retour arrière) et le mode --local ne passent pas par le contrôle : ils échouent plus loin, pour une autre raison.
    for command in (['restore', 'absent'], ['--local', '-p', 'rpgplat-test', 'ps']):
        result, _ = run_platform(root, *command)
        assert 'documentation de déploiement en retard' not in result.stderr
