"""La surcharge de la démo en préprod active les médias de la préparation comme la pile de la CI (YVE-289)."""
from pathlib import Path
import re

import yaml

ROOT = Path(__file__).parents[1]
OVERLAY = yaml.safe_load((ROOT / 'deploy/preprod/recette-demo.yaml').read_text())['services']['rpg-gm-agents']['environment']
STACK = (ROOT / 'recette/support/stack.py').read_text()


def stack_value(name):
    match = re.search(rf'"{name}": "([^"]+)"', STACK)
    assert match, name
    return match.group(1)


def test_preparer_media_on_like_the_ci_stack():
    # Sans les médias, l'image et la musique de la scène du quai restent « en cours » : la scène n'est jamais prête.
    assert OVERLAY['GM_AGENTS_PREPARER_MEDIA'] == stack_value('GM_AGENTS_PREPARER_MEDIA') == 'on'
    for name in ('GM_AGENTS_PREPARER_SPEECH_PROVIDER', 'GM_AGENTS_PREPARER_IMAGE_PROVIDER'):
        assert OVERLAY[name] == stack_value(name), name


def test_preprod_uses_fake_providers_only():
    # Aucun coût ni banque réelle en préprod : fournisseurs factices de rpg-media (fixtures).
    assert {OVERLAY[n] for n in ('GM_AGENTS_PREPARER_SPEECH_PROVIDER', 'GM_AGENTS_PREPARER_IMAGE_PROVIDER',
                                 'GM_AGENTS_PREPARER_SOUND_PROVIDER')} == {'fake-speech', 'fake-image', 'fake-sound-bank'}
    assert OVERLAY['LLM_PROVIDER'] == 'fake'


def test_player_projection_on_for_the_notebook_passage():
    # Carnet du joueur (YVE-402) : sans la projection joueur du codex, gm-agents n'écrit aucune entrée automatique.
    assert OVERLAY['GM_AGENTS_CODEX_PLAYER_VIEW'] == 'projection'
    claude = yaml.safe_load((ROOT / 'deploy/preprod/recette-claude.yaml').read_text())['services']['rpg-gm-agents']
    assert claude['environment']['GM_AGENTS_CODEX_PLAYER_VIEW'] == 'projection'
    assert "'GM_AGENTS_CODEX_PLAYER_VIEW': 'projection'" in (ROOT / 'scripts/recette-demo.py').read_text()
