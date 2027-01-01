"""Liste d'autorisations de la commande restreinte (CDC Agents de déploiement, lot 1, test A17 de
docs/deploiement/agents/test-de-bon-fonctionnement.md) : chaque cas doit être refusé avant tout démarrage."""
import copy
import importlib.util
import json
import os
import re
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('compose_guard', ROOT / 'scripts/compose-guard.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

PROJECT = 'rpgplat-preprod'
DOMAIN = 'preprod.jdr.yvenat.eu'


@pytest.fixture
def preprod(tmp_path):
    root = tmp_path / 'preprod'
    for sub in ('deploy/postgres/init', '.local/hub-identity/table', '.build/rpg-hub', 'rpg-hub/.git', 'backups'):
        (root / sub).mkdir(parents=True)
    for sub in ('postgres-init', 'hub-identity/table'):
        (tmp_path / 'binds' / sub).mkdir(parents=True)
    (root / '.build/rpg-hub/Dockerfile').write_text('FROM scratch\n')
    (root / 'deploy/app.env').write_text('A=1\n')
    (root / '.env').write_text('RPG_IMAGE_TAG=preprod\n')
    outside = tmp_path / 'production'
    (outside / '.env.production').parent.mkdir()
    (outside / '.env.production').write_text('SECRET=x\n')
    return root, outside


def base(root):
    return {
        'name': PROJECT,
        'services': {
            'rpg-hub': {
                'build': {'context': str(root / '.build/rpg-hub'), 'dockerfile': 'Dockerfile'},
                'image': 'rpgplat-hub:preprod',
                'networks': {'db': None, 'proxy': None},
                'volumes': [{'type': 'volume', 'source': 'hub_data', 'target': '/data'},
                            {'type': 'bind', 'source': str(root.parent / 'binds/hub-identity/table'), 'target': '/run/x',
                             'read_only': True, 'bind': {'create_host_path': False}}],
                'security_opt': ['no-new-privileges:true'],
                'cap_drop': ['ALL'],
                'labels': {
                    'traefik.enable': 'true',
                    'traefik.docker.network': 'proxy-rpg',
                    'traefik.http.routers.rpgplat-preprod-rpg-hub.rule': f'Host(`hub.{DOMAIN}`)',
                    'traefik.http.routers.rpgplat-preprod-rpg-hub-auth.rule':
                        f'Host(`hub.{DOMAIN}`) && (Path(`/api/v1/auth/login`) || Path(`/oauth/register`))',
                    'traefik.http.services.rpgplat-preprod-rpg-hub.loadbalancer.server.port': '8000',
                },
            },
            'rpg-postgres': {
                'image': 'pgvector/pgvector:pg16',
                'networks': {'db': None},
                'volumes': [{'type': 'volume', 'source': 'postgres_data', 'target': '/var/lib/postgresql/data'},
                            {'type': 'bind', 'source': str(root.parent / 'binds/postgres-init'), 'target': '/init',
                             'read_only': True},
                            {'type': 'tmpfs', 'target': '/tmp'}],
            },
        },
        'volumes': {'hub_data': {'name': f'{PROJECT}_hub_data'}, 'postgres_data': {'name': f'{PROJECT}_postgres_data'}},
        'networks': {'db': {'name': f'{PROJECT}_db', 'internal': True, 'ipam': {}},
                     'proxy': {'name': 'proxy-rpg', 'external': True, 'ipam': {}}},
    }


def errors(config, root):
    return guard.check(config, root, PROJECT, DOMAIN, binds_root=Path(os.path.realpath(root)).parent / 'binds')


def test_the_preprod_configuration_is_allowed(preprod):
    root, _ = preprod
    assert errors(base(root), root) == []


def test_the_provider_master_key_folders_may_be_mounted(preprod):
    """Clé maître des fournisseurs d'IA (CDC Fournisseurs d'IA, lot 6) : copie de root sous binds, comme hub-identity."""
    root, _ = preprod
    config = base(root)
    for svc in ('hub', 'media', 'gm-agents'):
        (root.parent / 'binds/provider-key' / svc).mkdir(parents=True)
        config['services']['rpg-hub']['volumes'].append(
            {'type': 'bind', 'source': str(root.parent / 'binds/provider-key' / svc), 'target': f'/run/{svc}',
             'read_only': True})
    assert errors(config, root) == []
    config['services']['rpg-hub']['volumes'].append(
        {'type': 'bind', 'source': str(root / '.local/provider-key/hub'), 'target': '/run/p', 'read_only': True})
    assert errors(config, root) != []


def mutate(root, outside):
    """(nom du cas, fonction qui rend la configuration fautive) : tous les cas du test A17 et les voisins."""
    link = root / 'deploy/lien'
    link.symlink_to(outside)
    env_link = root / 'deploy/lien.env'
    env_link.symlink_to(outside / '.env.production')
    hub = lambda c: c['services']['rpg-hub']  # noqa: E731
    cases = {
        'socket Docker': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': '/var/run/docker.sock', 'target': '/var/run/docker.sock', 'read_only': True}),
        'dossier hors préprod': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(outside), 'target': '/prod'}),
        'racine de la préprod': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root), 'target': '/p'}),
        'dépôt Git': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / 'rpg-hub'), 'target': '/src'}),
        'dossier .git': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / 'rpg-hub/.git'), 'target': '/g'}),
        '.env de la préprod': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / '.env'), 'target': '/e'}),
        'lien symbolique monté': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(link), 'target': '/l'}),
        'chemin introuvable': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / 'absent'), 'target': '/a'}),
        'env_file': lambda c: hub(c).update(env_file=[{'path': str(root / 'deploy/app.env')}]),
        'env_file hors préprod': lambda c: hub(c).update(env_file=[{'path': str(outside / '.env.production')}]),
        'env_file lien symbolique': lambda c: hub(c).update(env_file=[str(env_link)]),
        'secrets file': lambda c: (c.update(secrets={'s': {'file': str(outside / '.env.production')}}),
                                   hub(c).update(secrets=[{'source': 's'}])),
        'configs file': lambda c: (c.update(configs={'s': {'file': str(outside / '.env.production')}}),
                                   hub(c).update(configs=[{'source': 's'}])),
        'build.context hors préprod': lambda c: hub(c)['build'].update(context=str(outside)),
        'build.context distant': lambda c: hub(c)['build'].update(context='https://example.com/x.git'),
        'Dockerfile hors préprod': lambda c: hub(c)['build'].update(dockerfile=str(outside / '.env.production')),
        'additional_contexts': lambda c: hub(c)['build'].update(additional_contexts={'x': str(outside)}),
        'build.secrets': lambda c: hub(c)['build'].update(secrets=['s']),
        'build.ssh': lambda c: hub(c)['build'].update(ssh=['default']),
        'build.network host': lambda c: hub(c)['build'].update(network='host'),
        'réseau externe autre': lambda c: c['networks'].update(prod={'name': 'rpgplat_db', 'external': True}),
        'réseau nommé comme la production': lambda c: c['networks']['db'].update(name='rpgplat_db'),
        'privileged': lambda c: hub(c).update(privileged=True),
        'cap_add': lambda c: hub(c).update(cap_add=['SYS_ADMIN']),
        'devices': lambda c: hub(c).update(devices=['/dev/sda']),
        'pid host': lambda c: hub(c).update(pid='host'),
        'network_mode host': lambda c: hub(c).update(network_mode='host'),
        'ipc host': lambda c: hub(c).update(ipc='host'),
        'userns_mode host': lambda c: hub(c).update(userns_mode='host'),
        'volumes_from': lambda c: hub(c).update(volumes_from=['container:rpgplat-rpg-hub-1']),
        'security_opt unconfined': lambda c: hub(c)['security_opt'].append('apparmor=unconfined'),
        'ports': lambda c: hub(c).update(ports=['8000:8000']),
        'container_name': lambda c: hub(c).update(container_name='rpgplat-rpg-hub-1'),
        'volume de la production': lambda c: c['volumes']['hub_data'].update(name='rpgplat_hub_data'),
        'volume externe': lambda c: c['volumes']['hub_data'].update(external=True),
        'volume driver_opts': lambda c: c['volumes']['hub_data'].update(
            driver_opts={'type': 'none', 'o': 'bind', 'device': str(outside)}),
        'volume non déclaré': lambda c: hub(c)['volumes'].append(
            {'type': 'volume', 'source': 'rpgplat_postgres_data', 'target': '/x'}),
        'image de la production construite': lambda c: hub(c).update(image='rpgplat-hub:1.4.0'),
        'image de la production tirée': lambda c: c['services']['rpg-postgres'].update(image='rpgplat-hub:latest'),
        'Traefik domaine de la production': lambda c: hub(c)['labels'].update(
            {'traefik.http.routers.rpgplat-preprod-rpg-hub.rule': 'Host(`hub.jdr.yvenat.eu`)'}),
        'Traefik règle élargie': lambda c: hub(c)['labels'].update(
            {'traefik.http.routers.rpgplat-preprod-rpg-hub.rule': f'Host(`hub.{DOMAIN}`) || PathPrefix(`/`)'}),
        'Traefik sans parenthèses': lambda c: hub(c)['labels'].update(
            {'traefik.http.routers.rpgplat-preprod-rpg-hub.rule':
                 f'Host(`hub.{DOMAIN}`) && Path(`/a`) || PathPrefix(`/`)'}),
        'Traefik HostRegexp': lambda c: hub(c)['labels'].update(
            {'traefik.http.routers.rpgplat-preprod-rpg-hub.rule': 'HostRegexp(`.*`)'}),
        'Traefik routeur de la production': lambda c: hub(c)['labels'].update(
            {'traefik.http.routers.rpgplat-rpg-hub.rule': f'Host(`hub.{DOMAIN}`)'}),
        'Traefik TCP': lambda c: hub(c)['labels'].update({'traefik.tcp.routers.rpgplat-preprod-x.rule': 'HostSNI(`*`)'}),
        'Traefik autre réseau': lambda c: hub(c)['labels'].update({'traefik.docker.network': 'rpgplat_db'}),
        'étiquette compose': lambda c: hub(c)['labels'].update({'com.docker.compose.project': 'rpgplat'}),
        'autre projet': lambda c: c.update(name='rpgplat'),
        'clé inconnue': lambda c: hub(c).update(sysctls={'net.ipv4.ip_forward': '1'}),
        # Revue de sécurité du lot 1
        'montage permis mais en écriture': lambda c: hub(c)['volumes'][1].pop('read_only'),
        'montage créé par Docker': lambda c: hub(c)['volumes'][1].update(bind={'create_host_path': True}),
        'propagation de montage': lambda c: hub(c)['volumes'][1].update(bind={'propagation': 'rshared'}),
        'sauvegardes montées': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / 'backups'), 'target': '/b', 'read_only': True}),
        'contexte de construction monté': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / '.build/rpg-hub'), 'target': '/b', 'read_only': True}),
        'alias sur le réseau Traefik': lambda c: hub(c)['networks'].update(proxy={'aliases': ['hub.jdr.yvenat.eu']}),
        'adresse fixe': lambda c: hub(c)['networks'].update(proxy={'ipv4_address': '172.18.0.2'}),
        'Traefik Rule en majuscule': lambda c: hub(c)['labels'].update(
            {'traefik.http.routers.rpgplat-preprod-rpg-hub.Rule': 'Host(`hub.jdr.yvenat.eu`)'}),
        'Traefik préfixe en majuscule': lambda c: hub(c)['labels'].update(
            {'Traefik.http.routers.rpgplat-preprod-x.rule': 'Host(`hub.jdr.yvenat.eu`)'}),
        'image de la production par registre': lambda c: c['services']['rpg-postgres'].update(
            image='docker.io/library/rpgplat-hub:1.4.0'),
        'image par empreinte': lambda c: c['services']['rpg-postgres'].update(image='sha256:' + 'a' * 64),
        'Dockerfile qui lit une image de la production': lambda c: hub(c)['build'].update(
            dockerfile_inline='FROM rpgplat-hub:1.4.0\n'),
        'Dockerfile COPY --from empreinte': lambda c: hub(c)['build'].update(
            dockerfile_inline='FROM scratch\nCOPY --from=sha256:' + 'b' * 64 + ' / /\n'),
        'include': lambda c: c.update(include=[{'path': 'x.yaml'}]),
        # Re-revue : aucun chemin versionné de la préprod n'est monté, même permis autrefois ; aucun $ non doublé
        'chemin versionné de la préprod': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / 'deploy/postgres/init'), 'target': '/i', 'read_only': True}),
        'hub-identity dans la préprod': lambda c: hub(c)['volumes'].append(
            {'type': 'bind', 'source': str(root / '.local/hub-identity/table'), 'target': '/i', 'read_only': True}),
        'lien vers un montage permis': lambda c: (Path(root / 'deploy/lien-binds').symlink_to(root.parent / 'binds/postgres-init'),
            hub(c)['volumes'].append({'type': 'bind', 'source': str(root / 'deploy/lien-binds'), 'target': '/i',
                                       'read_only': True})),
        '$ non doublé': lambda c: hub(c).update(environment={'X': '${HOME}'}),
        '$ non doublé dans une étiquette': lambda c: hub(c)['labels'].update(
            {'traefik.http.routers.rpgplat-preprod-rpg-hub.rule': 'Host(`hub.' + DOMAIN + '`)${X:+ || PathPrefix(`/`)}'}),
        'clé de projet inconnue': lambda c: c.update(models={'m': {}}),
    }
    return cases


