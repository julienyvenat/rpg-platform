"""Assemblage de la page santé (lot 1) : version déployée transmise aux images, collecteur et jetons dans compose."""
from pathlib import Path

import yaml

from test_mise_en_production import platform, run  # noqa: F401  (fixture réutilisée)

ROOT = Path(__file__).parents[1]
SERVICES = {'rpg-hub': 'HUB', 'rpg-rules': 'RULES', 'rpg-media': 'MEDIA', 'rpg-characters': 'CHARACTERS',
            'rpg-codex': 'CODEX', 'rpg-gm-agents': 'GM_AGENTS', 'rpg-table': 'TABLE'}


def test_la_construction_recoit_le_commit_deploye_de_chaque_depot(platform):  # noqa: F811
    root, versions = platform
    log = root.parent / 'appels.log'
    docker = f'() {{ echo "docker $* hub=${{RPG_VERSION_HUB:-}} table=${{RPG_VERSION_TABLE:-}}" >> {log}; return 0; }}'
    result, calls = run(root, 'deploy', '--yes', f'rpg-hub={versions["rpg-hub"][1]}', env={'BASH_FUNC_docker%%': docker})
    assert result.returncode == 0, result.stderr
    build = next(call for call in calls if call.startswith('docker compose') and ' build ' in call)
    assert build.endswith(f'hub={versions["rpg-hub"][1]} table={versions["rpg-table"][0]}')
    lignes = (root / '.build/versions.env').read_text().splitlines()
    assert f'RPG_VERSION_HUB={versions["rpg-hub"][1]}' in lignes and f'RPG_VERSION_GM_AGENTS={versions["rpg-gm-agents"][0]}' in lignes


def test_compose_branche_le_collecteur_sur_le_reseau_interne():
    compose = yaml.safe_load((ROOT / 'compose.yaml').read_text())
    services = compose['services']
    assert compose['networks']['sante'] == {'internal': True}
    sante = services['rpg-sante']
    assert sante['networks'] == ['sante', 'alertes'] and 'labels' not in sante  # aucune route Traefik
    # Réseau de sortie des alertes Pushover : le collecteur seul.
    assert compose['networks']['alertes'] == {}
    assert [nom for nom, svc in services.items() if 'alertes' in (svc.get('networks') or [])] == ['rpg-sante']
    assert sante['environment']['PUSHOVER_APP_TOKEN'] == '${PUSHOVER_APP_TOKEN:-}'
    assert sante['environment']['PUSHOVER_USER_KEY'] == '${PUSHOVER_USER_KEY:-}'
    assert sante['environment']['SANTE_API_TOKEN'] == '${SANTE_API_TOKEN:-}'
    cibles = dict(c.split('=', 1) for c in sante['environment']['SANTE_TARGETS'].split(','))
    assert set(cibles) == set(SERVICES)
    for nom, prefixe in SERVICES.items():
        svc = services[nom]
        assert 'sante' in svc['networks'], nom
        build = services[{'rpg-hub': 'rpg-hub-init', 'rpg-codex': 'rpg-codex-migrate'}.get(nom, nom)]['build']
        assert build['args']['RPG_VERSION'] == f'${{RPG_VERSION_{prefixe}:-}}', nom
        environment = svc['environment']
        assert environment['RPG_SANTE_TOKEN'] == '${SANTE_PROBE_TOKEN:-}', nom
        port = cibles[nom].rsplit(':', 1)[1]
        labels = [l for l in svc.get('labels', []) if 'loadbalancer.server.port' in l]
        assert labels and labels[0].endswith('=' + port), nom


def test_env_init_genere_les_jetons_de_la_page_sante():
    exemple = (ROOT / '.env.example').read_text().splitlines()
    assert 'SANTE_PROBE_TOKEN=' in exemple and 'SANTE_API_TOKEN=' in exemple
    script = (ROOT / 'scripts/platform.sh').read_text()
    assert 'GM_AGENTS_DB_PASSWORD SANTE_PROBE_TOKEN SANTE_API_TOKEN; do' in script
