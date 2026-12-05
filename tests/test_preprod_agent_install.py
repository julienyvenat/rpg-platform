"""Installation des accès des agents (CDC Agents de déploiement, lot 1) : script lancé par Julien en root. Il n'est pas
exécuté ici (root, sshd) ; ces tests gardent ses invariants de sécurité alignés sur docs/deploiement/agents/acces.md."""
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / 'deploy/preprod/agent/install.sh'
TEXT = SCRIPT.read_text()


def test_the_script_parses():
    subprocess.run(['bash', '-n', str(SCRIPT)], check=True)


def test_keys_are_forced_to_the_restricted_command_without_terminal_or_tunnel():
    assert 'restrict,command="sudo -n %s %s"' in TEXT
    assert 'for role in preprod recette' in TEXT
    assert 'chown root:root "$HOME_DIR"' in TEXT and 'chown root:root "$HOME_DIR/.ssh/authorized_keys.new"' in TEXT


def test_one_sudo_rule_for_the_two_roles_only():
    rule = re.search(r'\$USER_NAME ALL=\(root\) NOPASSWD: (.*)', TEXT).group(1)
    assert rule == '$BIN preprod, $BIN recette'
    assert 'env_keep += "SSH_ORIGINAL_COMMAND SSH_CLIENT"' in TEXT
    assert 'visudo -cf' in TEXT


def test_account_has_no_password_and_no_docker_or_admin_group():
    assert 'usermod -s /bin/sh -p \'*\' "$USER_NAME"' in TEXT  # sans mot de passe, sans verrou (sshd refuserait les clés)
    assert 'passwd -l' not in TEXT
    groups = re.search(r'for g in ([a-z ]+); do', TEXT).group(1).split()
    assert {'docker', 'sudo', 'adm', 'administrators'} <= set(groups)


def test_only_a_reviewed_main_commit_is_installed_as_root():
    assert 'merge-base --is-ancestor "$SHA" origin/main' in TEXT
    assert 'chown -R root:root "$tmp"' in TEXT and 'chmod -R go-w "$tmp"' in TEXT


def test_sshd_change_never_locks_the_operator_out():
    assert 'sshd -t' in TEXT and 'sshd -T -C user="$OPERATOR"' in TEXT
    assert 'for u in "$OPERATOR" "$USER_NAME"' in TEXT
    assert 'systemctl reload' not in TEXT.split('cat <<EOF\n\nInstallation terminée')[0]  # Julien relance lui-même


def test_secrets_are_never_printed():
    assert 'read -r -s -p' in TEXT and 'unset token' in TEXT
    assert 'cat "$KEYS/$role"' not in TEXT  # seules les clés publiques (.pub) sont lues


def test_revocation_matches_the_documentation():
    acces = (ROOT / 'docs/deploiement/agents/acces.md').read_text()
    assert 'sudo bash deploy/preprod/agent/install.sh --revoquer' in acces
    assert 'usermod -L' in TEXT and 'rm -f "$SUDOERS" "$HOME_DIR/.ssh/authorized_keys"' in TEXT


def test_compose_is_rendered_by_an_account_that_cannot_read_production_secrets():
    assert 'RENDER_USER=%s' in TEXT and '--production' in TEXT
    assert 'chgrp "$USER_NAME" "$f"; chmod 640 "$f"' in TEXT
    assert 'peut lire $f' in TEXT and 'peut lister $d' in TEXT


def test_allowusers_is_never_introduced_where_there_was_none():
    head, tail = TEXT.split('cat > "$SSHD_DROPIN"', 1)
    assert 'before="$(sshd -T' in head and "sshd n'a aucune liste AllowUsers" in head


def test_a_traefik_network_of_its_own_is_required():
    assert 'PROXY_NETWORK=proxy-rpg-preprod' in TEXT
    assert 'proxy-rpg est le réseau de la production' in TEXT
    assert 'traefik|rpgplat-preprod-*) ;;' in TEXT  # aucun conteneur de la production sur ce réseau
    assert "'TRAEFIK_NETWORK': sys.argv[3], 'HUB_TRUSTED_PROXIES': sys.argv[4]" in TEXT


def test_reinstall_keeps_the_public_keys_once_the_private_ones_are_shredded():
    assert '[ -f "$KEYS/$role.pub" ] || {' in TEXT
    assert '[ -f "$KEYS/$role" ] || ssh-keygen' not in TEXT


def test_provider_master_key_folders_are_copied_out_of_the_preprod():
    """Clé maître des fournisseurs d'IA (lot 6) : montée depuis binds, jamais depuis $PREPROD (liste d'autorisations)."""
    assert 'for svc in hub media gm-agents' in TEXT and '$PREPROD/.local/provider-key/$svc' in TEXT
    for key, sub in (('HUB_PROVIDER_KEY_DIRECTORY', 'hub'), ('MEDIA_PROVIDER_KEY_DIRECTORY', 'media'),
                     ('GM_AGENTS_PROVIDER_KEY_DIRECTORY', 'gm-agents')):
        assert f"'{key}': f'{{binds}}/provider-key/{sub}'" in TEXT


def test_postgres_init_is_refreshed_in_place_for_a_running_postgres(tmp_path):
    """Un Postgres démarré garde le montage du dossier d'origine : le dossier doit survivre à la réinstallation (YVE-279)."""
    block = TEXT.split('# début postgres-init\n', 1)[1].split('# fin postgres-init', 1)[0]
    block = block.replace('-o root -g root ', '').replace('chown -R root:root "$BINDS/postgres-init.new"; ', '')
    lib, binds = tmp_path / 'lib', tmp_path / 'binds'
    (lib / 'deploy/postgres/init').mkdir(parents=True)
    (lib / 'deploy/postgres/init/10-roles.sh').write_text('nouveau\n')
    (binds / 'postgres-init').mkdir(parents=True)
    (binds / 'postgres-init/10-roles.sh').write_text('ancien\n')
    (binds / 'postgres-init/retire.sh').write_text('x\n')
    before = (binds / 'postgres-init').stat().st_ino
    script = 'set -euo pipefail\ndie() { echo "erreur : $*" >&2; exit 1; }\n' + block
    subprocess.run(['bash', '-c', script], check=True, env={'LIB': str(lib), 'BINDS': str(binds), 'PATH': '/usr/bin:/bin'})
    assert (binds / 'postgres-init').stat().st_ino == before
    assert sorted(p.name for p in (binds / 'postgres-init').iterdir()) == ['10-roles.sh']
    assert (binds / 'postgres-init/10-roles.sh').read_text() == 'nouveau\n'
    assert not (binds / 'postgres-init.new').exists()