def test_every_a17_case_is_refused(preprod):
    root, outside = preprod
    for case, change in mutate(root, outside).items():
        config = copy.deepcopy(base(root))
        change(config)
        assert errors(config, root), case


def test_a_symlinked_preprod_root_is_resolved(preprod, tmp_path):
    root, _ = preprod
    alias = tmp_path / 'alias'
    alias.symlink_to(root)
    assert errors(base(root), alias) == []


def test_command_line_exit_codes(preprod, capsys):
    root, outside = preprod
    args = ['--root', str(root), '--project', PROJECT, '--domain', DOMAIN, '--binds-root', str(root.parent / 'binds')]
    assert guard.main(args, stdin=_io(json.dumps(base(root)))) == 0
    bad = base(root)
    bad['services']['rpg-hub']['privileged'] = True
    assert guard.main(args, stdin=_io(json.dumps(bad))) == 1
    assert 'refus : rpg-hub : clé privileged non permise' in capsys.readouterr().out
    assert guard.main(args, stdin=_io('pas du json')) == 1


def _io(text):
    import io
    return io.StringIO(text)


@pytest.mark.skipif(not shutil.which('docker') or subprocess.run(['docker', 'compose', 'version'],
                    capture_output=True).returncode, reason='docker compose absent')
def test_the_real_compose_file_passes_the_guard(tmp_path):
    """Le compose.yaml du dépôt, rendu pour la préprod, passe la liste d'autorisations (sinon la préprod ne démarre plus)."""
    root = tmp_path / 'preprod'
    root.mkdir()
    shutil.copy(ROOT / 'compose.yaml', root)
    shutil.copytree(ROOT / 'deploy/postgres', root / 'deploy/postgres')
    binds = tmp_path / 'binds'
    shutil.copytree(ROOT / 'deploy/postgres/init', binds / 'postgres-init')
    for svc in ('table', 'codex', 'characters', 'media'):
        (binds / 'hub-identity' / svc).mkdir(parents=True)
    for svc in ('hub', 'media', 'gm-agents'):
        (binds / 'provider-key' / svc).mkdir(parents=True)
    for repo in ('rpg-hub', 'rpg-rules', 'rpg-media', 'rpg-characters', 'rpg-codex', 'rpg-gm-agents', 'rpg-table',
                 'rpg-sante'):
        (root / '.build' / repo).mkdir(parents=True)
        (root / '.build' / repo / 'Dockerfile').write_text('FROM scratch\n')
    env = re.sub(r'(?m)^([A-Z][A-Z0-9_]*)=$', r'\1=essai', (ROOT / '.env.example').read_text())
    env += f'\nRPG_IMAGE_TAG=preprod\nPLATFORM_DOMAIN={DOMAIN}\nPOSTGRES_INIT_DIRECTORY={binds}/postgres-init\n'
    env += ''.join(f'{k}={binds}/hub-identity/{v}\n' for k, v in (
        ('MEDIA_HUB_TOKEN_DIRECTORY', 'media'), ('TABLE_HUB_SECRET_DIRECTORY', 'table'),
        ('CODEX_HUB_SECRET_DIRECTORY', 'codex'), ('CHARACTERS_HUB_SECRET_DIRECTORY', 'characters')))
    env += f'HUB_PROVIDER_KEY_DIRECTORY={binds}/provider-key/hub\nMEDIA_PROVIDER_KEY_DIRECTORY={binds}/provider-key/media\n'
    env += f'GM_AGENTS_PROVIDER_KEY_DIRECTORY={binds}/provider-key/gm-agents\n'
    (root / '.env').write_text(env)
    assert guard.check_sources([root / 'compose.yaml']) == []
    done = subprocess.run(['docker', 'compose', '-p', PROJECT, '-f', 'compose.yaml', 'config', '--format', 'json'],
                          cwd=root, capture_output=True, text=True,
                          env={**os.environ, 'RPG_CONTEXT_ROOT': str(root / '.build'), 'COMPOSE_PROJECT_NAME': PROJECT})
    assert done.returncode == 0, done.stderr[-2000:]
    assert errors(json.loads(done.stdout), root) == []


