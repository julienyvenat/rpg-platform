"""Banc des portraits gratuits (YVE-495) : SD 1.5 et FLUX.2 klein sur la GTX 1080, FLUX.2 klein sur Cloudflare."""

import base64
import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'bench' / 'gpu'))
sys.path.insert(0, str(ROOT / 'bench'))

from gpubench import ident_config as ic, ident_run, portrait_config as pc  # noqa: E402
import portraits_cloudflare as cf  # noqa: E402


def _png(size=(768, 1024)) -> bytes:
    Image = pytest.importorskip('PIL.Image')
    tampon = io.BytesIO()
    Image.new('RGB', size, (90, 60, 40)).save(tampon, format='PNG')
    return tampon.getvalue()


def test_plan_deux_prompts_deux_graines_deux_variantes_par_pnj():
    plan = pc.plan()
    assert len(plan) == len(pc.NPCS) * len(pc.PROMPT_KINDS) * (len(pc.SEEDS) + len(pc.VARIANTS)) == 16
    noms = [item['name'] for item in plan]
    for item in plan:
        if item['variant']:
            # La variante part du portrait de la 1re graine, fait avant elle.
            assert item['reference'] == f"{item['npc']}-{item['kind']}-seed{pc.SEEDS[0]}"
            assert noms.index(item['reference']) < noms.index(item['name'])


def test_prompt_court_est_celui_du_26_12_et_le_riche_cadre_le_buste():
    nain = pc.NPCS[0]
    assert pc.prompt(nain, 'short') == f'{ic.PORTRAITS[0]["prompt"]}, {ic.PORTRAIT_STYLE}'
    riche = pc.prompt(nain, 'rich')
    for attendu in ('years old', 'skin', 'apron', 'expression', 'light', 'Head and shoulders', 'full face',
                    'neutral', 'fantasy'):
        assert attendu in riche


def test_memes_prompts_pour_tous_les_moteurs():
    portraits = [i for i in pc.plan() if not i['variant']]
    assert [pc.text_for(i, 'sd15') for i in portraits] == [pc.text_for(i, 'flux2') for i in portraits]


def test_variante_sd15_en_image_a_image():
    recette = pc.sd15_workflow('dwarf, red hood', 11, 'nain-short-capuche-rouge', 'nain-short-seed11_00001_.png')
    assert '4' not in recette and recette['8']['inputs']['image'] == 'nain-short-seed11_00001_.png'
    assert recette['5']['inputs']['latent_image'] == ['9', 0] and recette['5']['inputs']['denoise'] == 0.6
    assert recette['2']['inputs']['text'] == 'dwarf, red hood'


def test_flux_texte_vers_image_d_apres_le_modele_officiel():
    recette = pc.flux_workflow('dwarf', 22, 'nain-rich-seed22')
    assert recette['1']['inputs'] == {'unet_name': 'flux-2-klein-4b-fp8.safetensors', 'weight_dtype': 'default'}
    assert recette['2']['inputs']['clip_name'] == Path(pc.FLUX2_KLEIN['text_encoder_file']).name
    assert recette['2']['inputs']['type'] == 'flux2' and recette['9']['inputs']['noise_seed'] == 22
    assert recette['7']['inputs']['steps'] == 4 and recette['10']['inputs']['cfg'] == 1.0
    assert not any(node['class_type'] == 'LoadImage' for node in recette.values())
    assert json.loads(json.dumps(recette)) == recette


def test_flux_variante_joint_le_portrait_aux_deux_conditionnements():
    recette = pc.flux_workflow('edit', 11, 'v', 'nain-rich-seed11_00001_.png')
    assert recette['14']['inputs']['image'] == 'nain-rich-seed11_00001_.png'
    assert recette['10']['inputs']['positive'] == ['16', 0] and recette['10']['inputs']['negative'] == ['17', 0]
    assert recette['16']['inputs']['latent'] == recette['17']['inputs']['latent'] == ['15', 0]


def test_cas_portraits_dans_l_etape_comfy():
    assert [c['id'] for c in pc.CASES] == ident_run.STAGES['comfy'][1:]
    assert pc.FLUX2_KLEIN['license'] == 'apache-2.0'
    for cle in ('diffusion_revision', 'support_revision', 'text_encoder_revision'):
        assert len(pc.FLUX2_KLEIN[cle]) == 40


def test_etape_comfy_simulee_ecrit_le_rapport_des_portraits(tmp_path):
    assert ident_run.main(['--simulate', '--only', 'comfy', '--out', str(tmp_path)]) == 0
    rapport = json.loads((tmp_path / 'rapport-identite.json').read_text(encoding='utf-8'))
    assert [m['id'] for m in rapport['portraits']] == [c['id'] for c in pc.CASES]
    assert all(m['images_ok'] == m['images'] == 16 for m in rapport['portraits'])
    texte = (tmp_path / 'rapport-portraits.md').read_text(encoding='utf-8')
    assert 'portraits-flux2-klein-fp8' in texte and 'Encodeur' in texte
    assert not [p for p in tmp_path.rglob('*') if p.suffix == '.png']


# --- Cloudflare ------------------------------------------------------------------------------------------------------


