#!/usr/bin/env bash
# Accès des agents de déploiement à la préprod (CDC Agents de déploiement, lot 1) : à lancer par Julien, en root.
#   sudo bash deploy/preprod/agent/install.sh --preprod <dossier de la préprod> --production <dossier de production> \
#        --commit <commit de rpg-platform sur main> [--reseau-traefik proxy-rpg-preprod]
#   sudo bash deploy/preprod/agent/install.sh --revoquer        # tout couper : compte verrouillé, sudo et clés retirés
# Installe (idempotent) : copie des scripts au commit donné dans /usr/local/lib/rpg-preprod (root), commande restreinte
# /usr/local/sbin/rpg-preprod-agent, compte rpg-preprod (sans mot de passe, hors docker/sudo), une règle sudo vers la
# commande, deux clés SSH limitées (préprod, recette), le journal /var/log/rpg-preprod/agents.log, la paire age de la
# préprod, le jeton GitHub de lecture (demandé, jamais affiché) et l'autorisation SSH du compte (sshd vérifié, pas relancé).
# Rien n'est fait sur la production. Référence : docs/deploiement/agents/acces.md.
set -euo pipefail

USER_NAME=rpg-preprod
HOME_DIR=/var/lib/rpg-preprod
LIB=/usr/local/lib/rpg-preprod
BIN=/usr/local/sbin/rpg-preprod-agent
ETC=/etc/rpg-preprod
KEYS=/root/rpg-preprod-cles
LOG_DIR=/var/log/rpg-preprod
SUDOERS=/etc/sudoers.d/rpg-preprod-agent
SSHD_DROPIN=/etc/ssh/sshd_config.d/rpg-preprod.conf
BINDS=/var/lib/rpg-preprod/binds
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"

die() { echo "erreur : $*" >&2; exit 1; }
step() { echo "== $*"; }
[ "$(id -u)" = 0 ] || die "à lancer avec sudo"

PREPROD="" PRODUCTION="" COMMIT="" REVOKE=0 PROXY_NETWORK=proxy-rpg-preprod
while [ $# -gt 0 ]; do
  case "$1" in
    --preprod) PREPROD="${2:?}"; shift 2 ;;
    --commit) COMMIT="${2:?}"; shift 2 ;;
    --production) PRODUCTION="${2:?}"; shift 2 ;;
    --reseau-traefik) PROXY_NETWORK="${2:?}"; shift 2 ;;
    --revoquer) REVOKE=1; shift ;;
    *) die "option inconnue : $1" ;;
  esac
done

if [ "$REVOKE" = 1 ]; then
  step "Révocation complète des accès des agents"
  if id "$USER_NAME" >/dev/null 2>&1; then usermod -L -s /usr/sbin/nologin "$USER_NAME"; fi
  rm -f "$SUDOERS" "$HOME_DIR/.ssh/authorized_keys"
  echo "compte $USER_NAME verrouillé, règle sudo et clés SSH retirées. Reste à faire dans Paperclip et GitHub :"
  echo "  mettre les trois agents en pause, révoquer la clé Claude API et les jetons GitHub (docs/deploiement/agents/acces.md#révoquer)"
  exit 0
fi

[ -n "$PREPROD" ] && [ -n "$PRODUCTION" ] && [ -n "$COMMIT" ] \
  || die "usage : sudo bash $0 --preprod <dossier> --production <dossier> --commit <commit de rpg-platform sur main>"
for c in git python3 docker age age-keygen ssh-keygen visudo sshd sudo runuser; do
  command -v "$c" >/dev/null || die "$c introuvable"
done
PREPROD="$(realpath -e "$PREPROD")"
grep -qx 'RPG_IMAGE_TAG=preprod' "$PREPROD/.env" || die "$PREPROD/.env n'est pas celui d'une préprod (RPG_IMAGE_TAG=preprod attendu)"

step "1. Scripts de la commande restreinte au commit $COMMIT (copie root, jamais celle de la préprod)"
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*'
SHA="$(git -C "$REPO" rev-parse --verify "$COMMIT^{commit}")" || die "commit inconnu dans $REPO : $COMMIT"
git -C "$REPO" merge-base --is-ancestor "$SHA" origin/main \
  || die "$SHA n'est pas sur origin/main de $REPO (git -C $REPO fetch) : seule une version relue s'installe"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
git -C "$REPO" archive "$SHA" | tar -x -C "$tmp"
for f in scripts/platform.sh scripts/compose-guard.py deploy/preprod/agent/rpg-preprod-agent; do
  [ -f "$tmp/$f" ] || die "$f absent du commit $SHA"
