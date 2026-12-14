# Recette du pupitre d'ambiance : partie complète, voix et musique, joueur à distance

CDC « Pupitre d'ambiance » v1.0 (validé le 02/12/2026), lot 5 (YVE-185). La recette joue deux parties du « Phare des
Brumes » sur la vraie pile de [la recette de la préparation](recette-preparation.md) : mêmes services, mêmes données, même
fournisseur factice réactif. Elle suit le parcours du §5, joue les tests du §13 de bout en bout et couvre les critères 1
à 4 du §14. Le critère 5 est la revue indépendante ; la démo de recette a son étape `taverne-pupitre`
([demo-de-recette.md](demo-de-recette.md)).

Code : `recette/test_pupitre_ambiance.py`, un test par étape, dans l'ordre du parcours. Les lots 0 à 4 ont leurs propres
tests dans rpg-media, rpg-codex, rpg-gm-agents et rpg-table (`docs/ambiance.md` de rpg-table, où la lecture audio est
simulée). Ici, un vrai Chromium décode et joue les vrais fichiers de la bibliothèque, servis par les vrais services.

## Réglages propres à cette recette

| Élément | Dans la recette |
|---|---|
| Bibliothèque | La **vraie** bibliothèque libre de rpg-media (lot 0, CC BY 4.0 et CC0) : les fichiers du manifeste sont téléchargés et vérifiés par sha256, comme l'étape `library` de l'image de rpg-media, dans `RECETTE_LIBRARY_DIR` (par défaut `~/.cache/rpg-recette/library`). Le premier téléchargement prend environ 5 min et demande le réseau ; un fichier déjà conforme n'est pas retéléchargé. Sans réseau ni copie conforme, la recette est ignorée. |
| Sources | Ni Home Assistant, ni Music Assistant, ni Deezer : la pile n'en configure aucun (PA-13). |
| Voix | Voix en direct de rpg-media avec `MEDIA_LIVE_SPEECH_PROVIDER=fake-speech` (une tonalité au lieu de Piper). Chromium sans interface n'a pas de voix de navigateur : le repli VOX-2 ne se teste pas ici. |
| Partie au MJ IA | `admin` héberge, `alice` (magicienne) et `dave` (guerrière) jouent. Voix de la séance activée par l'hôte. |
| Partie au MJ humain | `admin` mène depuis sa tablette (1280 × 900), `alice` joue. |
| Écrans | La **télé** rattachée par son code (P-5), 1920 × 1080, son activé d'un geste ; le **téléphone** d'alice, joueuse à distance (390 × 844 tactile, « Ambiance sur cet appareil ») ; la tablette du MJ. |
| Mesures | Chaque page note, avec l'horloge commune `Date.now()`, l'instant où son mixeur change de musique ; le temps que met le gain d'une musique à passer de 5 % à 95 % (fondu) ; le délai de la baisse de la musique sous une voix (gain du ducking sous 30 %) ; la position de lecture de chaque fichier audio (preuve qu'il est vraiment décodé et joué). `wait_for_function` est interdit par la politique de sécurité de la table (CSP sans `unsafe-eval`) : la recette interroge la page par `evaluate`. |
| Réponses écrites d'avance | `support/gm_agents.py` (`op: script`) : le narrateur du MJ IA appelle `set_music_ambiance` ; le directeur de scène répond à la consultation « Scène » du MJ humain. |
| Navigateur | Playwright du Python de la recette et pages du hub construites (`rpg-hub/frontend`, `npm run build`). Variables Playwright du NAS : voir les tests navigateur des services. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_partie_au_mj_ia…` (PA-1, PA-10, PA-13) | Partie au MJ IA lancée, voix activée. Ambiance automatique en narration, musique en lecture, source `library` ; l'hôte ne se voit proposer que la bibliothèque libre. |
| `test_0_la_bibliotheque_relayee…` (critère 4) | Le catalogue relayé par la table est celui du manifeste de rpg-media : licences CC BY 4.0 ou CC0, crédit FR et EN. Le fichier joué a le sha256 dont les droits ont été vérifiés. |
| `test_1_demarrage_en_narration…` (§5.1, critère 1, PA-3, PA-4) | Télé et téléphone d'alice jouent la musique de narration du style par défaut (`medieval`), en fondu, et la lisent vraiment ; crédit CC BY affiché sur la télé. |
| `test_2_le_narrateur_parle…` (§5.2, critère 2, PA-7) | Le narrateur du MJ IA parle : sur la télé, la musique baisse sous 30 % en **moins de 200 ms** dès la première phrase, puis remonte ; la voix a été jouée. L'écran distant ne lit pas la narration publique : ni voix jouée, ni baisse de sa musique. |
| `test_3_passage_en_combat…` (§5.3, PA-1, PA-3, §7) | L'hôte lance le combat : musique de combat en fondu sur la télé et le téléphone, en **moins de 2 s** depuis la commande, et à **moins de 500 ms** l'un de l'autre. |
| `test_3_fin_du_combat…` (§5.4) | Fin du combat : l'ambiance d'exploration revient d'elle-même, mêmes contrôles. |
| `test_4_le_joueur_a_distance…` (§5.5, PA-5, PA-6) | alice baisse son curseur « musique » à 30 : seul son appareil change (bruitages et voix intacts), ni la télé ni l'état de la table. |
| `test_5_le_mj_ia_choisit…` (PA-2, rôle MJ IA) | Le narrateur du MJ IA change l'ambiance (un ton dont la musique diffère de celle de l'exploration) : télé et téléphone suivent en fondu, à quelques centaines de ms l'un de l'autre. |
| `test_5_verrouillee_par_l_hote…` (PA-9, rôle MJ IA) | L'hôte verrouille l'ambiance ; le narrateur du MJ IA tente d'en changer : la table refuse (`ambiance_locked`), le tour se termine, la musique ne bouge pas. Libérée, l'ambiance redevient automatique. |
| `test_5_tests_par_role…` | Un joueur ne change ni l'ambiance, ni les curseurs de la télé, ni le verrou, ni un bruitage (403). Deezer n'est pas une source (422). Aucune erreur de page. |
| `test_6_partie_au_mj_humain…` (PA-12, PA-13) | Partie au MJ humain, télé rattachée. La tablette du MJ montre le pupitre mais ne joue rien ; sans Music Assistant configuré, pas de choix de source. |
| `test_7_le_mj_choisit_taverne…` (§5.6, critère 3, PA-8) | Le MJ clique « ♪ Taverne animée » : la télé change de musique en fondu, en moins de 2 s. |
| `test_7_le_mj_declenche…` (PA-5, PA-6, PA-8) | Un bruitage du pupitre est joué par la télé ; le curseur « musique » de la télé, réglé par le MJ, ne touche ni les bruitages ni la voix. |
| `test_8_ambiance_verrouillee…` (§13, PA-9) | Verrouillée, la taverne reste pendant un changement de mode, un début et une fin de combat ; libérée, l'ambiance suit de nouveau la partie. |
| `test_8_le_mj_ia_ne_fait_que_suggerer…` (rôle MJ IA devant un MJ humain) | Le MJ relie les agents et consulte « Scène » : le MJ IA suggère « Tension », rien ne change ; le MJ l'applique d'un bouton et la télé suit. Le refus d'un changement direct du MJ IA dans une partie au MJ humain (`ambiance_suggestion_only` dans rpg-gm-agents, 409 `human_gm_present` à la table) n'est pas rejoué ici : aucun tour du MJ IA n'y tourne. Il est couvert par `tests/test_table_ambiance.py` de rpg-gm-agents et `tests/test_ambiance_auto.py` de rpg-table. |
| `test_8_les_coups_ont_leurs_bruitages…` (§5.3, PA-5) | Le MJ résout un soin par le moteur de règles : la télé joue **une fois** le bruitage de la famille `heal` de la bibliothèque, sur son bus « bruitages » (curseur à 80). Une résolution secrète du MJ et « Rejouer le dernier effet » ne jouent rien. |
| `test_9_tests_par_role…` | La joueuse ne pilote rien. Aucune erreur de page. La télé rattachée n'écrit jamais (tests P-5 de rpg-table). |

## Lancer la recette

`scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_pupitre_ambiance.py   # ~2 min
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (14/12/2026, `main` de chaque dépôt, plus rpg-table#76 et rpg-media#21)

`15 passed in 107.46s`, NAS chargé (autres agents en cours), sans GPU.

| Mesure | Télé | Téléphone d'alice | Écart |
|---|---|---|---|
| Démarrage en narration, fondu de 5 à 95 % | 2,70 s | — | — |
| Baisse de la musique sous la voix | 78 ms | — | — |
| Narration → combat, depuis la commande | 1,46 s | 1,70 s | 236 ms |
| Combat → exploration, depuis la commande | 1,26 s | 1,35 s | 89 ms |
| MJ IA → tension (pendant son tour) | — | — | 154 ms |
| Pupitre → taverne animée, depuis le clic | 1,00 s | — | — |

Chaque fondu mesuré dure de 2,70 à 2,76 s (fondu linéaire de 3 s du mixeur). Les délais « depuis la commande »
comprennent tout l'appel : relecture de la version, puis lancement ou fin du combat (initiative, fiches). Le
changement de musique lui-même suit `state.updated` de quelques centaines de ms.

Avec rpg-media#22 et rpg-table#77 (YVE-332, 14/12/2026) : `17 passed in 215.02s`, puis, NAS plus chargé, 15 sur 17
(baisse sous la voix en 248 ms, écart télé/téléphone de 752 ms au passage en combat : mesures de temps de YVE-185,
pas du bruitage). Soin résolu → bruitage lu depuis 0,2 s sur la télé : 2,6 s depuis l'envoi de la résolution.

## Écarts et limites constatés

- **La télé rattachée ne lisait plus la voix du MJ** (rpg-table, corrigé par rpg-table#76). Depuis P-5 (YVE-120,
  14/12), la télé a sa propre identité (`token_use: tv`) ; le service de voix n'acceptait que les comptes : 403,
  texte seul, ni narrateur ni baisse de la musique sous la voix.
- **La voix en direct était refusée à la table** (rpg-media, corrigé par rpg-media#21). Depuis le 25/11, la liste des
  routes ouvertes à `service/table` omettait `/api/v1/speech/live` : Piper n'était jamais appelé, la télé lisait avec
  la voix du navigateur.
- **Bruitages des coups** (§5.3, corrigé par rpg-media#22 et rpg-table#77, YVE-332) : la **télé ne jouait aucun son
  de coup**. Les sons synthétisés des coups (`fx.ts`) ne jouaient que sur les écrans des joueurs et du MJ, hors du
  mixeur ; les bruitages de la bibliothèque ne partaient que du pupitre du MJ humain. Désormais la télé et le joueur à
  distance qui a activé le son jouent un bruitage de la bibliothèque, classé par famille, à chaque coup résolu (de la
  table ou du MJ IA), sur le bus « bruitages » (`test_8_les_coups_ont_leurs_bruitages…`). Limite : si le MJ coupe les
  effets visuels de combat pour la séance, les coups de la table n'ont plus de bruitage (docs/ambiance.md de
  rpg-table).
- **Bibliothèque** : dans le style `medieval`, exploration et mystère partagent une piste ; un passage de l'un à
  l'autre ne change pas la musique.
- **Lancement du combat** : 1,5 à 1,7 s entre la commande et la musique de combat sur un NAS chargé, sous la limite de
  2 s mais près d'elle (l'initiative et les fiches passent avant l'état).
- Le style de l'univers (PA-4) reste le style par défaut de la bibliothèque tant que la fiche de direction artistique
  n'a pas de partie « son » (YVE-250).