def test_neurons_d_un_portrait_et_d_une_variante():
    assert cf.neurons(768, 1024, None) == 105  # sous 1 Mpx : facturé 1 Mpx
    assert cf.neurons(768, 1024, (383, 511)) == 109


def test_banc_complet_tient_dans_le_gratuit_du_jour():
    total = sum(cf.neurons(768, 1024, (383, 511) if i['variant'] else None) for i in pc.plan())
    assert total <= cf.PLAFOND_NEURONS < cf.GRATUIT_PAR_JOUR


def test_plafond_au_dela_du_gratuit_refuse():
    with pytest.raises(ValueError):
        cf.Budget(cf.GRATUIT_PAR_JOUR + 1)


def test_reference_reduite_sous_512_px():
    _, taille = cf.reduire(_png())
    assert max(taille) < 512 and taille == (383, 511)


def test_formulaire_multipart_avec_image_de_reference():
    corps, type_contenu = cf.formulaire({'prompt': 'edit', 'seed': '11'}, b'PNGDATA')
    limite = type_contenu.split('boundary=')[1]
    assert type_contenu.startswith('multipart/form-data') and corps.endswith(f'--{limite}--\r\n'.encode())
    assert b'name="prompt"\r\n\r\nedit' in corps and b'name="input_image_0"' in corps and b'PNGDATA' in corps
    assert b'input_image_0' not in cf.formulaire({'prompt': 'p'}, None)[0]


@pytest.fixture(autouse=True)
def sans_pillow(request, monkeypatch):
    """Pillow n'est pas dans la CI : seule la réduction elle-même est testée avec lui."""
    if request.node.name != 'test_reference_reduite_sous_512_px':
        monkeypatch.setattr(cf, 'reduire', lambda png: (b'REF', (383, 511)))


class FauxClient:
    def __init__(self, echec_a=None):
        self.appels = []
        self.echec_a = echec_a

    def __call__(self, corps, type_contenu):
        self.appels.append(corps)
        if self.echec_a is not None and len(self.appels) == self.echec_a:
            raise RuntimeError('HTTP 429 : 4006 daily free allocation exceeded')
        return {'success': True, 'result': {'image': base64.b64encode(b'PNG').decode()}}


def test_banc_cloudflare_fait_les_16_images(tmp_path):
    client = FauxClient()
    lignes = cf.lancer(client, cf.Budget(cf.PLAFOND_NEURONS), tmp_path)
    assert [ligne['statut'] for ligne in lignes] == ['ok'] * 16 and len(client.appels) == 16
    variantes = [c for c in client.appels if b'input_image_0' in c]
    assert len(variantes) == 8 and all(b'The same person as in the reference image' in c for c in variantes)
    assert len(list(tmp_path.glob('*.png'))) == 16


def test_premier_echec_arrete_sans_relance(tmp_path):
    client = FauxClient(echec_a=2)
    lignes = cf.lancer(client, cf.Budget(cf.PLAFOND_NEURONS), tmp_path)
    assert len(client.appels) == 2 and lignes[-1]['statut'] == 'echec' and '4006' in lignes[-1]['detail']


def test_arret_au_plafond_avant_l_appel(tmp_path):
    client = FauxClient()
    lignes = cf.lancer(client, cf.Budget(300), tmp_path)
    assert len(client.appels) == 2 and lignes[-1]['statut'] == 'budget_epuise'


def test_identifiants_jamais_ecrits_et_plafond_cumule(tmp_path, monkeypatch):
    monkeypatch.setenv('CLOUDFLARE_ACCOUNT_ID', 'compte-secret')
    monkeypatch.setenv('CLOUDFLARE_API_TOKEN', 'jeton-secret')  # gitleaks:allow
    vus = []
    monkeypatch.setattr(cf, 'client_cloudflare', lambda compte, jeton: (vus.append((compte, jeton)), FauxClient())[1])
    monkeypatch.setattr(sys, 'argv', ['banc', '--sortie', str(tmp_path), '--plafond-neurons', '2000'])
    assert cf.main() == 0
    resultats = (tmp_path / 'resultats.json').read_text()
    assert vus == [('compte-secret', 'jeton-secret')] and 'secret' not in resultats
    premier = json.loads(resultats)['reserve_neurons']
    assert cf.main() == 1  # le plafond cumulé arrête le 2e lancement
    assert json.loads((tmp_path / 'resultats.json').read_text())['reserve_neurons'] <= 2000 < 2 * premier


def test_manque_de_memoire_arrete_le_cas_et_garde_les_images_faites(tmp_path):
    from gpubench import ident_case

    class Plein(ident_case.SimEngine):
        appels = 0

        def comfy_run(self, server, recipe):
            self.appels += 1
            if self.appels == 4:  # préchauffage, puis 2 images réussies
                raise RuntimeError('ComfyUI : OutOfMemoryError: CUDA out of memory. Tried to allocate 2.00 GiB')
            return super().comfy_run(server, recipe)

    resultat = ident_case.run_portraits(Plein(), pc.CASES[1], tmp_path)
    assert resultat['status'] == 'oom'
    assert [s['status'] for s in resultat['samples']] == ['ok', 'ok', 'oom']
