"""Banc des portraits Nano Banana (YVE-495) : réservation du budget, corps des requêtes, lecture des réponses.

Aucun appel réseau : un faux client rend ce que l'API Gemini rendrait.
"""
import base64
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location('portraits_gemini', ROOT / 'bench/portraits_gemini.py')
pg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pg)

PNG = b'\x89PNG\r\n\x1a\nfaux'


def reponse(png=PNG):
    return {'candidates': [{'content': {'parts': [{'text': 'voici'},
                                                  {'inlineData': {'mimeType': 'image/png',
                                                                  'data': base64.b64encode(png).decode()}}]}}],
            'usageMetadata': {'promptTokenCount': 12, 'candidatesTokenCount': 1120}}


def test_budget_refuse_avant_de_depasser():
    budget = pg.Budget(plafond_eur=0.30, usd_vers_eur=1.0)
    budget.reserver(0.136)
    budget.reserver(0.136)
    with pytest.raises(pg.BudgetEpuise):
        budget.reserver(0.136)
    assert budget.reserve_eur == pytest.approx(0.272)


def test_cout_majorant_compte_l_image_de_reference():
    assert pg.cout_majorant('gemini-nano-banana-3', reference=False) == pytest.approx(0.0336 + pg.ENTREE_TEXTE_USD)
    assert pg.cout_majorant('gemini-3-pro-image', reference=True) == pytest.approx(
        0.134 + pg.ENTREE_TEXTE_USD + pg.ENTREE_IMAGE_USD)


def test_modele_hors_table_refuse():
    with pytest.raises(KeyError):
        pg.cout_majorant('gemini-inconnu', reference=False)


def test_corps_portrait_cadre_en_buste_au_format_3_4():
    corps = pg.corps_requete('nain barbu', reference=None)
    texte = corps['contents'][0]['parts'][0]['text']
    assert 'nain barbu' in texte and 'full face' in texte
    assert corps['generationConfig']['imageConfig'] == {'aspectRatio': '3:4', 'imageSize': '1K'}
    assert corps['generationConfig']['responseModalities'] == ['IMAGE']
    assert len(corps['contents'][0]['parts']) == 1


def test_corps_variante_joint_le_portrait_de_reference():
    corps = pg.corps_requete('wearing a red hood', reference=PNG)
    parts = corps['contents'][0]['parts']
    assert parts[0]['inlineData'] == {'mimeType': 'image/png', 'data': base64.b64encode(PNG).decode()}
    assert 'wearing a red hood' in parts[1]['text'] and 'same' in parts[1]['text'].lower()


def test_image_lue_dans_la_reponse():
    assert pg.image_de(reponse()) == PNG


def test_reponse_sans_image_est_un_echec():
    with pytest.raises(pg.SansImage):
        pg.image_de({'candidates': [{'content': {'parts': [{'text': 'refus'}]}, 'finishReason': 'SAFETY'}]})


def test_banc_s_arrete_au_plafond_et_n_ecrit_jamais_la_cle(tmp_path):
    appels = []

    def faux_client(modele, corps):
        appels.append((modele, corps))
        return reponse()

    budget = pg.Budget(plafond_eur=0.5, usd_vers_eur=1.0)
    lignes = pg.lancer(faux_client, budget, tmp_path, modeles=['gemini-3-pro-image'])
    # 0,5 € ne paie que 3 images Pro (0,136 à 0,138 chacune) : la 4e est refusée avant l'appel.
    assert len(appels) == 3
    assert [ligne['statut'] for ligne in lignes].count('budget_epuise') >= 1
    assert all(ligne['statut'] in ('ok', 'budget_epuise') for ligne in lignes)
    assert sorted(p.name for p in (tmp_path / 'gemini-3-pro-image').iterdir())[:1] == ['nain-1.png']


def test_variantes_partent_du_portrait_1(tmp_path):
    appels = []

    def faux_client(modele, corps):
        appels.append(corps)
        return reponse(PNG + str(len(appels)).encode())

    pg.lancer(faux_client, pg.Budget(plafond_eur=3, usd_vers_eur=1.0), tmp_path, modeles=['gemini-nano-banana-3'])
    assert len(appels) == len(pg.PNJ) * (pg.PROPOSITIONS + len(pg.VARIANTES))
    premier = base64.b64encode(PNG + b'1').decode()
    variantes = [c for c in appels if len(c['contents'][0]['parts']) == 2]
    assert len(variantes) == len(pg.PNJ) * len(pg.VARIANTES)
    assert variantes[0]['contents'][0]['parts'][0]['inlineData']['data'] == premier


def test_premier_echec_arrete_le_banc(tmp_path):
    appels = []

    def faux_client(modele, corps):
        appels.append(modele)
        raise RuntimeError('HTTP 400 : requête invalide')

    budget = pg.Budget(plafond_eur=3, usd_vers_eur=1.0)
    lignes = pg.lancer(faux_client, budget, tmp_path / 'neuf', modeles=pg.MODELES)
    assert len(appels) == 1
    assert lignes == [{'modele': 'gemini-nano-banana-3', 'image': 'nain-1', 'reference': False, 'statut': 'echec',
                       'detail': 'HTTP 400 : requête invalide'}]
    assert (tmp_path / 'neuf').is_dir()
