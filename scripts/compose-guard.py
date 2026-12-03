#!/usr/bin/env python3
"""Liste d'autorisations appliquée à `docker compose config` avant tout démarrage de la préprod par un agent.

    docker compose -p rpgplat-preprod … config --format json \
      | python3 compose-guard.py --root <$PREPROD> --project rpgplat-preprod --domain preprod.jdr.yvenat.eu

Code 0 et rien sur la sortie si la configuration est permise ; sinon code 1 et une ligne `refus : …` par écart.
Utilisé par la commande restreinte des agents de déploiement (docs/deploiement/agents/acces.md), qui lance compose en
root avec le code de `main` : sans ce contrôle, un compose de `main` pourrait monter le dossier de production, le socket
Docker, rejoindre le réseau de la base de production, réutiliser un volume `rpgplat_*`, remplacer une image de la
production ou capter son trafic par une règle Traefik. Principe : tout ce qui n'est pas explicitement permis est refusé.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

PROXY_NETWORK = 'proxy-rpg'

SERVICE_KEYS = {
    'build', 'cap_drop', 'command', 'depends_on', 'entrypoint', 'environment', 'healthcheck', 'image', 'labels',
    'networks', 'read_only', 'restart', 'security_opt', 'tmpfs', 'user', 'volumes', 'env_file', 'working_dir',
    'stop_grace_period', 'stop_signal', 'init', 'expose', 'hostname', 'extra_hosts', 'mem_limit', 'mem_reservation',
    'cpus', 'pids_limit', 'shm_size', 'ulimits', 'pull_policy', 'platform', 'profiles', 'stdin_open', 'tty', 'secrets',
    'configs', 'logging', 'deploy', 'scale',
}
BUILD_KEYS = {'context', 'dockerfile', 'dockerfile_inline', 'target', 'args', 'labels', 'pull', 'no_cache', 'shm_size',
              'tags'}
VOLUME_KEYS = {'name', 'labels', 'driver'}
NETWORK_KEYS = {'name', 'ipam', 'internal', 'external', 'labels', 'driver', 'attachable', 'enable_ipv6'}
FILE_KEYS = {'name', 'file', 'environment', 'content'}
SECURITY_OPTS = {'no-new-privileges:true', 'no-new-privileges=true', 'no-new-privileges'}
LOGGING_DRIVERS = {None, 'json-file', 'local'}
DEPLOY_KEYS = {'resources', 'restart_policy', 'replicas'}
MOUNT_TYPES = {'bind', 'volume', 'tmpfs'}
BUILT_IMAGE = re.compile(r'^rpgplat-[a-z0-9-]+:preprod$')


def _inside(path, root):
    """Chemin de l'hôte résolu (liens suivis, introuvable refusé) strictement sous root, hors de tout dépôt Git."""
    try:
        real = Path(os.path.realpath(path, strict=True))
    except (OSError, ValueError):
        return f'{path} introuvable'
    if real == root or root not in real.parents:
        return f'{path} → {real} hors de {root}'
    if '.git' in real.relative_to(root).parts:
        return f'{path} → {real} dans un dossier .git'
    if real.name == '.env':
        return f'{path} → {real} : le .env de la préprod'
    if real.is_dir():
        for current, dirs, _files in os.walk(real):
            if '.git' in dirs:
                return f'{path} → {real} contient un dossier .git ({Path(current, ".git")})'
    return None


def _rule_ok(rule, domain):
    """Règle Traefik de la forme Host(`x.<domaine>`…) [&& <un seul groupe>] : jamais plus large que la préprod."""
    m = re.match(r'^Host\(([^()]*)\)(.*)$', rule.strip(), re.S)
    if not m:
        return False
    hosts = re.findall(r'`([^`]*)`', m.group(1))
    if not hosts or re.sub(r'`[^`]*`|[\s,]', '', m.group(1)):
        return False
    if not all(h == domain or h.endswith('.' + domain) for h in hosts):
        return False
    rest = m.group(2).strip()
    if not rest:
        return True
    if not rest.startswith('&&'):
        return False
    rest = rest[2:].strip()
    if 'Host' in rest:
        return False
    if not re.match(r'^[A-Za-z]*\(', rest):
        return False
    depth = 0
    for i, ch in enumerate(rest):
        depth += ch == '('
        depth -= ch == ')'
        if depth == 0 and ch == ')':
            return i == len(rest) - 1
    return False


def _labels(service_name, labels, project, domain, refuse):
    if isinstance(labels, list):
        labels = dict(item.split('=', 1) if '=' in item else (item, '') for item in labels)
    for key, value in (labels or {}).items():
        if key.startswith('com.docker.compose.'):
            refuse(f'{service_name} : étiquette réservée à compose {key}')
        if not key.startswith('traefik.'):
            continue
        parts = key.split('.')
        if parts[1] in ('tcp', 'udp'):
            refuse(f'{service_name} : routage Traefik {parts[1]} interdit ({key})')
        elif parts[1] == 'http' and len(parts) > 3:
            if not parts[3].startswith(project + '-'):
                refuse(f'{service_name} : nom Traefik {parts[3]} hors du projet {project}')
            if parts[2] == 'routers' and parts[-1] == 'rule' and not _rule_ok(str(value), domain):
                refuse(f'{service_name} : règle Traefik {value!r} plus large que {domain}')
        elif key == 'traefik.docker.network' and value != PROXY_NETWORK:
            refuse(f'{service_name} : traefik.docker.network={value} (seul {PROXY_NETWORK} est permis)')
        elif parts[1] not in ('http', 'enable', 'docker'):
            refuse(f'{service_name} : étiquette Traefik {key} non permise')