done
echo "$SHA" > "$tmp/VERSION"
chown -R root:root "$tmp"; chmod -R go-w "$tmp"; chmod 755 "$tmp"
rm -rf "$LIB.old"; [ -d "$LIB" ] && mv "$LIB" "$LIB.old"
mv "$tmp" "$LIB"; trap - EXIT; rm -rf "$LIB.old"
install -o root -g root -m 755 "$LIB/deploy/preprod/agent/rpg-preprod-agent" "$BIN"
echo "$LIB @ ${SHA:0:12}, $BIN"

step "2. Compte $USER_NAME (clé seulement, hors docker, sudo et administrateurs)"
if ! id "$USER_NAME" >/dev/null 2>&1; then
  useradd --system --create-home --home-dir "$HOME_DIR" --shell /bin/sh "$USER_NAME"
fi
# Aucun mot de passe ('*'), mais pas verrouillé ('!') : sshd refuse aussi les clés d'un compte verrouillé
# (« not allowed because account is locked »). Seule la révocation (--revoquer) le verrouille.
usermod -s /bin/sh -p '*' "$USER_NAME"
# Dossier personnel à root : le compte ne peut ni remplacer .ssh ni y ajouter une clé.
chown root:root "$HOME_DIR"; chmod 755 "$HOME_DIR"
for g in docker sudo adm administrators wheel lxd; do
  if id -nG "$USER_NAME" | tr ' ' '\n' | grep -qx "$g"; then gpasswd -d "$USER_NAME" "$g" >/dev/null; fi
done
echo "groupes : $(id -nG "$USER_NAME")"

step "3. Configuration, paire age et jeton GitHub de la préprod ($ETC, root seulement)"
install -d -o root -g root -m 700 "$ETC"
printf 'PREPROD=%s\nLIB=%s\nRENDER_USER=%s\nPROXY_NETWORK=%s\nBINDS_ROOT=%s\n' "$PREPROD" "$LIB" "$USER_NAME" "$PROXY_NETWORK" \
  "$BINDS" > "$ETC/agent.conf"
chmod 600 "$ETC/agent.conf"
if [ ! -f "$ETC/age-identity.txt" ]; then (umask 077; age-keygen -o "$ETC/age-identity.txt" 2>/dev/null); fi
AGE_PUB="$(age-keygen -y "$ETC/age-identity.txt")"
if [ ! -s "$ETC/git-credentials" ]; then
  read -r -s -p "Jeton GitHub fin en LECTURE SEULE des dépôts rpg-* (jdr-deploiement/github-lecture, non affiché) : " token; echo
  [[ "$token" =~ ^github_pat_[A-Za-z0-9_]+$ ]] || die "jeton GitHub fin attendu (github_pat_…)"
  (umask 077; printf 'https://x-access-token:%s@github.com\n' "$token" > "$ETC/git-credentials"); unset token
fi
echo "agent.conf, age-identity.txt, git-credentials : $(stat -c '%a %U' "$ETC/agent.conf" "$ETC/age-identity.txt" "$ETC/git-credentials" | tr '\n' ' ')"

step "4. Dépôts de la préprod : origine GitHub en HTTPS (le jeton ci-dessus ; plus la clé SSH de Julien)"
for repo in rpg-platform rpg-rules rpg-media rpg-characters rpg-codex rpg-gm-agents rpg-hub rpg-table; do
  dir="$PREPROD"; [ "$repo" = rpg-platform ] || dir="$PREPROD/$repo"
  [ -d "$dir/.git" ] && [ ! -L "$dir" ] || die "$dir absent ou lien symbolique : cloner les huit dépôts dans la préprod d'abord"
  git -C "$dir" remote set-url origin "https://github.com/julienyvenat/$repo.git"
done
echo "origines : https://github.com/julienyvenat/<dépôt>.git"

step "4 bis. Rendu de compose par $USER_NAME : préprod lisible, secrets de la production illisibles"
# La commande restreinte fait rendre la configuration compose par ce compte (jamais par root) : un compose de main ne
# peut donc pas y faire entrer un fichier de la production (include, env_file…). Il doit lire le .env de la préprod.
for f in "$PREPROD/.env" "$PREPROD/compose.override.yaml"; do
  [ -f "$f" ] && { chgrp "$USER_NAME" "$f"; chmod 640 "$f"; }
