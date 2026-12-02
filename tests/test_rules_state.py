"""rpg-rules (lots 7-8) : état écrit dans RULES_STATE_DIR et jetons vérifiés contre le hub de la pile."""
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]


def rules_service():
    return yaml.safe_load((ROOT / 'compose.yaml').read_text())['services']['rpg-rules']


def test_rules_state_dir_is_a_writable_volume():
    # Racine en lecture seule : sans volume, translations.sqlite ne peut pas être créé et rules ne démarre pas.
    compose = yaml.safe_load((ROOT / 'compose.yaml').read_text())
    service = compose['services']['rpg-rules']
    assert service['read_only'] is True
    assert 'rules_data:/var/lib/rpg-rules' in service.get('volumes', [])
    assert 'rules_data' in compose['volumes']


def test_rules_trusts_the_hub_of_its_own_stack():
    # Les défauts de rpg-rules visent la production : la préprod accepterait les jetons du hub de production.
    env = rules_service()['environment']
    assert env['RULES_ISSUER'] == 'https://hub.${PLATFORM_DOMAIN}'
    assert env['RULES_JWKS_URL'] == 'https://hub.${PLATFORM_DOMAIN}/.well-known/jwks.json'
    assert env['RULES_UI_ORIGIN'] == 'https://rules.${PLATFORM_DOMAIN}'
    assert env['RULES_GUARDIANS'] == '${RULES_GUARDIANS:-}'


def test_rules_state_is_backed_up_and_restorable():
    for script in ('backup.sh', 'restore.sh'):
        text = (ROOT / 'scripts' / script).read_text()
        assert re.search(r'\brules_data\b', text), script
