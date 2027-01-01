#!/usr/bin/env python3
"""Liste d'autorisations appliquée à `docker compose config` avant tout démarrage de la préprod par un agent.

    docker compose -p rpgplat-preprod … config --format json \
      | python3 compose-guard.py --root <$PREPROD> --project rpgplat-preprod --domain preprod.jdr.yvenat.eu

Code 0 et rien sur la sortie si la configuration est permise ; sinon code 1 et une ligne `refus : …` par écart.
Utilisé par la commande restreinte des agents de déploiement (docs/deploiement/agents/acces.md), qui lance compose en
root avec le code de `main` : sans ce contrôle, un compose de `main` pourrait monter le dossier de production, le socket
Docker, rejoindre le réseau de la base de production, réutiliser un volume `rpgplat_*`, remplacer une image de la
production ou capter son trafic par une règle Traefik. Principe : tout ce qui n'est pas explicitement permis est refusé.
La configuration contrôlée est celle que compose lance ensuite (fichier rendu, voir platform.sh) : aucun fichier ne peut
changer entre les deux. Les montages de l'hôte sont en lecture seule et pris dans une liste fixe (BINDS) sous un dossier de
root hors de la préprod (--binds-root) : ni un conteneur ni un commit de main ne peut y poser un lien symbolique que Docker
suivrait au prochain démarrage du conteneur.

    python3 compose-guard.py --sources compose.yaml [compose.override.yaml]
refuse, avant le rendu, les fichiers source qui feraient lire un autre fichier (include, extends, env_file, label_file).
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys

PROXY_NETWORK = 'proxy-rpg'
BINDS_ROOT = '/var/lib/rpg-preprod/binds'
# Seules sources de montage de l'hôte permises, relatives à BINDS_ROOT (root, hors de $PREPROD), en lecture seule.
BINDS = {'postgres-init', 'hub-identity/media', 'hub-identity/table', 'hub-identity/codex', 'hub-identity/characters',
         'provider-key/hub', 'provider-key/media', 'provider-key/gm-agents'}
# Services dont le relais interne porte le nom public sur le réseau Traefik (compose.yaml, rpg-relais).
RELAIS_SERVICES = ('rules', 'media', 'characters', 'codex', 'gm-agents', 'hub', 'table')
SOURCE_KEYS = re.compile(r"""(?:^|[\s{,"'])(include|extends|env_file|label_file)["']?\s*:""", re.M)
UNESCAPED = re.compile(r'\$')

SERVICE_KEYS = {
    'build', 'cap_drop', 'command', 'depends_on', 'entrypoint', 'environment', 'healthcheck', 'image', 'labels',
    'networks', 'read_only', 'restart', 'security_opt', 'tmpfs', 'user', 'volumes', 'working_dir',
    'stop_grace_period', 'stop_signal', 'init', 'expose', 'hostname', 'extra_hosts', 'mem_limit', 'mem_reservation',
    'cpus', 'pids_limit', 'shm_size', 'ulimits', 'pull_policy', 'platform', 'profiles', 'stdin_open', 'tty', 'logging',
    'deploy', 'scale',
}
BUILD_KEYS = {'context', 'dockerfile', 'dockerfile_inline', 'target', 'args', 'labels', 'pull', 'no_cache', 'shm_size',
              'tags'}
VOLUME_KEYS = {'name', 'labels', 'driver'}
NETWORK_KEYS = {'name', 'ipam', 'internal', 'external', 'labels', 'driver', 'attachable', 'enable_ipv6'}
SECURITY_OPTS = {'no-new-privileges:true', 'no-new-privileges=true', 'no-new-privileges'}
LOGGING_DRIVERS = {None, 'json-file', 'local'}
DEPLOY_KEYS = {'resources', 'restart_policy', 'replicas'}
MOUNT_TYPES = {'bind', 'volume', 'tmpfs'}
BUILT_IMAGE = re.compile(r'^rpgplat-[a-z0-9-]+:preprod$')
IMAGE_MENTION = re.compile(r'rpgplat-[a-z0-9-]+(?::([\w.-]+))?|sha256:[0-9a-f]+', re.I)


def _image(ref):
    """Référence d'image sans registre par défaut (docker.io/library/x = x)."""
    ref = str(ref or '')
    for prefix in ('docker.io/library/', 'index.docker.io/library/', 'docker.io/', 'library/'):
        if ref.lower().startswith(prefix):
            return ref[len(prefix):]
    return ref


def _dockerfile_mentions(text):
    """Images de la production (rpgplat-* hors :preprod) ou désignées par empreinte, citées par un Dockerfile."""
    bad = []
    for m in IMAGE_MENTION.finditer(text):
        if m.group(0).lower().startswith('sha256:') or (m.group(1) or '') != 'preprod':
            bad.append(m.group(0))
    return bad


def _bind_source(path, binds_root):
    """Source de montage permise : exactement un chemin de BINDS sous binds_root, sans aucun lien symbolique."""
    try:
        real = Path(os.path.realpath(path, strict=True))
    except (OSError, ValueError):
        return f'{path} introuvable'
    if Path(path) != real or real not in {binds_root / rel for rel in BINDS}:
        return f'{path} → {real} : seuls {", ".join(sorted(BINDS))} de {binds_root} peuvent être montés'
    return None


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            yield str(key)
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def check_sources(paths):
    """Fichiers compose source : aucune clé qui ferait lire un autre fichier au rendu (contrôle textuel, prudent)."""
    errors = []
    for path in paths:
        for m in SOURCE_KEYS.finditer(Path(path).read_text(errors='replace')):
            errors.append(f'{path} : clé {m.group(1)} non permise')
    return errors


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


def _labels(service_name, labels, project, domain, proxy, refuse):
    if isinstance(labels, list):
        labels = dict(item.split('=', 1) if '=' in item else (item, '') for item in labels)
    for key, value in (labels or {}).items():
        key = key.lower()  # Traefik lit les étiquettes sans tenir compte de la casse
        if key.startswith('com.docker.compose.'):
            refuse(f'{service_name} : étiquette réservée à compose {key}')
        if not key.startswith('traefik.'):
            continue
        parts = key.split('.')
        if parts[1] in ('tcp', 'udp'):
            refuse(f'{service_name} : routage Traefik {parts[1]} interdit ({key})')
        elif parts[1] == 'http' and len(parts) > 3:
            if not parts[3].startswith(project.lower() + '-'):
                refuse(f'{service_name} : nom Traefik {parts[3]} hors du projet {project}')
            if parts[2] == 'routers' and parts[-1] == 'rule' and not _rule_ok(str(value), domain):
                refuse(f'{service_name} : règle Traefik {value!r} plus large que {domain}')
        elif key == 'traefik.docker.network' and value != proxy:
            refuse(f'{service_name} : traefik.docker.network={value} (seul {proxy} est permis)')
        elif parts[1] not in ('http', 'enable', 'docker'):
            refuse(f'{service_name} : étiquette Traefik {key} non permise')


def _alias_du_relais(service, net, settings, networks, proxy, domain):
    """Seule exception aux réglages de réseau : le relais interne (YVE-540) porte, sur le réseau Traefik, les noms des
    sept services de CE domaine (préprod), jamais un autre nom."""
    reseau = networks.get(net) or {}
    aliases = settings.get('aliases') if isinstance(settings, dict) else None
    return (service == 'rpg-relais' and set(settings) == {'aliases'} and reseau.get('external')
            and reseau.get('name') == proxy and isinstance(aliases, list) and aliases
            and set(aliases) <= {f'{s}.{domain}' for s in RELAIS_SERVICES})


def check(config, root, project, domain, proxy=PROXY_NETWORK, binds_root=BINDS_ROOT):
    """Écarts de `config` (sortie JSON de docker compose config) à la liste d'autorisations ; [] si tout est permis."""
    errors = []
    refuse = errors.append
    root = Path(os.path.realpath(root, strict=True))
    binds_root = Path(binds_root)
    if root == binds_root or root in binds_root.parents or binds_root in root.parents:
        refuse(f'{binds_root} et {root} doivent être séparés')
    # Le rendu est relu (et réinterpolé) au lancement : tout $ doit y être doublé, sinon il serait remplacé.
    for text in _strings(config):
        if UNESCAPED.search(text.replace('$$', '')):
            refuse(f'$ non échappé dans la configuration rendue : {text[:60]!r}')
            break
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
            if name != proxy:
                refuse(f'réseau {key} : externe {name} (seul {proxy} est permis)')
        elif not str(name).startswith(project + '_'):
            refuse(f'réseau {key} : nom {name} hors du projet')
        if net.get('driver') not in (None, 'bridge'):
            refuse(f'réseau {key} : pilote {net.get("driver")}')

    for kind in ('secrets', 'configs', 'include'):
        if config.get(kind):
            refuse(f'{kind} au niveau du projet non permis')
    for bad in sorted(set(config) - {'name', 'services', 'volumes', 'networks'}):
        if not bad.startswith('x-'):
            refuse(f'clé {bad} non permise au niveau du projet')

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
                why = _bind_source(mount.get('source', ''), binds_root)
                if why:
                    refuse(f'{name} : montage {why}')
                if not mount.get('read_only'):
                    refuse(f'{name} : montage {mount.get("source")} en écriture (lecture seule exigée)')
                if (mount.get('bind') or {}).get('create_host_path'):
                    refuse(f'{name} : montage {mount.get("source")} créé par Docker')
                for bad in sorted(set(mount.get('bind') or {}) - {'create_host_path', 'selinux'}):
                    refuse(f'{name} : option de montage {bad}')
            elif kind == 'volume':
                if mount.get('source') not in volumes:
                    refuse(f'{name} : volume {mount.get("source")!r} non déclaré dans le projet')
                if (mount.get('volume') or {}).get('subpath'):
                    refuse(f'{name} : sous-chemin de volume')

        for net, settings in (svc.get('networks') or {}).items():
            if net not in networks:
                refuse(f'{name} : réseau {net} non déclaré')
            if settings and not _alias_du_relais(name, net, settings, networks, proxy, domain):
                # alias, adresse fixe… : un alias sur le réseau Traefik détournerait un nom de la production
                refuse(f'{name} : réglages du réseau {net} non permis ({", ".join(sorted(settings))})')

        image = _image(svc.get('image', ''))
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
                else:
                    text = build.get('dockerfile_inline')
                    if text is None:
                        dockerfile = Path(context, build.get('dockerfile') or 'Dockerfile')
                        why = _inside(dockerfile, root)
                        text = '' if why else dockerfile.read_text(errors='replace')
                        if why:
                            refuse(f'{name} : Dockerfile {why}')
                    for bad in _dockerfile_mentions(text):
                        refuse(f'{name} : le Dockerfile cite l\'image {bad} (seules les images :preprod du projet)')
            for tag in [image] + [_image(t) for t in build.get('tags') or []]:
                if not BUILT_IMAGE.match(str(tag)):
                    refuse(f'{name} : image construite {tag!r} (attendu rpgplat-<service>:preprod)')
        elif _dockerfile_mentions(image) and not BUILT_IMAGE.match(image):
            refuse(f'{name} : image {image!r} de la production ou désignée par empreinte')

        _labels(name, svc.get('labels'), project, domain, proxy, refuse)
    return errors


def main(argv=None, stdin=sys.stdin):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--sources', nargs='+')
    parser.add_argument('--root')
    parser.add_argument('--project')
    parser.add_argument('--domain')
    parser.add_argument('--proxy-network', default=PROXY_NETWORK)
    parser.add_argument('--binds-root', default=BINDS_ROOT)
    args = parser.parse_args(argv)
    if args.sources:
        errors = check_sources(args.sources)
        for error in errors:
            print(f'refus : {error}')
        return 1 if errors else 0
    if not (args.root and args.project and args.domain):
        parser.error('--root, --project et --domain sont exigés')
    try:
        config = json.load(stdin)
    except ValueError as exc:
        print(f'refus : configuration compose illisible ({exc})')
        return 1
    errors = check(config, args.root, args.project, args.domain, args.proxy_network, args.binds_root)
    for error in errors:
        print(f'refus : {error}')
    return 1 if errors else 0


if __name__ == '__main__':
    sys.exit(main())
