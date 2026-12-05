# rpg-sante — collecteur de la page santé

CDC « Page santé de la plateforme », lot 1 (SA-2, SA-5, SA-8 à SA-11, SA-16). Contrat des services :
[`../docs/conventions-inter-services.md`](../docs/conventions-inter-services.md), section « Point de santé enrichi et
collecte ». Bibliothèque standard Python seulement : aucune dépendance, image `python:3.12-slim`.

## Ce qu'il fait

- Toutes les 30 s, `GET /healthz` de chaque service (réseau interne `sante`, en-tête `Host` public du service, en-tête
  `X-Sante-Token`) : en ligne ou non, temps de réponse mesuré ici, version, dernier redémarrage, dépendances, mesures
  propres au service (fournisseurs d'IA, files et carte graphique de media, connexions de la table).
- Toutes les 10 s, `GET /healthz/journaux` : lignes de log nouvelles depuis le curseur ; un service redémarré (autre
  `instance`) est relu depuis le début de son anneau.
- `scripts/backup.sh` note chaque sauvegarde (date, succès ou échec, taille) : `python -m rpg_sante backup ok|failed [octets]`.
- Voyant (`rpg_sante/etat.py`, seuils en tête du fichier) : rouge après 2 minutes sans réponse ou dépendance en panne ;
  orange si lent (médiane > 1 s), en échec depuis moins de 2 minutes, dépendance dégradée, fournisseur d'IA en échec sur la
  moitié de ses appels des 10 dernières minutes, file de 20 jobs ou plus, carte graphique injoignable, latence des joueurs
  > 1 s ; inconnu sans mesure ou si la collecte est arrêtée. Phrases FR + EN par fonction.

Des mesures, seuls les champs du contrat sont gardés (liste blanche, `rpg_sante/stockage.py`) : une clé, un montant ou un
nom envoyé par erreur n'est jamais enregistré. Les journaux arrivent filtrés par les services ; toute clé de nom sensible
est retirée en plus.

## API (réservée au hub)

`Authorization: Bearer <SANTE_API_TOKEN>` ; jeton vide = API fermée. Erreurs dans l'enveloppe commune.

| Route | Réponse |
|---|---|
| `GET /healthz` | état du collecteur (sans jeton) |
| `GET /api/v1/status` | voyant : `level` (`green`, `orange`, `red`, `unknown`), `message` `{fr, en}`, `services`, `computed_at` |
| `GET /api/v1/services` | par service : niveau, raison, dernière mesure |
| `GET /api/v1/measures?service=&since=&until=&limit=` | mesures horodatées, les plus récentes d'abord (limit ≤ 5 000) |
| `GET /api/v1/logs?service=&level=&session_id=&user_id=&request_id=&since=&until=&limit=` | journaux ; `level` = gravité minimale (limit ≤ 1 000) |
| `GET /api/v1/backup` | dernière sauvegarde : `at`, `ok`, `size_bytes` |

Un lecteur du voyant affiche « état inconnu » si le collecteur ne répond pas ou si `computed_at` a plus de 90 s.

## Réglages

| Variable | Défaut | Rôle |
|---|---|---|
| `SANTE_TARGETS` | — | `rpg-hub=http://rpg-hub:8000,…` |
| `SANTE_DOMAIN` | — | domaine public : en-tête `Host` des sondes (`hub.<domaine>`) |
| `RPG_SANTE_TOKEN` | vide | jeton de sonde, le même que celui des services (`SANTE_PROBE_TOKEN` dans `.env`) |
| `SANTE_API_TOKEN` | vide | jeton de l'API |
| `SANTE_MEASURE_INTERVAL_S` / `SANTE_LOG_INTERVAL_S` | 30 / 10 | intervalles |
| `SANTE_DATA_DIR` | `/var/lib/rpg-sante` | base SQLite `sante.sqlite` (volume `sante_data`) |

La rétention (14 jours détaillés, 60 jours compressés) arrive au lot 5 ; la page admin et le voyant au hub aux lots 2 et 3.

## Surcoût

`bench/collecte.py` (venv de rpg-rules) mesure le coût d'une ligne gardée dans l'anneau, d'une sonde et d'une relève de
5 000 lignes, et le rapporte au temps du service (CDC : moins de 1 %).

## Tests

`tests/test_sante_collecteur.py` (voyant orange sur lenteur simulée, rouge après 2 minutes, inconnu si la collecte est
arrêtée, aucune clé ni montant dans les mesures, journaux filtrables, API fermée sans jeton) et
`tests/test_sante_plateforme.py` (compose, version déployée, jetons).
