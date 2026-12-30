"""YVE-523 : l'architecte (identities) et la préparation tournent en continu, sans port, avec l'image de rpg-gm-agents."""
import re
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


def _volume_services():
    """Services durables de compose.yaml qui montent un volume nommé de VOL_ALLOWED (restore.sh) : ils doivent être arrêtés avant."""
    script = (ROOT / 'scripts/restore.sh').read_text()
    allowed = re.search(r'^VOL_ALLOWED="([^"]*)"', script, re.M).group(1).split()
    # Les services ponctuels (`restart: "no"` : init du hub, migration du codex) ne tournent pas pendant une restauration.
    return {name for name, svc in services().items() if svc.get('restart', 'unless-stopped') != 'no'
            and any(str(v).split(':')[0] in allowed for v in svc.get('volumes') or [])}


def test_restore_arrete_tous_les_services_qui_montent_un_volume_sauvegarde():
    script = (ROOT / 'scripts/restore.sh').read_text()
    stopped = set(re.search(r'^for s in ([^;]*); do\n\s*c="\$\(by_label', script, re.M).group(1).split())
    assert _volume_services() and _volume_services() <= stopped


def test_platform_sh_arrete_et_relance_tous_les_services_qui_montent_un_volume_sauvegarde():
    script = (ROOT / 'scripts/platform.sh').read_text()
    apps = set(re.search(r'^APPS="([^"]*)"', script, re.M).group(1).split())
    assert _volume_services() and _volume_services() <= apps
