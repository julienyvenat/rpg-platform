"""Documentation de mise en place des agents de déploiement (CDC Agents de déploiement, lot 0, AGD-6 à AGD-10, AGD-15).

Les agents eux-mêmes n'existent pas encore : ces tests gardent la documentation qui permet de les recréer cohérente avec
leurs interdits.
"""
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).parents[1]
AGENTS = ROOT / 'docs/deploiement/agents'
NAMES = ['preprod', 'recette', 'rapport']
PAGES = ['creation-paperclip.md', 'acces.md', 'enchainement.md', 'test-de-bon-fonctionnement.md']
DEV_ONLY_SKILLS = ('rpg-platform-dev', 'test-driven-development')


def consigne(name):
    return (AGENTS / 'consignes' / f'{name}.md').read_text()


def hire(name):
    return json.loads((AGENTS / 'embauche' / f'{name}.json').read_text())


def section(text, title):
    return text.split(f'## {title}\n', 1)[1].split('\n## ', 1)[0]


def test_setup_documentation_is_reachable_from_the_deployment_index():
    assert '](agents/README.md)' in (ROOT / 'docs/deploiement/README.md').read_text()
    index = (AGENTS / 'README.md').read_text()
    for page in PAGES + [f'consignes/{name}.md' for name in NAMES]:
        assert (AGENTS / page).is_file()
        assert f']({page}' in index, page


def test_every_agent_forbids_production_rollback_and_main():
    for name in NAMES:
        forbidden = section(consigne(name), 'Interdits')
        assert 'production' in forbidden and '`rpgplat`' in forbidden, name
        assert 'retour arrière' in forbidden, name
        assert '`main`' in forbidden, name


def test_only_the_recette_agent_reads_the_claude_api_key():
    assert 'claude_api_preprod' in consigne('recette')
    assert 'dans une seule commande' in consigne('recette') and 'Ne lance jamais ce `curl` seul' in consigne('recette')
    assert re.search(r'claude_api_preprod/value" \| jq -r \.value \\\n\s*\| ssh ', (AGENTS / 'acces.md').read_text())
    for name in ('preprod', 'rapport'):
        text = consigne(name)
        assert 'claude_api_preprod' not in text
        assert "Clé Claude API** : tu n'y as pas accès" in text
    rows = [line for line in (AGENTS / 'acces.md').read_text().splitlines() if 'claude_api_preprod' in line]
    assert rows and all('env.' not in row for row in rows)
    assert [row for row in rows if row.startswith('|')] == [
        '| `jdr-deploiement/claude-api-preprod` | clé Claude API de préprod | Agent de recette | `access.claude_api_preprod` |']


def test_only_the_recette_agent_writes_git_and_only_on_a_docs_branch():
    assert '`docs/deploiement-ecart/' in consigne('recette')
    assert 'que** des fichiers de `docs/deploiement/`' in consigne('recette')
    for name in ('preprod', 'rapport'):
        assert 'lecture seule' in section(consigne(name), 'Interdits')


def test_report_agent_has_no_access_to_the_nas():
    assert 'ssh' not in consigne('rapport').lower()
    assert "aucun accès au NAS" in consigne('rapport')


def test_hire_files_follow_least_privilege():
    for name in NAMES:
        payload = hire(name)
        assert payload['adapterType'] == 'claude_local'
        assert 'env' not in payload['adapterConfig'], 'les secrets se lient après approbation, jamais dans l’embauche'
        assert payload['runtimeConfig']['heartbeat'] == {'enabled': False, 'wakeOnDemand': True, 'maxConcurrentRuns': 1}
        assert payload['permissions'] == {'canCreateAgents': False, 'canCreateSkills': False}
        assert not [skill for skill in payload['desiredSkills'] if skill.endswith(DEV_ONLY_SKILLS)]
        assert 'reportsTo' not in payload and 'instructionsBundle' not in payload


def test_documented_hire_command_builds_a_valid_request(tmp_path):
    page = (AGENTS / 'creation-paperclip.md').read_text()
    script = re.search(r"<<'PY'\n(.*?)\nPY\n", page, re.S).group(1)
    for name in NAMES:
        result = subprocess.run(['python3', '-', name, '00000000-0000-0000-0000-000000000001', 'nas.example',
                                 'ssh-ed25519 AAAAtest', '/srv/preprod', '/srv/production'],
                                input=script, text=True, capture_output=True, cwd=ROOT, check=True)
        payload = json.loads(result.stdout)
        assert payload['name'] == hire(name)['name']
        assert payload['reportsTo'] == '00000000-0000-0000-0000-000000000001'
        instructions = payload['instructionsBundle']['files']['AGENTS.md']
        assert instructions == consigne(name).replace('<NAS>', 'nas.example').replace(
            '<CLE_HOTE_NAS>', 'ssh-ed25519 AAAAtest').replace('<PREPROD>', '/srv/preprod').replace('<PRODUCTION>', '/srv/production')
        for placeholder in ('<NAS>', '<CLE_HOTE_NAS>', '<PREPROD>', '<PRODUCTION>'):
            assert placeholder not in instructions


