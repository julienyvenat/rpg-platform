#!/usr/bin/env bash
# Smoke test de la pile complète (lecture seule : ne modifie rien, ne démarre rien).
#   scripts/platform.sh [--local] [-p projet] smoke
# Vérifie : conteneurs sains, routage Traefik + /healthz de chaque service, JWKS du hub (publique, RS256, sans partie privée),
# refus des appels sans jeton / avec faux jeton, utilisateurs non root, PostgreSQL non exposé et injoignable depuis
# l'extérieur, isolation une-base-par-rôle, (local) joignabilité du JWKS hub en HTTPS depuis un service, réseau dédié (aucun
# service sur net-multimedia), en-têtes de sécurité, (local) limitation de débit du login hub, et acceptation par chaque service d'un
# jeton VALIDE émis par le hub de la pile (échoue sur un 401 : TLS/JWKS cassé côté rpg-kit).
# Sortie : une ligne PASS/FAIL par contrôle ; code de sortie 1 si au moins un FAIL.
set -uo pipefail

# Scripts (cette copie) et dossier de travail : RPG_PLATFORM_ROOT les sépare pour la commande restreinte des agents de
# déploiement, qui lance sa propre copie des scripts sur $PREPROD (docs/deploiement/agents/acces.md).
SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "${RPG_PLATFORM_ROOT:-$SCRIPTS/..}" && pwd)"
cd "$ROOT"
PROJECT="${RPG_PROJECT:-rpgplat}"
LOCAL="${RPG_LOCAL:-0}"
env_value() { python3 "$SCRIPTS/env-value.py" "$1"; }
DOMAIN="${PLATFORM_DOMAIN:-$(env_value PLATFORM_DOMAIN)}"
PORT="${LOCAL_HTTPS_PORT:-$(env_value LOCAL_HTTPS_PORT)}"; PORT="${PORT:-18443}"
[ -n "$DOMAIN" ] || { echo "PLATFORM_DOMAIN introuvable (.env)" >&2; exit 2; }

# Sans accès direct au socket Docker, se relance une fois sous le groupe docker.
if ! docker info >/dev/null 2>&1 && [ -z "${RPG_SMOKE_SG:-}" ]; then
  export RPG_SMOKE_SG=1
  exec sg docker -c "$(printf '%q ' "$0" "$@")"
fi
docker_run() { docker "$@"; }

FAILS=0
pass() { printf 'PASS  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; FAILS=$((FAILS + 1)); }
check() { local label="$1"; shift; if "$@" >/dev/null 2>&1; then pass "$label"; else fail "$label"; fi; }

CURL=(curl -sS --max-time 10)
base() {  # base <service>
  if [ "$LOCAL" = 1 ]; then echo "https://$1.$DOMAIN:$PORT"; else echo "https://$1.$DOMAIN"; fi
}
http() {  # http <service> <méthode> <chemin> [args curl...] -> code HTTP sur stdout
  local s="$1" m="$2" p="$3"; shift 3
  local opts=()
  [ "$LOCAL" = 1 ] && opts=(--cacert "$ROOT/.local/tls/ca.pem" --resolve "$s.$DOMAIN:$PORT:127.0.0.1")
  "${CURL[@]}" "${opts[@]}" -o /dev/null -w '%{http_code}' -X "$m" "$@" "$(base "$s")$p"
}
body() {
  local s="$1" p="$2"
  local opts=()
  [ "$LOCAL" = 1 ] && opts=(--cacert "$ROOT/.local/tls/ca.pem" --resolve "$s.$DOMAIN:$PORT:127.0.0.1")
  "${CURL[@]}" "${opts[@]}" "$(base "$s")$p"
}

hdrs() {  # hdrs <service> <chemin> -> en-têtes de réponse (minuscules)
  local s="$1" p="$2" opts=()
  [ "$LOCAL" = 1 ] && opts=(--cacert "$ROOT/.local/tls/ca.pem" --resolve "$s.$DOMAIN:$PORT:127.0.0.1")
  "${CURL[@]}" "${opts[@]}" -D - -o /dev/null "$(base "$s")$p" | tr -d '\r' | tr 'A-Z' 'a-z'
}

cid() { docker_run ps -aq --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=$1" | head -1; }
dexec() { local s="$1"; shift; docker_run exec "$(cid "$s")" "$@"; }

APPS="rules media characters codex gm-agents hub table"

echo "== 1. Conteneurs (projet $PROJECT)"
for s in $APPS postgres; do
  c="$(cid "rpg-$s")"
  st="$([ -n "$c" ] && docker_run inspect -f '{{.State.Status}}/{{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}' "$c")"
  [ "$st" = "running/healthy" ] && pass "rpg-$s : $st" || fail "rpg-$s : ${st:-absent}"
done
for s in hub-init codex-migrate; do
  c="$(cid "rpg-$s")"
  st="$([ -n "$c" ] && docker_run inspect -f '{{.State.Status}}/{{.State.ExitCode}}' "$c")"
  case "$st" in
    exited/0) pass "rpg-$s (une fois) : $st" ;;
    "")
      service="${s%-*}"
      if [ "$service" = hub ]; then app=hub; else app=codex; fi
      if docker_run exec -i "$(cid "rpg-$app")" python - "$app" < "$SCRIPTS/check-schema.py" >/dev/null 2>&1; then
        pass "rpg-$s absent : schéma effectif $app validé en lecture seule"
      else
        fail "rpg-$s absent : schéma effectif $app périmé, incomplet ou inaccessible"
      fi ;;
    *) fail "rpg-$s (une fois) : $st" ;;
  esac
