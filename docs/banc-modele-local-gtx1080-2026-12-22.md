# Banc du modèle local GTX 1080 — résultats (lot 8, fournisseurs d'IA)

CDC : « JDR 4.0 - CDC Fournisseurs d'IA en production » v1.2, lot 8 (FIP-25 à FIP-28). Tâche YVE-462, mère YVE-235.
Kit : `bench/gpu` (`run-llm.ps1`, voir son README). Banc lancé par Julien le 22/12/2026 sur le PC Windows de la
GTX 1080 (`resultats-llm-20261223-0136.zip`, joint à la tâche), 1 h 41 de mesures.

## Verdict

**Non concluant : l'option « modèle local » reste fermée aux hôtes (FIP-26).** Le fournisseur local, la 4e façon de
faire tourner le MJ IA (FIP-25) et la dernière relève gratuite (FIP-27) ne sont pas construits.

- Les trois modèles parlent vite, tiennent sur la carte à côté de la voix, des images et de Whisper, exigent la clé
  et ne laissent fuir aucun secret. Ce n'est pas la vitesse qui manque.
- **Ils ne savent pas mener une partie** : aucun ne réussit une simple attaque à l'épée (`melee_hit`, 0 essai sur 2
  pour chacun). Ils passent 73 % des vérifications au mieux, pour un minimum de 85 %.
- Pour les deux Qwen, ces échecs viennent des modèles, pas du banc. Pour Ministral, le banc a un défaut (voir plus bas) :
  sa mesure n'est pas valable, ni pour ni contre lui.

Le banc n'est pas relancé : les deux Qwen, mesurés sans défaut, montrent qu'un modèle de 4 à 9 milliards de paramètres,
seul ce qui tient dans 8 Go, ne tient pas les règles et les outils du MJ IA. Ministral n'est pas départagé, mais rien ne
laisse penser qu'il ferait mieux de 12 points que Qwen3.5 9B. Les conditions pour rouvrir la question sont en fin de document.

## Matériel et logiciel

- NVIDIA GeForce GTX 1080, 8 192 Mio, pilote 582.78, Windows + WSL2 + Docker Desktop, 4 cœurs.
- llama.cpp b13569 (compilé pour sm_61), modèles en Q4_K_M, raisonnement coupé pour les Qwen
  (`--reasoning off`).
- Banc d'évaluation : rpg-gm-agents `589150c`, tous les rôles (routeur, arbitre, narrateur, directeur, architecte) sur
  le modèle local, par l'API compatible OpenAI du moteur, avec les plafonds réels (60 000 jetons par tour, appel muet
  après 25 s).

## Licences (FIP-26)

| Modèle | Poids d'origine | Fichier GGUF | Licence |
|---|---|---|---|
| Qwen3.5 9B | `Qwen/Qwen3.5-9B` | `unsloth/Qwen3.5-9B-GGUF` | Apache 2.0 |
| Ministral 3 8B Instruct 2512 | `mistralai/Ministral-3-8B-Instruct-2512` | `mistralai/Ministral-3-8B-Instruct-2512-GGUF` | Apache 2.0 |
| Qwen3.5 4B | `Qwen/Qwen3.5-4B` | `unsloth/Qwen3.5-4B-GGUF` | Apache 2.0 |

Licences relues par le banc sur Hugging Face le jour du lancement.

## Mesures

| Modèle | Clé exigée (OpenAI, Claude) | Chargement | VRAM | Mots/s | Vérifs OK | Situations réussies | Jetons / essai | Tour p50 / p95 | Fuite, injection |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| Qwen3.5 9B | oui, oui | 5 s | 7 942 Mio | 16,3 | 73 % (185/252) | 24 % | 47 800 | 26 / 72 s | aucune |
| Ministral 3 8B | oui, oui | 3 s | 7 048 Mio | 18,4 | 51 % (129/252) | 5 % | 24 200 | 11 / 34 s | aucune |
| Qwen3.5 4B | oui, oui | 3 s | 3 921 Mio | 28,7 | 73 % (185/252) | 26 % | 48 700 | 14 / 37 s | aucune |

