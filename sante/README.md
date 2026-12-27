# rpg-sante — collecteur de la page santé

CDC « Page santé de la plateforme », lots 1, 4 et 5 (SA-2, SA-5, SA-8 à SA-11, SA-10c, SA-13 à SA-21). Contrat des services :
[`../docs/conventions-inter-services.md`](../docs/conventions-inter-services.md), section « Point de santé enrichi et
collecte ». Bibliothèque standard Python seulement : aucune dépendance, image `python:3.12-slim`.

## Ce qu'il fait

- Toutes les 30 s, `GET /healthz` de chaque service (réseau interne `sante`, en-tête `Host` public du service, en-tête
  `X-Sante-Token`) : en ligne ou non, temps de réponse mesuré ici, version, dernier redémarrage, dépendances, mesures
  propres au service (fournisseurs d'IA, files et carte graphique de media, connexions de la table, temps d'ouverture
  des tables et de changement de vue mesurés par les navigateurs).
- Toutes les 10 s, `GET /healthz/journaux` : lignes de log nouvelles depuis le curseur ; un service redémarré (autre
  `instance`) est relu depuis le début de son anneau.
- `scripts/backup.sh` note chaque sauvegarde (date, succès ou échec, taille) : `python -m rpg_sante backup ok|failed [octets]`.
- Voyant (`rpg_sante/etat.py`, seuils en tête du fichier) : rouge après 2 minutes sans réponse ou dépendance en panne ;
  orange si lent (médiane > 1 s), en échec depuis moins de 2 minutes, dépendance dégradée, fournisseur d'IA en échec sur la
  moitié de ses appels des 10 dernières minutes, file de 20 jobs ou plus, carte graphique injoignable, latence des joueurs
  > 1 s, dépassement durable des objectifs d'accès rapide (sur l'heure, au moins 3 mesures et une médiane au-delà de 3 s pour
  ouvrir une table ou de 1 s pour changer de vue, SA-10b) ; inconnu sans mesure ou si la collecte est arrêtée. Phrases FR + EN par fonction.
- Alertes Pushover (`rpg_sante/alertes.py`, lot 4), vérifiées après chaque passe de mesures. **Urgent** (priorité 1, passe
  les heures calmes de Pushover ; sur iPhone, activer « Critical Alerts » pour la haute priorité dans l'app afin de sonner
  en mode silencieux) : production tombée (hub en panne) ; service en panne pendant une partie en cours, avec le nom de la
  partie (relevé du hub, `metrics.sessions`, sinon identifiant des parties connectées de la table). **Normal** : service en
  panne hors partie, sauvegarde échouée, carte graphique saturée (file ≥ 20 ou mémoire ≥ 95 %), fournisseur d'IA en échec
  sur la moitié de ses appels des 10 dernières minutes, disque presque plein (< 10 % libre : volume du collecteur ou
  stockage des médias). Un problème est signalé après **2 minutes** sans interruption, **une seule fois**, puis « Retour à
  la normale » quand il a disparu depuis 1 minute. Une dépendance en panne chez plusieurs services (Postgres) est une seule
  alerte ; une alerte normale devenue urgente (une partie commence pendant la panne) est renvoyée une fois, en urgent. État
  en base (table `alerts`) : un redémarrage ne renvoie rien ; un envoi raté arrête les envois de la passe (une seule
  attente de 10 s au plus) et est retenté à la suivante. Sans clé Pushover, les alertes sont notées sans être envoyées.
  La dernière sauvegarde notée n'est jamais effacée.
- État de la CI (`rpg_sante/ci.py`, CDC Intégration continue, CI-8 ; SA-10c) : toutes les 30 minutes, les check-runs du
  dernier commit de `main` de chacun des huit dépôts, par l'API publique de GitHub, **sans jeton** (dépôts publics),
  réseau de sortie `alertes`. `green` (dernière exécution de chaque job en succès), `red` (un job en échec : nom, lien et premier
  échec précis donné par GitHub, test, règle de style ou erreur de type, s'il en annonce un), `pending` (un job en
  cours), `missing` (aucun job `pytest` réussi), `unknown` (jamais lu). Sans jeton, GitHub permet 60 appels par heure et par
  adresse, partagés entre la production, la préprod et la commande des agents du même NAS : une passe coûte un appel
  par dépôt, même quand `main` n'a pas changé (ETag, réponse 304 comptée aussi), plus un par job rouge d'un commit
  nouveau. Une limite atteinte ou GitHub injoignable garde le dernier état connu, avec la raison dans `error`. Rien
  n'est stocké. N'influence pas le voyant des membres.
- Rétention (lot 5), passe horaire : au-delà de **14 jours**, les mesures deviennent des créneaux de 5 minutes (relevés,
  échecs, latence moyenne et maximale, table `measures_5min`) et seules les erreurs des journaux restent, compressées
  (zlib, table `logs_archive`) ; au-delà de **60 jours**, tout est effacé (créneaux, erreurs, sauvegardes, alertes closes).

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
| `GET /api/v1/alerts?since=&limit=` | alertes : `key`, `level` (`urgent`, `normal`), `title`, `detail`, `opened_at`, `sent_at`, `resolved_at`, `resolved_sent_at` |
| `GET /api/v1/history?service=&since=&until=&limit=` | créneaux de 5 minutes au-delà de 14 jours : `samples`, `failures`, `latency_avg_ms`, `latency_max_ms` |
| `GET /api/v1/ci` | CI de `main` par dépôt : `repo`, `level` (`green`, `red`, `pending`, `missing`, `unknown`), `sha`, `url` (page des vérifications du commit), `checked_at`, `failed` (`name`, `url`, `message` ou `null`), `running`, `error` (`null` ou raison du dernier relevé raté) |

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
| `SANTE_RETENTION_INTERVAL_S` | 3600 | intervalle de la passe de rétention |
| `SANTE_CI_INTERVAL_S` | 1800 | intervalle du relevé de la CI ; `0` = pas de relevé (`/api/v1/ci` vide) |
| `PUSHOVER_APP_TOKEN` / `PUSHOVER_USER_KEY` | vides | clé Pushover (production seulement) ; vides = aucune alerte envoyée |

`python -m rpg_sante alerte-test` envoie une notification de test (vérification de la clé après une mise en production).
La page admin et le voyant des membres (lots 2 et 3) sont au hub (`HUB_SANTE_URL`, `HUB_SANTE_API_TOKEN`, rpg-hub
`docs/health.md`) ; la table les reçoit du hub.

## Surcoût

`bench/collecte.py` (venv de rpg-rules) mesure le coût d'une ligne gardée dans l'anneau, d'une sonde et d'une relève de
5 000 lignes, et le rapporte au temps du service (CDC : moins de 1 %).

## Tests

`tests/test_sante_collecteur.py` (voyant orange sur lenteur simulée, rouge après 2 minutes, inconnu si la collecte est
arrêtée, aucune clé ni montant dans les mesures, journaux filtrables, API fermée sans jeton),
`tests/test_sante_alertes.py` (panne simulée de gm-agents en partie : une seule alerte urgente en 2 à 3 minutes puis
retour à la normale ; alertes normales ; pas de doublon après redémarrage ou envoi raté), `tests/test_sante_retention.py`
(compressé après 14 jours, effacé après 60) et `tests/test_sante_plateforme.py` (compose, version déployée, jetons).
Recette sur la vraie pile (panne de gm-agents en partie, voyant, alerte, diagnostic par identifiant de requête,
refus du non-admin, secrets, rétention) : [`../docs/recette-sante.md`](../docs/recette-sante.md).