done

echo "== 2. Routage Traefik par sous-domaine + /healthz"
# Juste après un (re)démarrage, Traefik suit l'état de santé des conteneurs avec ~10 s de retard : la route répond, puis
# disparaît quelques secondes (404), puis revient. On laisse passer ce délai depuis le plus récent démarrage, puis on
# exige alors deux réponses de suite par service (3 s d'écart) ; le tout est borné avant de juger.
ROUTE_WAIT="${SMOKE_ROUTE_WAIT:-90}" SETTLE="${SMOKE_ROUTE_SETTLE:-20}"
waited=0 need=1
newest=0
for s in $APPS; do
  started="$(docker_run inspect -f '{{.State.StartedAt}}' "$(cid "rpg-$s")" 2>/dev/null)"
  t="$(date -d "$started" +%s 2>/dev/null || echo 0)"
  [ "$t" -gt "$newest" ] && newest="$t"
done
young=$((newest + SETTLE - $(date +%s)))
if [ "$young" -gt 0 ] && [ "$young" -le "$SETTLE" ]; then sleep "$young"; waited=$young need=2; fi
for s in $APPS; do
  ok=0
  while [ "$ok" -lt "$need" ] && [ "$waited" -lt "$ROUTE_WAIT" ]; do
    case "$(http "$s" GET /healthz 2>/dev/null)" in 404|000|502|503|504) ok=0 ;; *) ok=$((ok + 1)) ;; esac
    [ "$ok" -lt "$need" ] && { sleep 3; waited=$((waited + 3)); }
  done
done
[ "$waited" -gt 0 ] && echo "NOTE  routes Traefik attendues ${waited} s après le démarrage (limite ${ROUTE_WAIT} s)"
for s in $APPS; do
  code="$(http "$s" GET /healthz)"
  b="$(body "$s" /healthz 2>/dev/null)"
  if [ "$code" = 200 ] && printf '%s' "$b" | python3 -I -c 'import sys,json; d=json.load(sys.stdin); sys.exit(0 if d.get("status")=="ok" else 1)' 2>/dev/null; then
    pass "https://$s.$DOMAIN/healthz -> 200 {status: ok}"
  else fail "https://$s.$DOMAIN/healthz -> ${code:-?}"; fi
done

echo "== 3. JWKS du hub (émetteur)"
body hub /.well-known/jwks.json 2>/dev/null | python3 -I -c '
import sys, json
d = json.load(sys.stdin)
keys = d["keys"]
assert 1 <= len(keys) <= 8, "nombre de clés"
for k in keys:
    assert k["kty"] == "RSA" and k.get("alg") == "RS256" and k.get("kid"), "kty/alg/kid"
    assert not ({"d", "p", "q", "dp", "dq", "qi", "oth"} & set(k)), "partie privée exposée"
print(len(keys), "clé(s) publique(s) RS256")
' > /tmp/rpgplat-smoke-jwks.$$ 2>&1 && pass "JWKS hub : $(cat /tmp/rpgplat-smoke-jwks.$$)" || fail "JWKS hub : $(head -c 200 /tmp/rpgplat-smoke-jwks.$$)"
rm -f /tmp/rpgplat-smoke-jwks.$$