done
sudo -u "$USER_NAME" test -r "$PREPROD/.env" || die "$USER_NAME ne lit pas $PREPROD/.env (dossiers parents non traversables ?)"
PRODUCTION="$(realpath -e "$PRODUCTION")"
[ "$PRODUCTION" != "$PREPROD" ] || die "--production et --preprod désignent le même dossier"
while IFS= read -r -d '' f; do
  if sudo -u "$USER_NAME" test -r "$f"; then
    die "$USER_NAME peut lire $f : chmod 600 (ou o-r) sur les secrets de la production avant de continuer"
  fi
done < <(find "$PRODUCTION" -maxdepth 1 \( -name '.env*' ! -name '.env.example' -o -name compose.override.yaml \) -print0)
for d in "$PRODUCTION/.local" "$PRODUCTION/backups"; do
  [ -d "$d" ] && sudo -u "$USER_NAME" test -r "$d" && die "$USER_NAME peut lister $d : chmod o-rwx avant de continuer"
done
echo "$PREPROD/.env lisible par $USER_NAME (640) ; secrets de $PRODUCTION illisibles par lui"

step "4 ter. Réseau Traefik propre à la préprod ($PROXY_NETWORK)"
# La préprod ne partage pas le réseau des services de la production : sinon un conteneur de la préprod les joindrait en
# direct, sans Traefik (limitation de débit, HUB_TRUSTED_PROXIES).
[ "$PROXY_NETWORK" != proxy-rpg ] || die "proxy-rpg est le réseau de la production : réseau propre à la préprod exigé"
docker network inspect "$PROXY_NETWORK" >/dev/null 2>&1 \
  || die "réseau $PROXY_NETWORK absent : docker network create $PROXY_NETWORK, puis l'ajouter aux réseaux du Traefik (docs/deploiement/agents/acces.md#réseau-traefik-de-la-préprod)"
members="$(docker network inspect "$PROXY_NETWORK" --format '{{range .Containers}}{{.Name}} {{end}}')"
[[ " $members " == *" traefik "* ]] || die "le conteneur traefik n'est pas relié à $PROXY_NETWORK : l'ajouter à ses réseaux et le recréer"
for m in $members; do
  case "$m" in traefik|rpgplat-preprod-*) ;; *) die "$m est relié à $PROXY_NETWORK : seuls traefik et la préprod le sont" ;; esac
done
SUBNET="$(docker network inspect "$PROXY_NETWORK" --format '{{(index .IPAM.Config 0).Subnet}}')"
echo "$PROXY_NETWORK : $SUBNET, membres : $members"

step "4 quater. Montages des conteneurs : copies de root hors de la préprod ($BINDS)"
# Aucun conteneur ne monte un chemin de \$PREPROD (un commit de main pourrait le remplacer par un lien que Docker suivrait).
install -d -o root -g root -m 755 "$BINDS" "$BINDS/hub-identity" "$BINDS/provider-key"
# postgres-init : contenu remplacé SUR PLACE. Un Postgres déjà démarré garde le montage du dossier d'origine : remplacer le
# dossier lui laisserait l'ancien, supprimé et vide, et `remettre` (restore.sh) n'y trouverait plus 10-roles.sh (YVE-279).
# début postgres-init
[ ! -L "$BINDS/postgres-init" ] || die "$BINDS/postgres-init est un lien symbolique : rien n'a été modifié"
rm -rf "$BINDS/postgres-init.new"; cp -r "$LIB/deploy/postgres/init" "$BINDS/postgres-init.new"
chown -R root:root "$BINDS/postgres-init.new"; chmod -R go-w,a+rX "$BINDS/postgres-init.new"
install -d -o root -g root -m 755 "$BINDS/postgres-init"
find "$BINDS/postgres-init" -mindepth 1 -delete
cp -a "$BINDS/postgres-init.new/." "$BINDS/postgres-init/"; rm -rf "$BINDS/postgres-init.new"
# fin postgres-init
for svc in media table codex characters; do
  if [ ! -d "$BINDS/hub-identity/$svc" ]; then
    src="$PREPROD/.local/hub-identity/$svc"
    if [ -d "$src" ] && [ ! -L "$src" ]; then cp -a "$src" "$BINDS/hub-identity/$svc"
    else install -d -m 700 "$BINDS/hub-identity/$svc"; fi
  fi
