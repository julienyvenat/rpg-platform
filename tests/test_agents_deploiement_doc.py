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
    assert "entrée standard" in consigne('recette')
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
        result = subprocess.run(['python3', '-', name, '00000000-0000-0000-0000-000000000001', 'nas.example'],
                                input=script, text=True, capture_output=True, cwd=ROOT, check=True)
        payload = json.loads(result.stdout)
        assert payload['name'] == hire(name)['name']
        assert payload['reportsTo'] == '00000000-0000-0000-0000-000000000001'
        instructions = payload['instructionsBundle']['files']['AGENTS.md']
        assert instructions == consigne(name).replace('<NAS>', 'nas.example')
        assert '<NAS>' not in instructions