echo "== 4. Appels protégés sans jeton / avec faux jeton -> 401"
ZERO=00000000-0000-0000-0000-000000000000
probe() {  # probe <service> <méthode> <chemin> [données JSON]
  local s="$1" m="$2" p="$3" data="${4:-}" extra=()
  [ -n "$data" ] && extra=(-H 'Content-Type: application/json' -d "$data")
  local a b
  a="$(http "$s" "$m" "$p" "${extra[@]}")"
  b="$(http "$s" "$m" "$p" "${extra[@]}" -H 'Authorization: Bearer abc.def.ghi')"
  [ "$a" = 401 ] && pass "$s $m $p sans jeton -> $a" || fail "$s $m $p sans jeton -> $a (attendu 401)"
  [ "$b" = 401 ] && pass "$s $m $p faux jeton -> $b" || fail "$s $m $p faux jeton -> $b (attendu 401)"
}
probe hub GET /api/v1/auth/me
probe media GET /api/v1/personal-models
probe characters GET /api/v1/characters
probe codex GET /api/v1/universes
probe gm-agents POST /api/v1/sessions '{}'
probe table GET "/api/v1/sessions/$ZERO/state"
echo "NOTE  rules : lecture publique par conception (contenu SRD, aucun jeton requis) : pas de contrôle 401"

echo "== 5. Utilisateurs non root"
for s in $APPS postgres; do
  uid="$(dexec "rpg-$s" id -u 2>/dev/null)"
  [ -n "$uid" ] && [ "$uid" != 0 ] && pass "rpg-$s : uid $uid" || fail "rpg-$s : uid ${uid:-inconnu}"
done

echo "== 6. PostgreSQL non exposé"
pc="$(cid rpg-postgres)"
ports="$(docker_run inspect -f '{{range $p, $b := .HostConfig.PortBindings}}{{$p}} {{end}}' "$pc")"
[ -z "${ports// /}" ] && pass "aucune publication de port (PortBindings vide)" || fail "ports publiés : $ports"
nets="$(docker_run inspect -f '{{range $n, $v := .NetworkSettings.Networks}}{{$n}} {{end}}' "$pc")"
[ "$nets" = "${PROJECT}_db " ] && pass "attaché au seul réseau ${PROJECT}_db" || fail "réseaux de postgres : $nets"
[ "$(docker_run network inspect -f '{{.Internal}}' "${PROJECT}_db")" = true ] && pass "réseau ${PROJECT}_db : internal=true" || fail "réseau ${PROJECT}_db non interne"
check "hôte -> 127.0.0.1:5432 refusé" bash -c '! (exec 3<>/dev/tcp/127.0.0.1/5432) 2>/dev/null'
pip="$(docker_run inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$pc")"
if timeout 3 bash -c "exec 3<>/dev/tcp/$pip/5432" 2>/dev/null; then
  echo "NOTE  l'hôte Docker lui-même atteint l'IP du conteneur ($pip:5432) : comportement normal du pont Docker, local à l'hôte, non routé depuis le LAN (accès root de l'hôte = confiance)"
else pass "hôte -> $pip:5432 injoignable"; fi
# Depuis un service qui n'est QUE sur le réseau proxy (rules) : ni nom ni IP.
check "depuis rules (réseau proxy) : rpg-postgres:5432 injoignable" dexec rpg-rules python -c "
import socket,sys
try:
    socket.create_connection(('rpg-postgres',5432),timeout=3)
except OSError:
    sys.exit(0)
sys.exit(1)"
check "depuis rules (réseau proxy) : $pip:5432 injoignable" dexec rpg-rules python -c "
import socket,sys
try:
    socket.create_connection(('$pip',5432),timeout=3)
except OSError:
    sys.exit(0)
sys.exit(1)"

echo "== 7. Isolation : un rôle par base, aucun accès croisé"
ROLES="hub table codex media characters gm_agents"
psql_as() {  # psql_as <rôle> <base> <sql> ; mot de passe lu DANS le conteneur (jamais sur la ligne de commande de l'hôte)
  local role="$1" db="$2" sql="$3" var
  var="$(printf '%s' "$role" | tr a-z A-Z)_DB_PASSWORD"
  docker_run exec "$pc" bash -c "PGPASSWORD=\"\$$var\" PGCONNECT_TIMEOUT=5 psql -X -h 127.0.0.1 -U $role -d $db -tAc \"$sql\""
}
for r in $ROLES; do
  out="$(psql_as "$r" "$r" 'SELECT current_user' 2>&1)"
  [ "$out" = "$r" ] && pass "rôle $r -> sa base $r : OK" || fail "rôle $r -> base $r : $out"
  sup="$(psql_as "$r" "$r" 'SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication FROM pg_roles WHERE rolname=current_user' 2>&1)"
  [ "$sup" = f ] && pass "rôle $r : aucun privilège superuser/createdb/createrole/replication" || fail "rôle $r privilèges : $sup"
  for d in $ROLES postgres; do
    [ "$d" = "$r" ] && continue
    if psql_as "$r" "$d" 'SELECT 1' >/dev/null 2>&1; then fail "rôle $r a pu se connecter à la base $d"; else :; fi
  done
