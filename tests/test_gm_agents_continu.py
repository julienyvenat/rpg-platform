"""YVE-523 : l'architecte (identities) et la préparation tournent en continu, sans port, avec l'image de rpg-gm-agents."""
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
CONTINUS = {
    'rpg-gm-agents-identities': ['rpg-gm-agents', 'identities', '--watch'],
    'rpg-gm-agents-prepare': ['rpg-gm-agents', 'prepare', '--watch'],
}


def services():
    return yaml.safe_load((ROOT / 'compose.yaml').read_text())['services']


def test_continuous_services_run_the_watch_commands():
    found = services()
    for name, command in CONTINUS.items():
        assert found[name]['command'] == command


def test_continuous_services_share_image_environment_and_volumes_of_gm_agents():
    found = services()
    reference = found['rpg-gm-agents']
    for name in CONTINUS:
        assert found[name]['image'] == reference['image']
        assert 'build' not in found[name]
        assert found[name]['environment'] == reference['environment']
        assert found[name]['volumes'] == reference['volumes']


def test_continuous_services_expose_nothing_and_restart():
    found = services()
    for name in CONTINUS:
        service = found[name]
        assert 'ports' not in service and 'expose' not in service
        assert not service.get('labels')
        assert service['restart'] == 'unless-stopped'
        assert service['healthcheck'] == {'disable': True}
        assert service['depends_on']['rpg-gm-agents']['condition'] == 'service_healthy'