def test_source_files_that_would_read_another_file_are_refused(tmp_path):
    for text in ('include:\n  - x.yaml\n', 'services:\n  a:\n    env_file: /home/x/.env\n',
                 'services: {a: {extends: {file: b.yaml, service: b}}}\n', 'services:\n  a:\n    "label_file": x\n'):
        path = tmp_path / 'c.yaml'
        path.write_text(text)
        assert guard.check_sources([path]), text


@pytest.mark.parametrize('allowed', [True, False, 'lien'])
def test_platform_sh_guards_compose_before_starting_anything(tmp_path, allowed):
    """RPG_AGENT_GUARD=1 (commande restreinte) : `platform.sh run` lit la configuration et s'arrête (code 5) si elle est
    refusée, sans aucun appel compose qui démarre quelque chose."""
    root = tmp_path / 'preprod'
    root.mkdir()
    for name in ('compose.yaml', '.env.example'):
        shutil.copy(ROOT / name, root)
    shutil.copytree(ROOT / 'docs', root / 'docs')
    shutil.copytree(ROOT / 'scripts', root / 'scripts')
    (root / '.env').write_text(f'RPG_IMAGE_TAG=preprod\nPLATFORM_DOMAIN={DOMAIN}\n')
    (root / 'deploy').mkdir()
    for repo in ['.'] + ['rpg-rules', 'rpg-media', 'rpg-characters', 'rpg-codex', 'rpg-gm-agents', 'rpg-hub', 'rpg-table']:
        (root / repo).mkdir(exist_ok=True)
        subprocess.run(['git', '-C', str(root / repo), 'init', '-q'], check=True)
    for sub in ('postgres-init', 'hub-identity/table'):
        (tmp_path / 'binds' / sub).mkdir(parents=True)
    config = base(root)
    if allowed is False:
        config['services']['rpg-hub']['volumes'].append({'type': 'bind', 'source': '/', 'target': '/hote'})
    (tmp_path / 'config.json').write_text(json.dumps(config))
    (root / '.build/rpg-hub').mkdir(parents=True, exist_ok=True)
    (root / '.build/rpg-hub/Dockerfile').write_text('FROM scratch\n')
    if allowed == 'lien':  # posé par un commit de main : refus avant tout appel à compose
        (root / 'backups').symlink_to(tmp_path)
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    (bin_dir / 'docker').write_text(f'''#!/bin/sh
case " $* " in
  *" config "*) cat {tmp_path / 'config.json'} ;;
  *" info"*) exit 0 ;;
  *) echo "$*" >> {tmp_path / 'docker.log'} ;;
esac
''')
    (bin_dir / 'docker').chmod(0o755)
    env = {**os.environ, 'PATH': f'{bin_dir}:{os.environ["PATH"]}', 'RPG_AGENT_GUARD': '1',
           'RPG_PLATFORM_ROOT': str(root), 'RPG_AGENT_BINDS_ROOT': str(tmp_path / 'binds'), 'RPG_AGENT_PROXY_NETWORK': 'proxy-rpg'}
    done = subprocess.run([str(ROOT / 'scripts/platform.sh'), '-p', PROJECT, 'run', '--rm', '--no-deps', 'rpg-hub', 'true'],
                          env=env, capture_output=True, text=True)
    calls = (tmp_path / 'docker.log').read_text() if (tmp_path / 'docker.log').exists() else ''
    if allowed == 'lien':
        assert done.returncode == 5 and 'lien symbolique' in done.stderr and calls == ''
    elif allowed:
        assert done.returncode == 0, done.stderr
        # CE rendu contrôlé est lancé, pas compose.yaml (relu par compose, il pourrait avoir changé entre-temps)
        assert re.search(r'compose -p rpgplat-preprod --project-directory \S+ -f \S+/compose\.json run --rm --no-deps rpg-hub true',
                         calls), calls
        assert '-f compose.yaml run' not in calls
    else:
        assert done.returncode == 5, done.stderr
        assert 'refus : rpg-hub : montage /' in done.stderr and calls == ''


