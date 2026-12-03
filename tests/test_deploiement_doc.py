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
        env.write('RULES_ADMIN_TOKEN=\nHUB_SMTP_PASS=\nHUB_SIGNING_KEY=\nHUB_DB_CREDENTIALS=\n')
    with (root / 'scripts/backup.sh').open('a') as script:
        script.write('\n: "${BACKUP_S3_SECRET_KEY:-}"\n')
    missing = ['BACKUP_S3_SECRET_KEY', 'HUB_DB_CREDENTIALS', 'HUB_SIGNING_KEY', 'HUB_SMTP_PASS', 'RULES_ADMIN_TOKEN']
    assert check_doc.problems(root) == [f'secret absent de docs/deploiement/04-secrets.md : {name}' for name in missing]


def test_service_added_in_compose_but_missing_from_documentation_is_reported(tmp_path):
    root = copy_platform(tmp_path)
    compose = root / 'compose.yaml'
    compose.write_text(compose.read_text().replace(
        '  rpg-rules:\n', '# commentaire en colonne 0\n  rpg-forge:  # nouveau\n    image: rpgplat-forge:local\n\n  rpg-rules:\n', 1))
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
        'json.md': '{"OPENROUTER_API_KEY": "' + 'v' * 24 + '"}\n',
        'openai.md': 'sk-proj-' + 'Ab_9-' * 10,
        'url.md': 'HUB_DATABASE_URL: postgresql+psycopg://hub:' + '7c1e' * 6 + '@rpg-postgres:5432/hub\n',
        # Clé maître des fournisseurs d'IA (Fernet : 32 octets en base64 URL, 44 caractères) collée dans une page.
        'fernet.md': 'master.key : ' + 'Qx7_-' * 8 + 'abc=\n',
        'fernet-env.md': 'MASTER=' + 'Qx7_-' * 8 + 'abc=\n',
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
        'TABLE_HUB_SECRET_DIRECTORY=./.local/hub-identity/table\n'
        'SECRET: voir la page des secrets\n'
        'HUB_DATABASE_URL: postgresql+psycopg://hub:${HUB_DB_PASSWORD}@rpg-postgres:5432/hub\n'
        'HUB_PROVIDER_KEY_FILE=/run/provider-key/master.key\n'
        'sha256 ' + 'a1b2' * 16 + '\n')
    assert check_doc.secret_leaks(docs) == []


def run_platform(root, *args):
    """Lance scripts/platform.sh avec un faux `docker` (fonction bash exportée : prioritaire sur PATH, que l'environnement
    du runner peut réécrire) qui laisse un marqueur s'il est appelé."""
    marker = root / 'docker-called'
    env = {key: value for key, value in os.environ.items() if not key.startswith(('RPG_', 'COMPOSE_'))}
    env['BASH_FUNC_docker%%'] = f'() {{ touch {marker}; return 0; }}'
    # Production : aucun fournisseur de la plateforme (lots 2 et 3), sinon platform.sh refuse avant la documentation.
    env.update(LLM_PROVIDER='none', GM_AGENTS_FREE_ONLY='false')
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


def test_up_to_date_documentation_lets_production_reach_docker(tmp_path):
    root = copy_platform(tmp_path)
    result, docker_called = run_platform(root, 'run', '--rm', '--no-deps', 'rpg-hub-init')
    assert 'documentation de déploiement en retard' not in result.stderr
    assert docker_called


def test_rollback_backup_and_local_runs_are_not_blocked_by_the_documentation_check(tmp_path):
    root = copy_platform(tmp_path)
    with (root / '.env.example').open('a') as env:
        env.write('TABLE_WEBHOOK_SECRET=\n')
    # restore (retour arrière) et backup échouent plus loin (aucune sauvegarde, pas de .env), jamais sur la documentation.
    for command in (['restore', 'absent'], ['backup']):
        result, _ = run_platform(root, *command)
        assert 'documentation de déploiement en retard' not in result.stderr
    result, docker_called = run_platform(root, '--local', '-p', 'rpgplat-test', 'run', '--rm', 'rpg-hub-init')
    assert 'documentation de déploiement en retard' not in result.stderr
    assert docker_called


def test_master_key_and_startup_controls_are_documented():
    """CDC Fournisseurs d'IA, lot 6 (critère 6 du §14) : clé maître et contrôles au démarrage de la production."""
    docs = ROOT / 'docs/deploiement'
    secrets = (docs / '04-secrets.md').read_text()
    for part in ('HUB_PROVIDER_KEY_FILE', 'MEDIA_CREDENTIAL_KEY_FILE', 'master.key', 'LLM_PROVIDER=fake', 'GM_AGENTS_ENV',
                 'ANTHROPIC_API_KEY', 'Clé maître des fournisseurs'):
        assert part in secrets, part
    # Lots 2 et 3 : gm-agents déchiffre la clé du membre avec la même clé maître ; aucun fournisseur de la plateforme.
    for part in ('GM_AGENTS_PROVIDER_KEY_FILE', 'GM_AGENTS_PROVIDER_KEY_DIRECTORY', 'LLM_PROVIDER=none',
                 'GM_AGENTS_FREE_ONLY=false', '0011'):
        assert part in secrets, part
    preprod = (docs / '05-mise-en-preprod.md').read_text()
    assert 'master.key' in preprod and 'provider-key' in preprod
    checklist = (docs / '06-checklist-production.md').read_text()
    for part in ('master.key', 'LLM_PROVIDER', 'ANTHROPIC_API_KEY', 'GM_AGENTS', 'LLM_PROVIDER=none'):
        assert part in checklist, part