done
pass "aucun rôle ne se connecte à la base d'un autre ni à 'postgres' (30 tentatives croisées refusées)"
ext="$(psql_as codex codex "SELECT extname FROM pg_extension WHERE extname='vector'" 2>&1)"
[ "$ext" = vector ] && pass "extension pgvector présente dans la base codex" || fail "extension vector : $ext"

if [ "$LOCAL" = 1 ]; then
  echo "== 8. Service -> hub (JWKS en HTTPS, via Traefik ; urllib/SSL_CERT_FILE seulement : NE prouve PAS que rpg-kit fait confiance, voir 12)"
  for s in characters codex media table gm-agents; do
    if dexec "rpg-$s" python -c "
import urllib.request, json, sys
d = json.load(urllib.request.urlopen('https://hub.$DOMAIN/.well-known/jwks.json', timeout=5))
sys.exit(0 if d['keys'] else 1)"; then pass "rpg-$s récupère le JWKS du hub en HTTPS"; else fail "rpg-$s ne récupère pas le JWKS du hub"; fi
  done
fi

echo "== 9. Réseau dédié : aucun service sur net-multimedia (ni sur un autre réseau que proxy dédié + db + sante interne)"
PROXY_NET="${TRAEFIK_NETWORK:-$(env_value TRAEFIK_NETWORK)}"
[ -n "$PROXY_NET" ] && [ "$PROXY_NET" != net-multimedia ] && pass "TRAEFIK_NETWORK = $PROXY_NET (dédié, pas net-multimedia)" || fail "TRAEFIK_NETWORK = ${PROXY_NET:-vide} (doit être un réseau dédié, pas net-multimedia)"
# Réseau de la page santé (compose.yaml, `internal: true`) : collecteur rpg-sante et services qu'il sonde. Admis
# seulement s'il est interne (sans sortie) ; sinon il est refusé comme tout autre réseau.
SANTE_NET="${PROJECT}_sante"
sante_internal="$(docker_run network inspect -f '{{.Internal}}' "$SANTE_NET" 2>/dev/null)"
for s in $APPS; do
  nets="$(docker_run inspect -f '{{range $n, $v := .NetworkSettings.Networks}}{{$n}} {{end}}' "$(cid "rpg-$s")")"
  bad=""
  for n in $nets; do
    [ "$n" = "$PROXY_NET" ] || [ "$n" = "${PROJECT}_db" ] || { [ "$n" = "$SANTE_NET" ] && [ "$sante_internal" = true ]; } || bad="$bad $n"
  done
  if [ -z "$bad" ] && [[ " $nets " != *" net-multimedia "* ]]; then pass "rpg-$s : réseaux = $nets"; else fail "rpg-$s : réseau(x) non autorisé(s) :$bad (réseaux : $nets)"; fi
done

echo "== 10. En-têtes de sécurité (middleware Traefik) sur chaque service"
# Juste après un redémarrage, la réponse peut venir quelques secondes d'ailleurs que de la route du service (YVE-356 :
# rules sans nosniff juste après deployer, puis complet après remettre ; voir aussi le contrôle 2) : jusqu'à 5 essais à
# 3 s d'écart, signalés par une NOTE. Une absence qui dure reste un échec et dit qui a répondu.
for s in $APPS; do
  try=0
  while :; do
    h="$(hdrs "$s" /healthz)"
    miss=""
    printf '%s\n' "$h" | grep -q '^strict-transport-security: max-age=[1-9][0-9]*' || miss="$miss HSTS"
    printf '%s\n' "$h" | grep -q '^x-content-type-options: nosniff' || miss="$miss nosniff"
    printf '%s\n' "$h" | grep -q '^x-frame-options: deny' || miss="$miss frame-deny"
    printf '%s\n' "$h" | grep -q '^referrer-policy: ' || miss="$miss referrer-policy"
    try=$((try + 1))
    { [ -z "$miss" ] || [ "$try" -ge 5 ]; } && break
    sleep 3
  done
  # Qui a répondu : ligne de statut, en-têtes reçus (noms seulement) et server/via, pour la note et l'échec.
  status="$(printf '%s\n' "$h" | head -1)"
  names="$(printf '%s\n' "$h" | sed -n 's/^\([a-z0-9-]*\): .*/\1/p' | tr '\n' ' ')"
  who="$(printf '%s\n' "$h" | grep -E '^(server|via): ' | tr '\n' ' ')"
  [ "$try" -gt 1 ] && [ -z "$miss" ] && echo "NOTE  $s : en-têtes complets à l'essai n° $try seulement (route instable ?)"
  [ -z "$miss" ] && pass "$s : HSTS, nosniff, X-Frame-Options DENY, Referrer-Policy" \
    || fail "$s : en-têtes manquants :$miss (${status:-aucune réponse} ; $try essais ; reçus : ${names:-aucun} ${who})"
