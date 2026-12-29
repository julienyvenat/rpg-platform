"""Banc des portraits Nano Banana (YVE-495) : réservation du budget, corps des requêtes, lecture des réponses.

Aucun appel réseau : un faux client rend ce que l'API Gemini rendrait.
"""
import base64
import importlib.util
import io
import json
import sys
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


def test_banc_complet_tient_sous_3_euros():
    total = sum(len(pg.PNJ) * (pg.PROPOSITIONS * pg.cout_majorant(m, False) + len(pg.VARIANTES) * pg.cout_majorant(m, True))
                for m in pg.MODELES)
    assert total < 3


def test_cout_majorant_compte_l_image_de_reference():
    fixe = pg.ENTREE_TEXTE_USD + pg.REFLEXION_USD
    assert pg.cout_majorant('gemini-nano-banana-3', reference=False) == pytest.approx(0.0336 + fixe)
    assert pg.cout_majorant('gemini-3-pro-image', reference=True) == pytest.approx(0.134 + fixe + pg.ENTREE_IMAGE_USD)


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


def test_banc_s_arrete_au_plafond(tmp_path):
    appels = []

    def faux_client(modele, corps):
        appels.append((modele, corps))
        return reponse()

    budget = pg.Budget(plafond_eur=0.5, usd_vers_eur=1.0)
    lignes = pg.lancer(faux_client, budget, tmp_path, modeles=['gemini-3-pro-image'])
    # 0,5 € ne paie que 3 images Pro (0,155 à 0,158 chacune) : la 4e est refusée avant l'appel.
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
                       'detail': 'RuntimeError : HTTP 400 : requête invalide'}]
    assert (tmp_path / 'neuf').is_dir()


CLE = 'AIza-test-' + 'x' * 29  # gitleaks:allow


def test_cle_en_en_tete_jamais_dans_l_url_ni_les_resultats(tmp_path, monkeypatch):
    vues = []

    class Reponse(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def faux_urlopen(requete, timeout):
        vues.append(requete)
        return Reponse(json.dumps(reponse()).encode())

    monkeypatch.setattr(pg.urllib.request, 'urlopen', faux_urlopen)
    monkeypatch.setenv('GEMINI_API_KEY', CLE)
    monkeypatch.setattr(sys, 'argv', ['banc', '--sortie', str(tmp_path), '--plafond-eur', '0.2'])
    assert pg.main() == 1  # 0,2 € ne paie pas tout le banc
    assert vues and all(r.get_header('X-goog-api-key') == CLE and CLE not in r.full_url for r in vues)
    ecrit = (tmp_path / 'resultats.json').read_text()
    assert CLE not in ecrit


def test_plafond_cumule_entre_deux_lancements(tmp_path, monkeypatch):
    appels = []
    monkeypatch.setattr(pg, 'client_gemini', lambda cle: lambda modele, corps: appels.append(1) or reponse())
    monkeypatch.setenv('GEMINI_API_KEY', CLE)
    monkeypatch.setattr(sys, 'argv', ['banc', '--sortie', str(tmp_path), '--plafond-eur', '0.2'])
    pg.main()
    premier = len(appels)
    pg.main()
    assert premier > 0 and len(appels) == premier
    assert json.loads((tmp_path / 'resultats.json').read_text())['reserve_eur'] <= 0.2


def test_reponse_illisible_ecrit_quand_meme_les_resultats(tmp_path, monkeypatch):
    def illisible(modele, corps):
        raise json.JSONDecodeError('coupé', '', 0)

    monkeypatch.setattr(pg, 'client_gemini', lambda cle: illisible)
    monkeypatch.setenv('GEMINI_API_KEY', CLE)
    monkeypatch.setattr(sys, 'argv', ['banc', '--sortie', str(tmp_path)])
    assert pg.main() == 1
    lignes = json.loads((tmp_path / 'resultats.json').read_text())['images']
    assert [ligne['statut'] for ligne in lignes] == ['echec']