done
# Clé maître des fournisseurs d'IA (hub, media, gm-agents) : master.key placée par Julien ; absente = fonction désactivée en préprod.
for svc in hub media gm-agents; do
  if [ ! -d "$BINDS/provider-key/$svc" ]; then
    src="$PREPROD/.local/provider-key/$svc"
    if [ -d "$src" ] && [ ! -L "$src" ] && [ ! -L "$PREPROD/.local" ] && [ ! -L "$PREPROD/.local/provider-key" ]; then
      cp -a "$src" "$BINDS/provider-key/$svc"
    else
      prefix="$(echo "$svc" | tr a-z- A-Z_)"
      uid="$(sed -n "s/^${prefix}_UID=\([0-9][0-9]*\)$/\1/p" "$PREPROD/.env" | tail -1)"
      install -d -o "${uid:-10001}" -m 700 "$BINDS/provider-key/$svc"
    fi
  fi
done
python3 -I - "$PREPROD/.env" "$BINDS" "$PROXY_NETWORK" "$SUBNET" <<'PY'
import pathlib, re, sys
env, binds = pathlib.Path(sys.argv[1]), sys.argv[2]
want = {'POSTGRES_INIT_DIRECTORY': f'{binds}/postgres-init', 'MEDIA_HUB_TOKEN_DIRECTORY': f'{binds}/hub-identity/media',
        'TABLE_HUB_SECRET_DIRECTORY': f'{binds}/hub-identity/table', 'CODEX_HUB_SECRET_DIRECTORY': f'{binds}/hub-identity/codex',
        'CHARACTERS_HUB_SECRET_DIRECTORY': f'{binds}/hub-identity/characters',
        'HUB_PROVIDER_KEY_DIRECTORY': f'{binds}/provider-key/hub', 'MEDIA_PROVIDER_KEY_DIRECTORY': f'{binds}/provider-key/media',
        'GM_AGENTS_PROVIDER_KEY_DIRECTORY': f'{binds}/provider-key/gm-agents',
        'TRAEFIK_NETWORK': sys.argv[3], 'HUB_TRUSTED_PROXIES': sys.argv[4]}
text = env.read_text()
for key, value in want.items():
    line = f'{key}={value}'
    text, n = re.subn(rf'(?m)^{key}=.*$', lambda m: line, text)
    if not n:
        text = text.rstrip('\n') + '\n' + line + '\n'
env.write_text(text)
PY
echo "$BINDS : postgres-init (copie de $LIB), hub-identity/{media,table,codex,characters}, provider-key/{hub,media,gm-agents}"
echo ".env de la préprod : montages ci-dessus, TRAEFIK_NETWORK=$PROXY_NETWORK, HUB_TRUSTED_PROXIES=$SUBNET"

NEW_KEYS=0  # 1 : première installation (ou clés effacées) : la liste des actions de Julien s'affiche à la fin
step "5. Clés SSH des agents (privées dans $KEYS, à copier dans Paperclip Secrets puis à effacer)"
install -d -o root -g root -m 700 "$KEYS"
for role in preprod recette; do
  # Réinstallation : la clé privée est effacée après son dépôt dans Paperclip ; on garde la publique, sinon les agents
  # perdraient l'accès. Une nouvelle paire n'est créée qu'à la première installation (ou après effacement des deux).
  [ -f "$KEYS/$role.pub" ] || { rm -f "$KEYS/$role"; ssh-keygen -q -t ed25519 -N '' -C "jdr-agent-$role" -f "$KEYS/$role"; NEW_KEYS=1; }
done
install -d -o root -g root -m 755 "$HOME_DIR/.ssh"
{
  for role in preprod recette; do
    printf 'restrict,command="sudo -n %s %s" %s\n' "$BIN" "$role" "$(cat "$KEYS/$role.pub")"
  done
} > "$HOME_DIR/.ssh/authorized_keys.new"
chown root:root "$HOME_DIR/.ssh/authorized_keys.new"; chmod 644 "$HOME_DIR/.ssh/authorized_keys.new"
mv -f "$HOME_DIR/.ssh/authorized_keys.new" "$HOME_DIR/.ssh/authorized_keys"
echo "authorized_keys (root, non modifiable par $USER_NAME) : 2 clés limitées à $BIN"

step "6. Règle sudo unique vers la commande restreinte"
cat > "$SUDOERS.new" <<EOF
# Agents de déploiement JDR 4.0 (rpg-platform/docs/deploiement/agents/acces.md) : seule commande permise à $USER_NAME.
Defaults!$BIN env_keep += "SSH_ORIGINAL_COMMAND SSH_CLIENT"
$USER_NAME ALL=(root) NOPASSWD: $BIN preprod, $BIN recette
EOF
chmod 440 "$SUDOERS.new"
visudo -cf "$SUDOERS.new" >/dev/null || { rm -f "$SUDOERS.new"; die "règle sudo invalide"; }
mv -f "$SUDOERS.new" "$SUDOERS"
echo "$SUDOERS"