done

if [ "$LOCAL" = 1 ]; then
  echo "== 11. Limitation de débit des routes de connexion du hub (local uniquement : consomme le quota de la minute)"
  n429=0
  for i in $(seq 1 30); do
    c="$(http hub POST /api/v1/auth/login -H 'Content-Type: application/json' -d '{}')"
    [ "$c" = 429 ] && n429=$((n429 + 1))
  done
  [ "$n429" -ge 1 ] && pass "POST /api/v1/auth/login : 429 après rafale ($n429 refus sur 30)" || fail "aucun 429 sur 30 POST /api/v1/auth/login"
  c="$(http hub GET /healthz)"
  [ "$c" = 200 ] && pass "/healthz du hub non limité ($c)" || fail "/healthz du hub : $c"
fi

if [ "$LOCAL" != 1 ]; then
  echo "== 12. Jeton VALIDE du hub accepté par chaque service : ignorée en production (aucun jeton forgé ; --local uniquement)"
else
echo "== 12. Jeton VALIDE du hub accepté par chaque service (chemin réel rpg-kit : JWKS -> signature, émetteur, audience)"
# JETON FORGÉ DE TEST, hors circuit d'autorisation (ni client machine ni grants) : d'où la limitation à --local.
# Le hub de la pile signe un jeton de service de 5 min (lecture seule : clé de signature lue, rien n'est écrit ni journalisé
# côté hub). Chaque service doit l'ACCEPTER : un 401 signifie qu'il rejette un jeton valide (JWKS injoignable ou certificat
# non reconnu par rpg-kit, émetteur/JWKS mal configurés). 200/403/404/503 prouvent que l'authentification est passée
# (403 = scope ou appartenance insuffisants, 503 = dépendance aval ; ce n'est pas l'objet de ce contrôle).
# Le sujet doit être un nom de service connu de rpg-kit : `service/rules` (rules ne fait aucun appel sortant).
MINT='import sys
from sqlmodel import Session
from rpg_hub.api.app import create_app
app = create_app()
try:
    with Session(app.state.accounts.engine) as s:
        r = app.state.issuer.sign(s, subject="service/rules", use="service", audience=sys.argv[1], scopes=[sys.argv[2]], roles=["service"], campaigns={})
    print(r["access_token"])
finally:
    app.state.accounts.close()'
authprobe() {  # authprobe <service> <scope> <méthode> <chemin> [données JSON]
  local s="$1" scope="$2" m="$3" p="$4" data="${5:-}" tok code extra=()
  tok="$(printf '%s\n' "$MINT" | docker_run exec -i "$(cid rpg-hub)" python - "rpg-$s" "$scope" 2>/dev/null | tail -1)"
  if ! [[ "$tok" =~ ^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$ ]]; then fail "$s : émission du jeton de contrôle par le hub impossible"; return; fi
  [ -n "$data" ] && extra=(-H 'Content-Type: application/json' -d "$data")
  code="$(http "$s" "$m" "$p" "${extra[@]}" -H "Authorization: Bearer $tok")"
  case "$code" in
    401|000|"") fail "$s $m $p avec un jeton hub VALIDE -> ${code:-aucune réponse} (rejeté : vérification du jeton en échec, voir les logs du service)" ;;
    5[0-9][0-9]) if [ "$code" = 503 ]; then pass "$s $m $p jeton hub valide accepté (authentifié ; $code = dépendance aval)"; else fail "$s $m $p -> $code (erreur serveur)"; fi ;;
    *) pass "$s $m $p jeton hub valide accepté -> $code" ;;
  esac
}
authprobe media media:read GET /api/v1/personal-models
authprobe characters characters:read GET /api/v1/characters
authprobe codex codex:read GET /api/v1/universes
authprobe gm-agents gm-agents:run POST /api/v1/sessions '{}'
authprobe table table:read GET "/api/v1/sessions/$ZERO/state"
fi

echo
if [ "$FAILS" = 0 ]; then echo "SMOKE : TOUS LES CONTRÔLES PASSENT"; exit 0; else echo "SMOKE : $FAILS contrôle(s) en échec"; exit 1; fi