@pytest.mark.parametrize('plant', ['lien versionné', 'fichier versionné sous .local', 'lien sous backups'])
def test_guard_paths_refuses_what_root_would_write_through(tmp_path, plant):
    """Re-revue : root écrit sous .local et backups ; un lien versionné (recréé par checkout) y mènerait hors de la préprod."""
    root = tmp_path / 'preprod'
    shutil.copytree(ROOT / 'scripts', root / 'scripts')
    (root / '.env').write_text(f'RPG_IMAGE_TAG=preprod\nPLATFORM_DOMAIN={DOMAIN}\n')
    for repo in ['.'] + ['rpg-rules', 'rpg-media', 'rpg-characters', 'rpg-codex', 'rpg-gm-agents', 'rpg-hub', 'rpg-table']:
        (root / repo).mkdir(exist_ok=True)
        subprocess.run(['git', '-C', str(root / repo), 'init', '-q'], check=True)
    (root / 'backups').mkdir()
    if plant == 'lien versionné':
        (root / 'rpg-hub/x').symlink_to('/etc')
        subprocess.run(['git', '-C', str(root / 'rpg-hub'), 'add', 'x'], check=True)
    elif plant == 'fichier versionné sous .local':
        (root / '.local').mkdir()
        (root / '.local/preprod-comptes.tmp').write_text('x')
        subprocess.run(['git', '-C', str(root), 'add', '-f', '.local/preprod-comptes.tmp'], check=True)
    else:
        (root / 'backups/rpgplat-preprod-20991231T000000').symlink_to(tmp_path)
    env = {**os.environ, 'RPG_AGENT_GUARD': '1', 'RPG_PLATFORM_ROOT': str(root)}
    done = subprocess.run([str(ROOT / 'scripts/platform.sh'), '-p', PROJECT, 'ps'], env=env, capture_output=True, text=True)
    assert done.returncode == 5 and 'à examiner par Julien' in done.stderr, done.stderr


