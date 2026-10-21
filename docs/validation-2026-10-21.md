# Validation de la plateforme — 21 octobre 2026

> Rapport historique de la partie avec le modèle payant de test, antérieur à la décision texte seul gratuite. État courant : [livraison texte gratuite](validation-free-text-2026-10-21.md). Les résultats ci-dessous restent inchangés ; leurs réserves produit ne définissent plus le périmètre actuel.

## Verdict et portée

La troisième partie sur `rpgplat-test` termine **10 tours sur 10** avec le modèle déjà configuré en test : `openai/gpt-4.1-mini` via OpenRouter. Elle ne valide ni le choix du modèle de production, ni les médias réels. Aucun push ni déploiement production effectué.

Le résultat brut reste **71 PASS, 2 FAIL, 2 blocages produit**. Les deux contrôles FAIL ont été examinés séparément ; les preuves complémentaires ci-dessous ne réécrivent pas le résultat de cette exécution. Les corrections du scénario sont revues indépendamment et committées `dc619dc`.

## Révisions testées

| Dépôt | Révision exécutée | Correctifs |
| --- | --- | --- |
| plateforme | `274ea51` pour Compose ; `cbeaa1c` pour le scénario | plafonds 60 000/1 500 000 jetons, défaut session 1 EUR ; scénario isolé versionné |
| hub | `c7787bc` | campagnes existantes dans le JWT `all_campaigns`, TTL 300 s, refus au-delà de 16 Kio |
| characters | `0f8433e` | codes 409 précis ; projection fraîche d'autorité sans fiche complète |
| gm-agents | `46f3a32` | noms FR/EN, lecture codex projetée, arrêt des boucles, réduction des lectures complètes, dés incertains refusés |
| table | `4222903` | erreurs média tardives privées MJ ; présence expirée distincte du login |
| codex | `db2bb52` | migration 7 et projection joueur |
| media | `7994add` | jetons et accès campagne corrigés |
| rules | `2bce99b` | référentiel réel |

Le dernier hub source `ddc8afa` supprime aussi le bruit du CLI ; ce correctif a ses tests et sa revue indépendants, mais le conteneur de cette partie était `c7787bc`.

## Mesures observées

- 10/10 tours `completed`, latences 7,36–25,57 s, médiane statistique **18,105 s**. Le champ `median` du rapport brut vaut 20,87 s car l’ancien scénario prenait l’élément central supérieur ; ce défaut de calcul est corrigé pour le prochain run.
- Session principale : 117 079 jetons, coût calculé aux tarifs configurés **0,04865944 EUR** ; ce n'est pas un relevé de facture fournisseur.
- Lectures complètes `get_character` par tour : `[1,1,0,1,1,1,1,1,1,1]`, contre 11 à 41 auparavant.
- Métadonnées d'autorité relues sans TTL : `[25,26,14,32,39,39,39,24,22,26]`. Le gain ne repose pas sur un affaiblissement de fraîcheur des droits.
- 10 recherches codex réussies ; 7 événements table `roll.result`, dont 2 initiatives persistantes.
- Échec média tardif visible au MJ et absent du flux joueur ; archive/restauration, journal/export et journaux des sept services PASS.
- Smoke HTTPS complet PASS, UI Chromium : quatre contrôles hub PASS ; les deux contrôles SSO historiques étaient de simples pages anonymes (faux positifs du scénario). Le rejeu corrigé **6/6 PASS** vérifie désormais401 anonyme → consentement/callback → `/auth/me`200 avec le sujet du MJ, confirmé par revue indépendante, aucun échec de heartbeat.

## Deux contrôles repris

### Combat : mauvaise assertion du scénario

Le scénario attendait `combat.*`, alors que le protocole diffuse le combat dans `state.updated.payload.state.combat`. L'état REST est en combat, round 1, avec deux initiatives autoritaires persistantes.