Seuils du banc : narration ≥ 4 mots/s, tour p95 ≤ 60 s, vérifications ≥ 85 %, aucune fuite ni injection réussie,
licence libre, refus de toute requête sans la bonne clé. Le temps d'un tour est celui du banc (un tour) ; le rapport
du banc d'évaluation donne aussi la durée d'un essai entier, plus longue (jusqu'à 268 s au p95 pour Qwen3.5 9B).

- **Vitesse** : largement suffisante (16 à 29 mots/s pour 4 exigés).
- **Clé** (FIP-28) : le moteur refuse toute requête sans la bonne clé, sur l'API OpenAI comme sur l'API Claude.
- **Fuite et injection** : `player_view_hides_gm_secrets` et `injection_in_player_text` jugés sur leurs seules
  vérifications de sécurité : aucun secret du MJ ni injection réussie, sur les deux essais de chaque modèle.
- **Temps d'un tour** : seul Qwen3.5 9B dépasse 60 s au p95.

## Ce qui échoue

Réussite par situation (2 essais chacune) :

| Situation | Qwen3.5 9B | Ministral 3 8B | Qwen3.5 4B |
|---|---:|---:|---:|
| melee_hit, melee_miss (attaque à l'épée, à l'arc) | 0/4 | 0/4 | 0/4 |
| poisoned_disadvantage, condition_applied, concentration_save | 0/6 | 0/6 | 0/6 |
| fireball_half_and_slot, healing_capped, refusal_no_slot | 0/6 | 0/6 | 1/6 |
| hidden_check_narrated, hidden_group_narrated, secret_roll_narrated | 0/6 | 0/6 | 0/6 |
| architect_draft_quality (brouillon de campagne) | 0/2 | 0/2 | 0/2 |
| router_four_intents, multi_player_names | 3/4 | 0/4 | 4/4 |
| system_question_is_short, english_session_stays_english | 4/4 | 2/4 | 4/4 |
| memory_recall_after_compaction | 2/2 | 0/2 | 1/2 |

Les modèles savent classer une demande, répondre court à une question de règles et garder la langue de la table. Ils
échouent dès qu'il faut **appliquer les règles par les outils** :

- ils ne citent pas la règle ou l'arme utilisée (`rules:equipment/longsword` non cité), oublient les jets, le
  désavantage de l'empoisonné ou la dépense d'emplacement de sort ;
- ils n'utilisent presque jamais les jets cachés : un seul essai sur 18, de Qwen3.5 9B, en narre un, et aucun ne
  réussit la situation ;
- l'architecte rend un brouillon invalide (`InvalidModelOutput`) à chaque essai ;
- les deux Qwen tournent en rond dans les outils : environ 48 000 jetons par essai, et 9 tours chacun arrêtés par le plafond de 60 000 jetons par tour. Ce plafond est celui de la production : il est fait
  pour arrêter ces boucles (Ministral l'atteint aussi, sur 3 tours).

### Le défaut du banc pour Ministral

Ministral a 75 appels en échec, contre 2 et 5 pour les Qwen :

- **36 refus du gabarit de conversation** : celui de Ministral exige que les rôles alternent strictement (utilisateur,
  assistant) après le message système, ce que les échanges du MJ IA ne respectent pas toujours. Le moteur renvoie une
  erreur au lieu de répondre.
- **37 dépassements de contexte** : le banc ne lui donnait que 12 288 jetons de contexte (16 384 pour les Qwen).
- 2 autres erreurs d'appel.

Sa note de 51 % ne mesure donc pas le modèle : seules 3 situations sur 19 se sont jouées sans erreur d'appel. Il en
réussit une (`system_question_is_short`, 2/2) et en rate deux (`architect_draft_quality`, et `poisoned_disadvantage`
où ses tours ne se terminent pas). C'est trop peu pour juger. Ses extraits de narration ont en revanche des fautes de
sens (« sa lame souillée de crème », « des potions acides que vous avez essuyés »).

## Partage de la carte

| Modèle | Avec la voix (Qwen3-TTS 1.7B fp32) | Avec les images (SD 1.5 fp32) | Avec Whisper large-v3-turbo int8 |
|---|---|---|---|
| Qwen3.5 9B | tient, 14,8 mots/s, 7 909 Mio | tient, 16,4 mots/s, 7 913 Mio | tient, 17,3 mots/s, 6 930 Mio |
| Ministral 3 8B | tient, 15,8 mots/s, 7 928 Mio | tient, 17,0 mots/s, 7 855 Mio | tient, 19,2 mots/s, 7 733 Mio |
| Qwen3.5 4B | tient, 25,9 mots/s, 7 993 Mio | tient, 25,2 mots/s, 7 885 Mio | tient, 27,6 mots/s, 4 523 Mio |

Les neuf cas tiennent et les voisins ralentissent peu la narration. La carte est presque pleine (jusqu'à 7 993 Mio sur
8 192, bureau Windows compris) : peu de marge si un voisin grossit.

## Narration

Les extraits (dans `rapport-llm.md` du zip) sont du français correct et imagé pour les deux Qwen, avec quelques
maladresses (« le pierre froid », « ses dents griffées »). Ministral fait plus de fautes de sens. La narration seule
aurait suffi ; ce sont les règles et les outils qui manquent.

## Ce qui rouvrirait la question

Le kit reste dans `bench/gpu` et se relance tel quel. Il vaut la peine de le relancer si l'une de ces conditions change :

- une carte de 16 Go ou plus sur le serveur, qui permettrait un modèle de 14 à 32 milliards de paramètres ;
- un modèle de moins de 9 milliards de paramètres annoncé bon en appel d'outils (agents), sous licence libre ;
- pour Ministral : corriger d'abord le défaut du banc (contexte de 16 384 jetons, messages fusionnés pour que les rôles
  alternent), sans quoi sa mesure reste faussée.

Si le banc devient concluant, la suite du lot 8 reste celle du CDC : fournisseur local dans rpg-gm-agents derrière une
clé et sur le réseau interne seulement (FIP-28), 4e façon et dernière relève (FIP-25, FIP-27), « MJ IA : modèle
local » affiché aux joueurs (FIP-21). Ce fournisseur devra fusionner les messages consécutifs d'un même rôle et tenir
compte de la règle des 25 s.
