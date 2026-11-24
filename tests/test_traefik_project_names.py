"""Render real Compose files with disposable public values; never contact Docker."""
import json
import os
from pathlib import Path
import re
import subprocess

import pytest

ROOT = Path(__file__).parents[1]


def render(project, local=False):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(('COMPOSE_', 'TRAEFIK_', 'LOGIN_RATE_', 'PLATFORM_'))}
    env.update(COMPOSE_PROJECT_NAME=project, PLATFORM_DOMAIN='review.invalid',
               TRAEFIK_NETWORK=project + '-proxy')
    # Required secrets are synthetic and never printed or persisted.
    env.update({key: 'unused-review-value' for key in
                re.findall(r'\$\{([A-Z_]+):\?', (ROOT / 'compose.yaml').read_text())
                if key != 'COMPOSE_PROJECT_NAME'})
    command = ['docker', 'compose', '--env-file', '/dev/null', '-p', project,
               '-f', str(ROOT / 'compose.yaml')]
    if local:
        command += ['-f', str(ROOT / 'compose.local.yaml')]
    result = subprocess.run(command + ['config', '--format', 'json'], env=env,
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, 'Compose rendering failed with synthetic configuration'
    return json.loads(result.stdout)


def resources(config, project):
    names = set()
    for service in config['services'].values():
        labels = service.get('labels', {})
        for key, value in labels.items():
            match = re.fullmatch(r'traefik\.http\.(routers|services|middlewares)\.([^.]+)\.(.+)', key)
            if not match:
                continue
            kind, name, option = match.groups()
            assert name.startswith(project + '-'), key
            assert '${' not in key
            names.add((kind, name))
            if kind == 'routers' and option == 'service':
                assert ('services', value) in all_names(config)
            if kind == 'routers' and option == 'middlewares':
                assert all(('middlewares', ref) in all_names(config) for ref in value.split(','))
    return names


def all_names(config):
    return {(match[1], match[2]) for service in config['services'].values()
            for key in service.get('labels', {})
            if (match := re.match(r'traefik\.http\.(routers|services|middlewares)\.([^.]+)\.', key))}


def test_production_and_local_names_are_disjoint_and_references_resolve():
    prod = render('review-production')
    local = render('review-local', local=True)
    prod_names = resources(prod, 'review-production')
    test_names = resources(local, 'review-local')
    assert prod_names and test_names and prod_names.isdisjoint(test_names)
    assert len(prod_names) == len(test_names)
    assert any('review-local' in arg for arg in local['services']['traefik-test']['command']
               if 'constraints' in arg)
    assert local['services']['traefik-test']['ports'][0]['host_ip'] == '127.0.0.1'


@pytest.mark.parametrize('local', [False, True])
def test_router_parameters_remain_valid_after_namespacing(local):
    project = 'review-parameters'
    config = render(project, local)
    for name, service in config['services'].items():
        labels = service.get('labels', {})
        if labels.get('traefik.enable') != 'true':
            continue
        prefix = f'traefik.http.'
        router = prefix + f'routers.{project}-{name}'
        middleware = prefix + f'middlewares.{project}-{name}'
        assert labels[router + '.tls'] == 'true'
        assert labels[router + '.entrypoints'] == 'websecure'
        assert labels[router + '-http.entrypoints'] == 'web'
        assert labels[middleware + '-https.redirectscheme.scheme'] == 'https'
        assert labels[middleware + '-https.redirectscheme.permanent'] == 'true'
        assert labels[middleware + '-headers.headers.stsSeconds'] == '31536000'
        for option in ('stsIncludeSubdomains', 'contentTypeNosniff', 'frameDeny'):
            assert labels[middleware + '-headers.headers.' + option] == 'true'
        assert labels[middleware + '-headers.headers.referrerPolicy'] == 'strict-origin-when-cross-origin'
        assert labels[prefix + f'services.{project}-{name}.loadbalancer.server.port'] == (
            '8002' if name == 'rpg-characters' else '8000')
    hub = config['services']['rpg-hub']['labels']
    auth = f'traefik.http.routers.{project}-rpg-hub-auth'
    assert hub[auth + '.priority'] == '1000'
    assert 'Path(`/api/v1/auth/login`)' in hub[auth + '.rule']
    rate = f'traefik.http.middlewares.{project}-rpg-hub-ratelimit.ratelimit.'
    assert [hub[rate + option] for option in ('average', 'period', 'burst')] == ['10', '1m', '5']
