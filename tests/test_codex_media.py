"""Médias du Studio et identités des PNJ (YVE-282) : le codex relaie les imports de portraits et de voix vers rpg-media.
Sans CODEX_MEDIA_ORIGIN, il répond 503 à tout import, avant même d'appeler media (démo de recette du 05/12/2026)."""
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]


def test_codex_reaches_media_through_the_stack_domain():
    env = yaml.safe_load((ROOT / 'compose.yaml').read_text())['services']['rpg-codex']['environment']
    assert env['CODEX_MEDIA_ORIGIN'] == 'https://media.${PLATFORM_DOMAIN}'
    assert env['CODEX_HUB_SECRET_FILE']  # le jeton de service media:prepare vient du secret machine du codex


def grants(text, prefix):
    return [json.loads(found) for found in re.findall(prefix + r"\s+'(\{.*\})'", text)]


def test_the_codex_client_grants_match_what_it_asks_media_for():
    # rpg_codex : PreparedMedia demande media:read + media:prepare (imports, Studio), MediaMaps media:generate + media:read
    # (cartes) ; le hub refuse tout le jeton si un seul scope manque.
    preprod = grants((ROOT / 'docs/deploiement/05-mise-en-preprod.md').read_text(), r'reg codex')
    deployment = grants((ROOT / 'docs/deployment.md').read_text(), r'register-service-client codex[^\n]*\n\s*--grants')
    assert preprod and deployment
    for found in preprod + deployment:
        assert set(found['rpg-media']) == {'media:read', 'media:generate', 'media:prepare'}
