# Identité et autorisation — v1

Contrat de la tâche plateforme 02. Le hub est l'émetteur de production ; les
services n'émettent pas de jetons utilisateurs. Le script d'émetteur de dev
permet de développer sans hub. La vérification d'identité est
fournie par la **bibliothèque partagée `rpg-kit`** (`../rpg-kit`, décision du
2026-10-16 : elle remplace la copie de `scripts/identity_reference.py`, retiré).
Elle est vendue en roue dans chaque service (voir « Vendoring » plus bas).

## Signature, clés et validation

Choix : **RS256**, clés RSA d'au moins 2048 bits, JWT d'accès avec
`typ=at+jwt` et `kid`. Le hub publie les clés publiques à
`https://hub.jdr.yvenat.eu/.well-known/jwks.json`, sans partie privée.
Issuer attendu : `https://hub.jdr.yvenat.eu`. Chaque service configure cet
issuer et l'URL JWKS ; aucune URL du jeton (`jku`, `x5u`) n'est suivie.

Chaque vérificateur impose RS256, signature, issuer, audience unique du
service (`rpg-characters`, `rpg-codex`, etc.), claims obligatoires, dates
valides et schéma des claims. Il rejette `none`, HS256, `kid` inconnu,
types incorrects et durées excessives. La liste d'algorithmes ne vient jamais
du header. Ces contrôles suivent [RFC 8725](https://www.rfc-editor.org/rfc/rfc8725.html)
et les [instructions PyJWT](https://pyjwt.readthedocs.io/en/stable/api.html).

JWKS téléchargé exclusivement en HTTPS depuis l'URL configurée, avec timeout
5 s, taille maximale 64 Kio, au plus 8 clés. Cache 5 min ; en cas de `kid`
inconnu, un seul rafraîchissement, limité à un toutes les 30 s par service.
Si aucune clé connue n'est disponible, refus de l'authentification. Une clé
déjà en cache reste utilisable seulement jusqu'à l'expiration du cache.
Les anciennes clés restent publiées pendant 20 min après rotation ; une
compromission exige leur retrait et invalidation des caches par exploitation.
`rpg_kit.identity.verify_token` vérifie un JWKS déjà obtenu ; son téléchargement
et son cache (TTL strict 300 s, un rafraîchissement par 30 s) sont fournis par
`rpg_kit.jwks` (`JwksCache`, `AsyncJwksCache`).

## Claims

| Claim | Contrat |
|---|---|
| `iss` | Issuer exact configuré |
| `aud` | Une chaîne, nom du service destinataire |
| `sub` | `user/<slug>` ou `service/<nom-court>` ; stable et non réattribué |
| `iat`, `nbf`, `exp` | Entiers Unix UTC ; `iat <= nbf < exp` ; aucune tolérance temporelle v1 |
| `jti` | Identifiant unique par émission (UUID) |
| `token_use` | `user` ou `service` |
| `roles` | Liste des rôles globaux `user`, `admin`, `service` |
| `campaigns` | Objet `{"campaign/<slug>": "gm" ou "player"}` |
| `scope` | Liste exacte de permissions `<service>:<operation>`, sans wildcard |
| `universes` | Facultatif, jetons utilisateur d'audience `rpg-codex` seulement : objet `{"universe/<slug>": "co_creator"}`, 100 entrées au plus |
| `universe` | Facultatif, jetons utilisateur d'audience `rpg-codex` émis pour la passerelle Claude : `universe/<slug>`, seul univers accessible |

Durée maximale : 15 min pour utilisateur, 5 min pour service. Un service
appelle un autre service avec un jeton dédié à son audience ; pas de jeton
multi-audience. Chaque scope doit correspondre à cette audience. Un rôle
global `admin` ne donne pas implicitement accès au contenu d'une campagne.
Les claims sont des assertions du hub, jamais des valeurs fournies par le
client et incorporées sans vérification lors d'une émission de production.

Les claims de campagne peuvent être périmés jusqu'à l'expiration du jeton.
Toute écriture, connexion table ou action MJ vérifie en plus l'appartenance
actuelle auprès du hub ; si le hub est indisponible, ces actions sont refusées.
Les lectures privées peuvent utiliser les claims jusqu'à expiration. Une
session WebSocket est fermée à expiration ; une nouvelle authentification est
nécessaire. Le hub peut fermer les connexions après exclusion d'un participant.

Les claims `universes` et `universe` (CDC « Créer un univers par chat »,
lot 1) ne font que désigner les univers à vérifier : le codex revérifie le rôle
courant de co-créateur auprès du hub
(`GET /api/v1/identity/universe-check`) à chaque accès, lecture comprise. Une
forme inattendue invalide le jeton entier. Les autres services ne reçoivent
jamais ces claims.

## Permissions et ressources

La façade vérifie le scope exact, puis la couche d'accès applique propriétaire,
campagne, visibilité et droits par opération. Pagination et recherche filtrent
avant total et limites. Le même contrôle s'applique à REST, MCP et UI.

| Ressource/action | Propriétaire | MJ de la campagne | Joueur de la campagne | Anonyme |
|---|---|---|---|---|
| Rules, lecture publique | Oui | Oui | Oui | Oui |
| Fiche complète, lecture | Oui | Oui | Seulement sa fiche | Non |
| Fiche, création/modification des choix | Oui | Non (sauf propriétaire) | Seulement sa fiche | Non |
| Fiche, état de jeu | Oui | Oui | Seulement sa fiche | Non |
| Vue publique des autres fiches | Oui | Oui | Oui, champs publics | Non |
| Codex, secrets et modifications | Propriétaire de l'univers | MJ autorisé par le propriétaire | Non | Non |
| Codex révélé | Oui | Oui | Champs révélés pour cette campagne | Non |
| Campagne/session/journal | Selon appartenance | Oui | Vue joueur de sa campagne | Non |
| Assets privés | Oui | Campagne associée autorisée | Seulement assets révélés | Non |

Ne pas confondre propriétaire d'univers et MJ : le lien autorisant un MJ à
éditer l'univers est enregistré par codex. Une entité codex marquée `gm`
n'est pas lisible par un joueur, même si elle ressort d'une recherche ou
d'une relation. L'autorisation est appliquée dans le repository, avant sérialisation.
Pour une ressource dont l'existence est privée, renvoyer 404 au non autorisé.

## Appels de service et MCP

Les jetons machine ont `roles=["service"]`, `sub=service/gm-agents` (exemple)
et seulement les scopes nécessaires : `rules:read`, `characters:read`,
`characters:state`, `codex:read`, `media:generate`, `hub:append_log`,
`table:state`. Chaque destination reçoit son propre jeton. Les autres scopes
sont définis par le service et déclarés dans sa spec, sans joker.

Le hub émet ces jetons uniquement à un client service authentifié. La liste
autorisée de scopes est configurée côté hub ; le demandeur ne peut l'étendre.
La campagne doit être explicitement autorisée pour ce client ; une opération
MJ requiert le rôle `gm` de cette campagne et l'appartenance actuelle. Les
jetons machine n'héritent pas de droits de propriétaire et ne permettent
pas de modifier les choix d'une fiche. Ils n'usurpent pas un `sub` utilisateur.

REST et MCP HTTP utilisent `Authorization: Bearer …` sous TLS. Aucune clé
ni JWT en URL. En stdio, le lanceur transmet un chemin de fichier privé
`RPG_TOKEN_FILE` ; le serveur vérifie audience, issuer et expiration et
recharge le fichier si besoin avant chaque outil protégé. L'absence de jeton
ne donne accès qu'aux opérations publiques. Le token n'est jamais sur stdout
ni dans les arguments de ligne de commande.

## SSO des web UI

Choix : **redirection vers le hub**, flux Authorization Code avec PKCE S256.
Chaque service enregistre ses URI de retour exactes. `state` aléatoire lié à
la session locale, code à usage unique (60 s), vérificateur PKCE côté serveur
et échange de code côté serveur ; les jetons restent côté serveur.
Suivre [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700.html) pour protéger
le flux de redirection. Pas de jeton dans localStorage.

Chaque UI utilise son propre cookie opaque `__Host-rpg-session`,
`Secure; HttpOnly; SameSite=Lax; Path=/`, sans `Domain`. Le hub possède son
propre cookie ; le navigateur déjà connecté au hub reprend la redirection
sans nouvelle saisie. Le frontend React du hub utilise sa session de même
origine, et un proxy backend pour les appels privés aux autres services.
Ce choix évite qu'un sous-domaine puisse lire ou remplacer un cookie partagé
sur `.jdr.yvenat.eu`. Chaque action par cookie exige un token CSRF et une
vérification Origin ; GET reste sans effet d'écriture.

Le logout détruit la session locale ; un logout global révoque aussi la session
hub. Les jetons déjà émis peuvent rester valides jusqu'à leur expiration.
Pas de refresh JWT en v1 : la session serveur hub renouvelable émet de nouveaux
jetons après vérification de l'utilisateur et de ses appartenances actuelles.
Ces routes SSO sont à implémenter dans hub et les UI, pas dans l'émetteur dev.

## Développement sans hub

Installer les dépendances de `requirements-dev.txt` dans un environnement
dédié **où `rpg-kit` est installé** (le script importe `rpg_kit.identity` ; par
exemple `rpg-kit/.venv/bin/python`). Exécuter depuis la racine :

```sh
python scripts/dev-identity.py init
python scripts/dev-identity.py issue --subject user/julien \
  --audience rpg-characters --campaign campaign/demo=gm \
  --scope characters:read --scope characters:state \
  --output .local/identity/characters.token
python scripts/dev-identity.py issue --use service --subject service/gm-agents \
  --audience rpg-codex --campaign campaign/demo=gm --scope codex:read \
  --output .local/identity/codex.token
```

Clé privée PKCS8 et fichiers JWT en mode 600, dossier identité en 700.
Les fichiers ne sont jamais écrasés : utiliser une nouvelle destination.
`.local/` est hors Git. Le JWKS public peut être servi séparément en dev,
ou lu depuis le fichier configuré ; ne jamais servir le dossier de clé.
L'issuer dev est `urn:rpg:dev:local`. L'activer exige **deux** réglages
explicites : mode développement et issuer dev configuré. En production,
`rpg_kit.identity` refuse cet issuer même si mal configuré. Un issuer
dev ne s'expose pas sur le NAS. Ce script autorise l'opérateur local à créer
des identités et rôles de test ; il ne gère ni comptes ni appartenance réelle.

## Adoption et validation

Référence : `rpg-kit` (`rpg_kit.identity`, `rpg_kit.jwks`, `rpg_kit.secrets`,
`rpg_kit.hub` ; API et garanties dans `rpg-kit/README.md`). Chaque service
l'utilise sans la copier et y ajoute middleware, scopes par route, contrôles de
visibilité et politique d'accès (`permits` reste propre à chaque service, par
exemple `rpg-table/rpg_table/security.py`). Seuls les claims produits par
`verify_token` sont acceptés.

### Vendoring de rpg-kit

Les dépôts sont privés et `git` est absent des images de build : la roue
`rpg_kit-<version>-py3-none-any.whl` est copiée dans `<service>/vendor/` par
`rpg-kit/scripts/vendor.sh <service>`, épinglée par sha256 dans le Dockerfile et
un test d'origine du service (`tests/test_rpg_kit_origin.py`), et
installée par son chemin exact, sans index. `rpg-kit` n'est jamais une
dépendance résolvable du service (le nom n'est pas réservé sur PyPI).
Procédure complète, version et politique : `rpg-kit/README.md`
(« Distribution : roue vendue »). Toute modification de rpg-kit à diffuser
passe par un changement de version puis un vendoring groupé des services.

Les tests de rpg-kit couvrent signature, mauvais issuer/audience/algorithme,
expiration, claims manquants ou mal typés, durée maximale, clé inconnue,
rejet dev en prod et distinction machine/utilisateur ; les tests plateforme
(`tests/test_identity.py`) couvrent les droits et permissions des fichiers du
script d'émetteur dev. Les suites des services doivent en plus démontrer
absence de fuite de campagne, révocation d'appartenance lors des écritures,
autorisation par façade et flux SSO/CSRF. Une revue sécurité indépendante est
requise avant PASS. La bascule vers le hub remplacera explicitement les
issuers dev dans les configurations de chaque service.
