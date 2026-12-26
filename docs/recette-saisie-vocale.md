# Recette de la saisie vocale : parler au lieu de taper, carte saturée, aucun audio gardé

CDC « Saisie vocale avec Whisper » v1.1 (validé le 07/12/2026), lot 4 (YVE-419). La recette joue la saisie vocale sur la
vraie pile de [la recette de la préparation](recette-preparation.md) (hub, codex, media, table, gm-agents) avec **un
vrai Chromium** : le téléphone d'`alice` (390 px) ouvre la vraie table d'une partie au MJ IA par la connexion du hub.
Elle couvre les critères 1 à 3 du §14 et les exigences de test du §13, hors transcription de la séance (lot 5, vague 4) ;
le critère 4 est le passage `saisie-vocale` de la démo de recette ([demo-de-recette.md](demo-de-recette.md)) et la
revue indépendante.

Code : `recette/test_saisie_vocale.py`, un test par étape, dans l'ordre du parcours ; `recette/support/pc_calcul.py` (PC
de calcul simulé). Les lots 1 à 3 ont leurs propres tests dans rpg-media (`docs/transcription.md`) et rpg-table
(`docs/saisie-vocale.md`) ; ici, tout passe par les vrais services : micro du navigateur → table (noms connus, accord du
joueur) → rpg-media (droits, quota, délai de 4 s, secours) → serveur GPU.

## Ce qui est simulé

| Élément | Dans la recette |
|---|---|
| Micro | Faux micro de Chromium (`--use-fake-device-for-media-stream`, un bip), enregistré par le vrai `MediaRecorder` (WebM/Opus) de l'écran. |
| PC de calcul | `support/pc_calcul.py` fait tourner le **vrai** serveur GPU de rpg-media (`gpu_worker.app.create_app`) : validation, verrou de la carte à priorité (la transcription en direct passe devant les demandes en attente, SV-10), réponse `saturated` quand la phrase ne tiendrait plus dans le temps laissé (SV-11). rpg-media l'appelle par son vrai fournisseur `local-whisper` (`MEDIA_LOCAL_GPU_URL`). |
| Whisper | Simulé : 0,65 s de calcul (p95 du banc du 26/12) et toujours la même phrase « entendue », « Je demande au tavernier s'il a vu passer Corentin. ». Le nom y est entendu « Corantin » et corrigé seulement si un nom proche est dans le vocabulaire reçu, comme l'invite de Whisper. La qualité réelle (5,9 % d'erreurs, 83 % des noms inventés retrouvés avec le vocabulaire) et la vitesse réelle sont celles du [banc du 26/12](banc-whisper-gtx1080-2026-12-26.md). |
| Images | Simulées sur le même PC : la carte occupée la durée demandée (`secondes=…` dans le prompt), envoyées au PC par la recette. Le PC note l'arrivée de chaque demande et son passage sur la carte. |
| Secours payant | `MEDIA_TRANSCRIPTION_EXTERNAL=fake` de rpg-media : `fake-external-transcription`, sans OpenRouter ni clé, l'accord du joueur reste exigé. La clé et les plafonds d'OpenRouter sont testés dans rpg-media (`tests/test_transcription_external.py`). |
| Modèle de langue | Fournisseur factice réactif, comme les autres recettes. |

## Déroulé et critères

| Test | Ce qui est vérifié |
|---|---|
| `test_0_partie_au_mj_ia…` | Univers semé, partie au MJ IA avec alice et dave ; alice a noté « Corentin » (PNJ) dans son carnet, dave non ; téléphone d'alice ouvert. |
| `test_1_un_nom_propre_connu…` (critère 1, SV-1, SV-4, SV-7, SV-8, §13) | alice maintient « Maintenir pour parler » 1,5 s : la phrase s'affiche dans « Vérifiez ce que vous avez dit » **moins de 2 s** après le relâchement (jusqu'à trois phrases, la plus rapide retenue : le NAS est partagé), « Corentin » bien orthographié. Le PC a reçu ses noms connus (ses personnages, son carnet), aucun PNJ de la vue MJ. Rien ne part au MJ IA avant la vérification ; la dictée n'envoie que `lang` et `audio`, en REST, jamais d'audio par la WebSocket. Corrigée (« Discrètement. ») puis « Agir avec le MJ IA » : l'action part avec exactement les champs d'une action tapée au clavier, et le tour du MJ IA aboutit pour les deux. |
| `test_2_dave_qui_ne_connait_pas_corentin…` (SV-8, §7 langues) | dave, sans Corentin dans son carnet : « Corantin », jamais « Corentin » dans son vocabulaire ; en anglais, la phrase anglaise, `local-whisper`, rien à l'extérieur. |
| `test_3_la_transcription_passe_avant_les_images…` (critère 2, SV-10) | Une image en cours (2 s) et une autre en attente, arrivée au PC avant la phrase (heure d'arrivée notée par le PC) : la phrase d'alice passe après l'image en cours, sans l'interrompre, et avant celle qui attendait. |
| `test_4_carte_saturee…` (SV-5, SV-11, §13) | Une image occupe la carte 20 s : la phrase d'alice ne peut pas passer, l'écran affiche l'avertissement (« votre voix peut partir à un service extérieur payant… ») et rien ne repart avant sa réponse. « Accepter pour cette séance » : l'accord est donné à la table, la **même** phrase repart et revient par le secours (`external: true`). dave refuse (accord `false`) : `transcription_saturated`, rien ne part au secours ; le PC n'a rien calculé ; le clavier reste disponible. |
| `test_5_seance_close…` (critère 3, SV-9, §13) | Séance close : **aucun fichier audio** (WAV, Ogg, WebM, MP4, MP3, FLAC, par leur signature) apparu sur la pile ; aucun audio en base64 dans les bases et les journaux ; aucune phrase entendue dans les journaux de la table, de rpg-media et du PC (la phrase envoyée au MJ IA est un message, gardé comme tel). |

## Lancer la recette

Pages du hub et de la table construites (`npm run build` dans `rpg-hub/frontend` et `rpg-table/frontend`), Playwright et
Chromium disponibles. `scripts/recette-preparation.sh` joue toutes les recettes du dossier `recette/`. Pour celle-ci seule :

```sh
../rpg-table/.venv/bin/python -m pytest -q -s -rs -p no:cacheprovider recette/test_saisie_vocale.py   # ~1 min 30
```

Les tests forment un seul parcours : ne jamais en lancer un seul avec `-k`.

## Résultat (26/12/2026, `main` de chaque dépôt)

`6 passed` en 1 min 28 et 1 min 35 (deux parcours complets). Phrase affichée 1,31 à 1,84 s après le relâchement sur
quatre lancements (calcul du
PC 0,65 s ; le reste : arrêt de l'enregistrement, envoi, noms connus calculés par la table, droits vérifiés par rpg-media
au hub). Phrase derrière une image en cours : 2,1 s. Aucun fichier audio nouveau. La recette de la musique générée passe
toujours avec le PC réécrit (`6 passed`).

## Écarts et limites

- **Vitesse et orthographe réelles** : seul le vrai PC les mesure. La recette borne le temps hors calcul ; le banc du
  26/12 donne 0,65 s de calcul au p95 sur la GTX 1080. En préprod, l'étape `saisie-vocale-ecoute` de la démo se coche à
  la main avec une vraie phrase.
- **Repli du navigateur** (`SpeechRecognition`) : absent du Chromium sans tête ; couvert par les tests de l'écran de
  rpg-table (`tests/test_dictation_browser.py`).