step "7. Journal du NAS"
install -d -o root -g "$USER_NAME" -m 750 "$LOG_DIR"
touch "$LOG_DIR/agents.log"; chown root:"$USER_NAME" "$LOG_DIR/agents.log"; chmod 640 "$LOG_DIR/agents.log"
echo "$LOG_DIR/agents.log (écriture root, lecture $USER_NAME)"

step "8. Autorisation SSH du compte (vérifiée ; sshd n'est pas relancé)"
# AllowUsers s'additionne d'un fichier à l'autre ; s'il n'y en avait aucun, en ajouter un bloquerait tous les autres comptes.
rm -f "$SSHD_DROPIN"
before="$(sshd -T -C user=root,host=nas,addr=127.0.0.1 2>/dev/null | sed -n 's/^allowusers //p' | tr '\n' ' ')"
[ -n "$before" ] || die "sshd n'a aucune liste AllowUsers : en ajouter une bloquerait les autres comptes ; ajouter à la main les comptes autorisés (AllowUsers <comptes> $USER_NAME) puis relancer"
cat > "$SSHD_DROPIN" <<EOF
# Agents de déploiement JDR 4.0 : le compte rpg-preprod se connecte par clé seulement, sans terminal ni tunnel.
AllowUsers $USER_NAME
Match User $USER_NAME
    AuthenticationMethods publickey
    PasswordAuthentication no
    AllowTcpForwarding no
    AllowAgentForwarding no
    AllowStreamLocalForwarding no
    X11Forwarding no
    PermitTunnel no
    PermitTTY no
EOF
grep -qE '^\s*Include\s+/etc/ssh/sshd_config.d/' /etc/ssh/sshd_config \
  || { rm -f "$SSHD_DROPIN"; die "/etc/ssh/sshd_config n'inclut pas sshd_config.d : ajouter AllowUsers $USER_NAME à la main"; }
sshd -t || { rm -f "$SSHD_DROPIN"; die "configuration sshd invalide : rien n'est changé"; }
OPERATOR="${SUDO_USER:-julieny}"
allowed="$(sshd -T -C user="$OPERATOR",host=nas,addr=127.0.0.1 2>/dev/null | sed -n 's/^allowusers //p' | tr '\n' ' ')"
for u in "$OPERATOR" "$USER_NAME"; do
  [[ " $allowed " == *" $u "* ]] || { rm -f "$SSHD_DROPIN"; die "sshd n'autoriserait pas $u (AllowUsers : $allowed) : rien n'est changé"; }
done
echo "AllowUsers effectif : $allowed"

step "9. Essai local de la commande restreinte"
if sudo -u "$USER_NAME" env SSH_ORIGINAL_COMMAND='docker ps' sudo -n "$BIN" recette >/dev/null 2>&1; then
  die "docker ps accepté : la commande restreinte ne fonctionne pas"
fi
sudo -u "$USER_NAME" env SSH_ORIGINAL_COMMAND=etat sudo -n "$BIN" recette >/dev/null 2>&1 \
  || die "etat refusé par la commande restreinte (voir $LOG_DIR/agents.log)"
tail -n 2 "$LOG_DIR/agents.log"

if [ "$NEW_KEYS" = 1 ]; then
cat <<EOF

Installation terminée. À faire par Julien, dans cet ordre :
  1. sudo systemctl reload ssh         (prend en compte AllowUsers $USER_NAME ; les sessions ouvertes ne sont pas coupées)
  2. Paperclip, Secrets : créer jdr-deploiement/ssh-preprod avec le contenu de $KEYS/preprod
                          et jdr-deploiement/ssh-recette avec celui de $KEYS/recette (sudo cat, dans un terminal privé)
  3. sudo shred -u $KEYS/preprod $KEYS/recette
  4. Dans $PREPROD/.env, ajouter la clé publique age de la préprod à BACKUP_AGE_RECIPIENT ou BACKUP_AGE_RECIPIENTS_FILE :
       $AGE_PUB
Clé d'hôte du NAS, pour le known_hosts des agents :
  $(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)
EOF
else
cat <<EOF

Réinstallation terminée au commit ${SHA:0:12}. Clés des agents, jeton GitHub et identité age gardés : rien d'autre à faire
(sudo systemctl reload ssh seulement si l'étape 8 a changé le fichier sshd).
EOF
fi