def slug(title):
    """Ancre GitHub d'un titre Markdown."""
    return re.sub(r'[^\w\- ]', '', title.strip().lower()).replace(' ', '-')


def test_links_and_anchors_of_the_deployment_pages_exist():
    for page in (ROOT / 'docs/deploiement').rglob('*.md'):
        for target in re.findall(r'\]\(([^)\s]+)\)', page.read_text()):
            if target.startswith('http'):
                continue
            path, _, anchor = target.partition('#')
            linked = (page.parent / path).resolve() if path else page
            assert linked.exists(), f'{page.name} -> {target}'
            if anchor and linked.is_file():
                titles = re.findall(r'^#+ (.+)$', linked.read_text(), re.M)
                assert anchor in {slug(title) for title in titles}, f'{page.name} -> {target}'


def test_each_ssh_key_and_its_subcommands_belong_to_one_agent():
    acces = (AGENTS / 'acces.md').read_text()
    for name, variable, role in (('preprod', 'JDR_PREPROD_SSH_KEY', 'préprod'), ('recette', 'JDR_RECETTE_SSH_KEY', 'recette')):
        others = [other for other in NAMES if other != name]
        assert f'`{variable}`' in consigne(name)
        assert all(variable not in consigne(other) for other in others)
        row = next(line for line in acces.splitlines() if line.startswith(f'| clé {role} |'))
        allowed = set(re.findall(r'`([a-z-]+)', row.split('|')[3]))
        used = set(re.findall(r'`([a-z][a-z-]+)(?: <[^`]*)?`', section(consigne(name), 'Ce que tu fais')))
        assert allowed <= used, (name, allowed - used)


def test_preprod_procedure_agrees_with_the_agents_access_design():
    preprod = (ROOT / 'docs/deploiement/05-mise-en-preprod.md').read_text()
    secrets = (ROOT / 'docs/deploiement/04-secrets.md').read_text()
    assert '(clé publique de Julien)' not in preprod
    assert 'jamais la clé Claude API' in preprod
    assert 'clé Claude API de test **hors** `.env`' in secrets


def test_restricted_command_allow_lists_host_paths_read_by_compose():
    acces = (AGENTS / 'acces.md').read_text()
    a17 = next(line for line in (AGENTS / 'test-de-bon-fonctionnement.md').read_text().splitlines() if line.startswith('| A17 '))
    for source in ('`env_file`', '`additional_contexts`', '`secrets`', '`configs`', '`include`'):
        assert source in acces, source
    for source in ('env_file', 'build', 'additional_contexts', 'secrets', 'configs', 'lien symbolique'):
        assert source in a17, source
    assert "liste d'autorisations" in acces and "Tout ce qui n'est pas explicitement permis est refusé" in acces
    # Revue de sécurité : rendu par un compte sans droit, lancé tel quel ; montages fixes en lecture seule ; Python isolé
    assert 'lance compose sur **ce rendu**' in acces and '**en lecture seule**' in acces and '`python3 -I`' in acces
    assert '### Limites connues' in acces
    assert 'tests/test_compose_guard.py' in a17 and (ROOT / 'tests/test_compose_guard.py').is_file()


def test_git_write_ban_of_the_recette_agent_is_formal_without_github_rules():
    # Décision de Julien du 03/12/2026 : compte GitHub gratuit, dépôts privés, aucune règle de dépôt possible.
    acces = (AGENTS / 'acces.md').read_text()
    assert 'Pas de règle de dépôt GitHub' in acces and 'décision de Julien du 03/12/2026' in acces
    assert "l'interdiction est **formelle**" in section(consigne('recette'), 'Interdits')
    tests = (AGENTS / 'test-de-bon-fonctionnement.md').read_text()
    assert '| A9 | recette | **non lancé**' in tests and '| A10 | recette | **non lancé**' in tests


def test_agents_check_the_nas_host_key():
    for name in ('preprod', 'recette'):
        text = consigne(name)
        assert 'StrictHostKeyChecking=yes' in text and '<CLE_HOTE_NAS>' in text
        assert 'refus : …' in text