def _relais(config, aliases, service='rpg-relais', net='proxy'):
    config['services'][service] = {'image': 'rpgplat-sante:preprod', 'networks': {net: {'aliases': aliases}},
                                   'security_opt': ['no-new-privileges:true'], 'cap_drop': ['ALL']}
    return config


def test_the_internal_relay_may_carry_the_preprod_service_names(preprod):
    """Relais interne (YVE-540) : seule exception aux alias, les noms des sept services de la préprod."""
    root, _ = preprod
    names = [f'{s}.{DOMAIN}' for s in guard.RELAIS_SERVICES]
    assert errors(_relais(base(root), names), root) == []
    for aliases, service, net in (
            (['hub.jdr.yvenat.eu'], 'rpg-relais', 'proxy'),            # nom de la production : détournement
            (names + [f'autre.{DOMAIN}'], 'rpg-relais', 'proxy'),      # nom hors des sept services
            ([], 'rpg-relais', 'proxy'),
            (names, 'rpg-hub', 'proxy'),                                # autre service
            (names, 'rpg-relais', 'db')):                               # autre réseau
        config = base(root)
        if service == 'rpg-hub':
            config['services']['rpg-hub']['networks']['proxy'] = {'aliases': aliases}
        else:
            _relais(config, aliases, service, net)
        assert any('réglages du réseau' in e for e in errors(config, root)), (aliases, service, net)
    config = _relais(base(root), names)
    config['services']['rpg-relais']['networks']['proxy']['ipv4_address'] = '172.20.0.9'
    assert errors(config, root) != []
