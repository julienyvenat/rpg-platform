#!/usr/bin/env bash
# Génère une CA locale jetable et un certificat wildcard pour *.${PLATFORM_DOMAIN} dans .local/tls (hors git, 700).
# Usage : scripts/local-tls.sh <domaine>      ex. scripts/local-tls.sh jdr.test
# Test local uniquement : la CA n'est montée que dans les conteneurs de la pile locale.
set -euo pipefail
domain="${1:?usage: local-tls.sh <domaine>}"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
dir="$root/.local/tls"
[ -f "$dir/ca.pem" ] && [ -f "$dir/server.pem" ] && grep -q . "$dir/domain" 2>/dev/null && [ "$(cat "$dir/domain")" = "$domain" ] && { echo "TLS local déjà présent pour $domain"; exit 0; }
umask 077
mkdir -p "$dir"
chmod 700 "$dir"
openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=rpgplat local test CA" \
  -keyout "$dir/ca.key" -out "$dir/ca.pem" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=*.$domain" -keyout "$dir/server.key" -out "$dir/server.csr" 2>/dev/null
printf 'subjectAltName=DNS:*.%s,DNS:%s\nextendedKeyUsage=serverAuth\n' "$domain" "$domain" > "$dir/ext.cnf"
openssl x509 -req -in "$dir/server.csr" -CA "$dir/ca.pem" -CAkey "$dir/ca.key" -CAcreateserial \
  -days 30 -extfile "$dir/ext.cnf" -out "$dir/server.pem" 2>/dev/null
# Lisible par Traefik (root dans son conteneur) et les services (CA publique) : certificat et CA en 644, clés en 600.
chmod 644 "$dir/ca.pem" "$dir/server.pem"
chmod 600 "$dir/ca.key" "$dir/server.key"
printf '%s' "$domain" > "$dir/domain"
rm -f "$dir/server.csr" "$dir/ext.cnf" "$dir/ca.srl"
echo "TLS local généré pour *.$domain (valide 30 jours) : $dir"
