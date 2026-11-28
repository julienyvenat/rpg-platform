"""« Claude comme MJ » (lot 2) : la passerelle MCP gm-agents n'est exposée qu'en HTTPS, fermée par défaut, et les
nouvelles routes humaines OAuth du hub passent par la limitation de débit (rendu Compose réel, sans contacter Docker)."""
import re

from tests.test_traefik_project_names import render

PROJECT = 'rpgclaude'


def labels(config, service):
    return config['services'][service]['labels']


def test_gateway_is_closed_by_default_and_https_only():
    config = render(PROJECT)
    gm = config['services']['rpg-gm-agents']
    assert gm['environment']['GM_AGENTS_CLAUDE_PUBLIC_URL'] == ''
    assert gm['environment']['GM_AGENTS_ALLOWED_HOSTS'].split(',')[0] == 'gm-agents.review.invalid'
    routers = labels(config, 'rpg-gm-agents')
    secure = f'traefik.http.routers.{PROJECT}-rpg-gm-agents'
    assert routers[secure+'.tls'] == 'true' and routers[secure+'.entrypoints'] == 'websecure'
    # Le routeur HTTP ne sert jamais l'application : il redirige vers HTTPS.
    assert routers[secure+'-http.middlewares'] == f'{PROJECT}-rpg-gm-agents-https'
    assert routers[f'traefik.http.middlewares.{PROJECT}-rpg-gm-agents-https.redirectscheme.scheme'] == 'https'


def test_hub_claude_oauth_settings_and_rate_limited_human_routes():
    config = render(PROJECT)
    hub = config['services']['rpg-hub']['environment']
    assert hub['HUB_CLAUDE_REDIRECT_HOSTS'] == 'claude.ai,claude.com'
    assert hub['HUB_GM_AGENTS_ORIGIN'] == 'https://gm-agents.review.invalid'
    rule = labels(config, 'rpg-hub')[f'traefik.http.routers.{PROJECT}-rpg-hub-auth.rule']
    paths = set(re.findall(r'Path\(`([^`]+)`\)', rule))
    assert {'/oauth/claude/authorize/confirm', '/oauth/register'} <= paths
    # Le jeton (machine, depuis les serveurs de Claude) n'est pas limité par IP : le hub compte lui-même les échecs.
    assert '/oauth/claude/token' not in paths