def check(config, root, project, domain):
    """Écarts de `config` (sortie JSON de docker compose config) à la liste d'autorisations ; [] si tout est permis."""
    errors = []
    refuse = errors.append
    root = Path(os.path.realpath(root, strict=True))
    if not domain.startswith('preprod.'):
        refuse(f'domaine {domain!r} : celui de la préprod commence par preprod.')
    if config.get('name') != project:
        refuse(f'projet {config.get("name")!r} au lieu de {project!r}')

    volumes = config.get('volumes') or {}
    for key, vol in volumes.items():
        vol = vol or {}
        for bad in sorted(set(vol) - VOLUME_KEYS):
            refuse(f'volume {key} : clé {bad} non permise')
        if vol.get('external'):
            refuse(f'volume {key} : externe')
        if vol.get('driver') not in (None, 'local'):
            refuse(f'volume {key} : pilote {vol.get("driver")}')
        if not str(vol.get('name', f'{project}_{key}')).startswith(project + '_'):
            refuse(f'volume {key} : nom {vol.get("name")} hors du projet')

    networks = config.get('networks') or {}
    for key, net in networks.items():
        net = net or {}
        for bad in sorted(set(net) - NETWORK_KEYS):
            refuse(f'réseau {key} : clé {bad} non permise')
        name = net.get('name', f'{project}_{key}')
        if net.get('external'):
            if name != PROXY_NETWORK:
                refuse(f'réseau {key} : externe {name} (seul {PROXY_NETWORK} est permis)')
        elif not str(name).startswith(project + '_'):
            refuse(f'réseau {key} : nom {name} hors du projet')
        if net.get('driver') not in (None, 'bridge'):
            refuse(f'réseau {key} : pilote {net.get("driver")}')

    for kind in ('secrets', 'configs'):
        for key, item in (config.get(kind) or {}).items():
            item = item or {}
            for bad in sorted(set(item) - FILE_KEYS):
                refuse(f'{kind} {key} : clé {bad} non permise')
            if 'file' in item:
                why = _inside(item['file'], root)
                if why:
                    refuse(f'{kind} {key} : fichier {why}')

    for name, svc in (config.get('services') or {}).items():
        for bad in sorted(set(svc) - SERVICE_KEYS):
            refuse(f'{name} : clé {bad} non permise')
        for opt in svc.get('security_opt') or []:
            if opt not in SECURITY_OPTS:
                refuse(f'{name} : security_opt {opt}')
        logging = svc.get('logging') or {}
        if logging.get('driver') not in LOGGING_DRIVERS:
            refuse(f'{name} : pilote de journal {logging.get("driver")}')
        deploy = svc.get('deploy') or {}
        for bad in sorted(set(deploy) - DEPLOY_KEYS):
            refuse(f'{name} : deploy.{bad} non permis')
        if ((deploy.get('resources') or {}).get('reservations') or {}).get('devices'):
            refuse(f'{name} : périphériques réservés')

        for mount in svc.get('volumes') or []:
            kind = mount.get('type')
            if kind not in MOUNT_TYPES:
                refuse(f'{name} : montage {kind} non permis')
            elif kind == 'bind':
                why = _inside(mount.get('source', ''), root)
                if why:
                    refuse(f'{name} : montage {why}')
            elif kind == 'volume':
                if mount.get('source') not in volumes:
                    refuse(f'{name} : volume {mount.get("source")!r} non déclaré dans le projet')
                if (mount.get('volume') or {}).get('subpath'):
                    refuse(f'{name} : sous-chemin de volume')

        env_files = svc.get('env_file') or []
        for item in [env_files] if isinstance(env_files, (str, dict)) else env_files:
            path = item.get('path') if isinstance(item, dict) else item
            why = _inside(path, root)
            if why:
                refuse(f'{name} : env_file {why}')

        for net in svc.get('networks') or {}:
            if net not in networks:
                refuse(f'{name} : réseau {net} non déclaré')
        for kind in ('secrets', 'configs'):
            for ref in svc.get(kind) or []:
                source = ref.get('source') if isinstance(ref, dict) else ref
                if source not in (config.get(kind) or {}):
                    refuse(f'{name} : {kind} {source} non déclaré')

        image = svc.get('image', '')
        build = svc.get('build')
        if build is not None:
            build = {'context': build} if isinstance(build, str) else build
            for bad in sorted(set(build) - BUILD_KEYS):
                refuse(f'{name} : build.{bad} non permis')
            context = str(build.get('context', ''))
            if re.match(r'^[a-z][a-z0-9+.-]*://|^git@', context):
                refuse(f'{name} : contexte distant {context}')
            else:
                why = _inside(context, root)
                if why:
                    refuse(f'{name} : contexte de construction {why}')
                elif build.get('dockerfile') and not build.get('dockerfile_inline'):
                    dockerfile = Path(context, build['dockerfile'])
                    why = _inside(dockerfile, root)
                    if why:
                        refuse(f'{name} : Dockerfile {why}')
            for tag in [image] + list(build.get('tags') or []):
                if not BUILT_IMAGE.match(str(tag)):
                    refuse(f'{name} : image construite {tag!r} (attendu rpgplat-<service>:preprod)')
        elif str(image).startswith('rpgplat-') and not BUILT_IMAGE.match(str(image)):
            refuse(f'{name} : image {image!r} de la production')

        _labels(name, svc.get('labels'), project, domain, refuse)
    return errors


def main(argv=None, stdin=sys.stdin):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--domain', required=True)
    args = parser.parse_args(argv)
    try:
        config = json.load(stdin)
    except ValueError as exc:
        print(f'refus : configuration compose illisible ({exc})')
        return 1
    errors = check(config, args.root, args.project, args.domain)
    for error in errors:
        print(f'refus : {error}')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