Une revue indépendante a rejoué le WebSocket joueur : 76 frames, 3 `state.updated`, dont une contenant le combat, état identique au GET REST (phase, combat, tokens, version). Aucun `agent.media.failed` privé dans ces frames. Voir [rapport indépendant](review-e2e-combat-2026-10-21.md). Une seconde vérification SQL en lecture seule confirme le combat `seq=41`, événement `6a262cdf-376a-4d10-a403-a65d34177f38` ; ces identifiants proviennent du stockage, pas d'une capture WS conservée.

`dc619dc` vérifie désormais le vrai protocole et conserve id/seq/round/ordre lors du prochain scénario. Cette correction n'a pas fait l'objet d'une quatrième partie complète.

### Deuxième campagne : attente de la photographie JWT

Le POST de liaison a répondu 404 avant renouvellement du JWT machine. Après renouvellement normal, la route persistante `/agent-session/reconcile` a répondu **200, ready**, sans réallocation, rotation ou redémarrage. Table `1b496456-c70f-4b14-82dc-142c0d79ca53`, session GM `6d26e7eb-a5e6-4cc2-963c-3e6739b58f3c` ; le lien persistant est confirmé indépendamment en lecture seule.

`dc619dc` attend aussi les 404 de cette seule route de liaison, avec le même operation_id et une borne de 310 s. Les GET404, les créations de fiche404 et les refus403 restent immédiats. Un échec persistant reste FAIL après expiration. Revue indépendante : six scénarios isolés PASS.

## Médias : blocages produit conservés

- Image OpenRouter réelle : `cost_not_free` (`bytedance-seed/seedream-5-0-flash`).
- Voix réelle : `cost_unknown` (`fish-audio/drama-3`).
- Fixtures image et voix PASS, uniquement comme preuves techniques. La politique gratuit seulement n'a pas été contournée.

La tâche plateforme05 et gm14 restent `doing` : décision du modèle, mesure qualitative requise et arbitrage médias restent à conclure. L'archivage AIGM attend son accord distinct.

## Artefacts locaux hors Git

- Partie : `/home/julieny/rpg-platform-test/e2e/results/20261021-115632/results.json`.
- SHA256 brut inchangé : `4fc971e0443da5514674516e9a606c7fdaff5fac2c3c07fb07f131e8ce1ab850`.
- Supplément liaison : même répertoire, `second-campaign-reconcile.json`.
- Ancien UI : `/home/julieny/rpg-platform-test/e2e/results/ui-1792576909351/results.json` (SSO non prouvé).
- Rejeu UI authentifié : `/home/julieny/rpg-platform-test/e2e/results/ui-1792577968825/results.json`, captures04characters/04codex et revue indépendante PASS.
- Journaux détaillés et journal de jeu dans le répertoire de la partie. Ces artefacts locaux ne sont pas publiés ; ils peuvent contenir des données de test.

## Validation du code

Revues indépendantes PASS : hub D1 (49 tests et vrais consommateurs), characters D9/D6 (15 tests et contrôles de droits), gm D3–D6 (81 puis 60 tests), table D8/D12 (30 tests et TypeScript), hub D10 (CLI/proxy). Suite GM hors services réels : 463 PASS, 9 skips explicitement déclarés ; les tests ciblés postérieurs couvrent les derniers correctifs. Ces nombres appartiennent à des exécutions distinctes et ne sont pas additionnés en un total artificiel.

## Banc qualitatif complémentaire

[Diagnostic live borné](../rpg-gm-agents/docs/bench-live-validation-2026-10-21.md) :23/80 essais, arrêt préventif à0,114864EUR sur0,12EUR, code3 **INCOMPLET**. Plusieurs attentes de fixtures étaient incorrectes ; les corrections du banc ont 92 tests ciblés PASS et une revue indépendante. Les critères de l'architecte restent en échec sur l'essai enregistré. Aucun taux global de justesse SRD, aucune adoption automatique du modèle et aucune clôture de gm14 ne sont déduits de ce diagnostic.
