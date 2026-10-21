# Revue indépendante du combat — troisième exécution E2E

Date : 2026-10-21, fuseau Europe/Paris.

Session : `915c940d-103f-4d8b-8c37-d6cf2fa75cb5`.

## Conclusion

**PASS sur la diffusion et la concordance du combat.** Le replay WebSocket du joueur contient une mise à jour `state.updated` portant le combat. Son état concorde exactement avec la réponse REST du joueur. Le critère du harness attendant un nom d'événement `combat.*` produit donc un faux négatif pour ce contrôle précis.

Cette conclusion complète les résultats bruts ; elle ne remplace ni ne modifie leurs verdicts.

## Méthode

L'agent reviewer a utilisé `e2e/lib.py` et les identifiants de test autorisés, sur la pile isolée `rpg-platform-test`, via TLS local sur le port 18443. L'identité contrôlée est celle de `e2e-joueur`.

1. Lecture `GET /api/v1/sessions/915c940d-103f-4d8b-8c37-d6cf2fa75cb5/state` avec le jeton d'audience `rpg-table` : HTTP **200**.
2. Connexion WebSocket à la même session, sans Origin navigateur, avec authentification Bearer et sous-protocole `rpg-table.v1`.
3. Envoi de la commande `resume`, version 1, avec `after_seq: 0` et `lang: "fr"`.
4. Collecte jusqu'à `presence.updated`, avec une limite de 20 secondes et un délai de réception de trois secondes.
5. Comparaison Python par égalité des structures : `phase`, `combat`, `tokens` de la dernière mise à jour de combat avec REST ; comparaison de sa version avec REST ; comparaison supplémentaire de `state.snapshot.combat` avec REST.

Une première connexion, avant reprise du heartbeat normal par l'agent racine, s'était fermée sans frame. Seule la seconde connexion réussie fonde les preuves ci-dessous. Le reviewer n'a pas renouvelé lui-même la présence.

## Résultats observés

| Contrôle | Résultat |
|---|---|
| Frames collectées | 76 |
| Événements `state.updated` | 3 |
| `state.updated` avec `payload.state.combat` renseigné | 1 |
| Égalité REST / dernière mise à jour : phase, combat, tokens, version | PASS |
| Égalité REST / snapshot : combat | PASS |
| Phase | `combat` |
| Round | 1 |
| Version de l'état | 4 |
| Événements `agent.media.failed` dans le replay joueur collecté | 0 |

| Combattant | Référence | Initiative | Bonus | Jet persistant |
|---|---|---:|---:|---|
| PJ | `characters:character/7dd2e8f0-e449-4827-9f0c-37de522cc528` | 10 | 2 | `roll/e4291919-e156-456c-8395-0507b30a55c6` |
| Brakka | `codex:npc/brakka` | 5 | 2 | `roll/b2c5c0cd-310d-4987-a6c3-12de61063dbf` |

### Identifiant et séquence de l'événement de combat

- `event_id` : **non conservé dans la sortie de la capture**.
- `seq` : **non conservée dans la sortie de la capture**.
- `payload.version` : **4**, vérifié par comparaison ; cette valeur ne doit pas être confondue avec `seq`.

Les frames étaient détenues en mémoire par un processus Python terminé. Sa sortie a conservé les compteurs et les résultats des comparaisons, mais pas les champs `event_id` et `seq`. Ils ne peuvent donc pas être attestés par ce rapport. Aucune nouvelle requête n'a été exécutée pour les reconstituer, conformément à la consigne de rédaction.

## Intégrité de l'artefact brut

Fichier contrôlé avant et après l'audit :

`/home/julieny/rpg-platform-test/e2e/results/20261021-115632/results.json`

SHA-256 identique avant et après :

`4fc971e0443da5514674516e9a606c7fdaff5fac2c3c07fb07f131e8ce1ab850`

Le reviewer n'a modifié ni cet artefact ni l'état de la table. Aucun nouveau tour, jet, démarrage de combat, appel LLM ou appel de récupération de médias n'a été effectué. Le login de test et l'émission du jeton nécessaires à la lecture ont utilisé le fonctionnement normal du hub ; aucun secret n'est reproduit ici.

## Limites

- Vérification ponctuelle de cette session et de l'identité joueur indiquée ; aucune généralisation aux autres sessions.
- Capture de replay en mémoire, avec sortie synthétique ; aucun dump intégral des frames n'a été archivé par le reviewer.
- L'absence d'événement privé est constatée sur les 76 frames collectées, sans prétendre couvrir tous les événements futurs.
- Les références de jets et les initiatives sont observées dans l'état persistant ; aucun jet n'a été relancé pour en vérifier la génération.
- Les autres contrôles de l'exécution E2E, notamment la seconde campagne et les fonctionnalités bloquées côté produit, ne sont pas requalifiés par cette revue.
