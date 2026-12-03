#!/usr/bin/env python3
"""Vérifie que docs/deploiement/ suit le code (CDC Documentation de déploiement, DOC-24 et DOC-25).

  python3 scripts/check-deploiement-doc.py [racine]

1. Chaque service de compose.yaml figure dans docs/deploiement/01-architecture.md (nom entre accents graves).
2. Chaque secret utilisé par le code (compose.yaml, .env.example, scripts/*.sh) figure dans docs/deploiement/04-secrets.md.
   Un secret est une variable dont le nom contient PASSWORD, PASSWD, PASS, SECRET, TOKEN (pas TOKENS), KEY (mot entier :
   API_KEY, SIGNING_KEY, KEY_FILE…), CREDENTIAL, AGE_IDENTITY ou AGE_RECIPIENT.
3. Aucune valeur de secret dans docs/ (motifs de clés connus et affectations littérales de variables secrètes).

Code de sortie 0 si tout est à jour, 1 sinon. Les valeurs trouvées ne sont jamais affichées, seulement fichier et ligne.
Lancé par `scripts/platform.sh up|run` (production) : un échec refuse la mise en production.
"""
from pathlib import Path
import re
import sys

SECRET_NAME = re.compile(r'PASSWORD|PASSWD|_PASS(?:_|$)|SECRET|TOKEN(?!S)|(?:^|_)KEY(?:_|$)|CREDENTIAL|AGE_IDENTITY|AGE_RECIPIENT')
VARIABLE = re.compile(r'\$\{?([A-Z][A-Z0-9_]*)')
COMPOSE_KEY = re.compile(r'^\s+([A-Z][A-Z0-9_]*):', re.M)
ENV_LINE = re.compile(r'^([A-Z][A-Z0-9_]*)=', re.M)

KEY_PATTERNS = {
    'clé OpenRouter': r'sk-or-v1-[0-9a-f]{20,}',
    'clé Anthropic': r'sk-ant-[A-Za-z0-9_-]{20,}',
    'clé OpenAI': r'\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}',
    'clé Google': r'AIza[0-9A-Za-z_-]{35}',
    'identité age': r'AGE-SECRET-KEY-1[0-9A-Z]{20,}',
    'clé privée PEM': r'-----BEGIN [A-Z ]*PRIVATE KEY-----',
    'jeton GitHub': r'\b(?:ghp|gho|ghs|ghu)_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}',
    'clé AWS': r'\bAKIA[0-9A-Z]{16}\b',
    'jeton Slack': r'\bxox[abprs]-[A-Za-z0-9-]{10,}',
    'URL avec mot de passe': r'://[^/\s:@]+:[^@\s<>$/]{6,}@',
    'JWT': r'\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}',
    # Clé maître des fournisseurs d'IA (Fernet : 32 octets en base64 URL, 44 caractères finissant par =).
    'clé Fernet': r'(?<![A-Za-z0-9_=-])[A-Za-z0-9_-]{43}=(?![A-Za-z0-9_=-])',
}
KEY_RE = [(label, re.compile(pattern)) for label, pattern in KEY_PATTERNS.items()]
# NOM_SECRET=valeur, NOM_SECRET: "valeur" ou "NOM_SECRET": "valeur" (env, YAML, JSON, shell). Valeur de 8 caractères au
# moins : la prose (« SECRET: voir … ») ne bloque pas.
ASSIGNMENT = re.compile(r'\b([A-Z][A-Z0-9_]*)["\']?\s*(?:=|:\s)\s*["\']?([^\s"\'`]{8,})')
# Valeurs admises : vides, emplacements (chemins), références de variables, gabarits et marqueurs de test.
NOT_A_VALUE = re.compile(r'^(?:<.*|\$.*|.*\.\.\.|\.{0,2}/.*|~/.*|age1[0-9a-z.]*|local-test-not-a-key|unused-.*|xxx+|\*+|changeme)$')


def services(root):
    """Services de compose.yaml (clés de premier niveau du bloc `services:`)."""
    found, inside = set(), False
    for line in (root / 'compose.yaml').read_text().splitlines():
        if re.match(r'^\s*(?:#|$)', line):
            continue
        if re.match(r'^\S', line):
            inside = line.startswith('services:')
        elif inside and (match := re.match(r'^  ([a-z0-9][a-z0-9_-]*):\s*(?:#.*)?$', line)):
            found.add(match.group(1))
    return found


def secrets(root):
    """Noms de secrets utilisés par le code de déploiement."""
    names = set()
    compose = (root / 'compose.yaml').read_text()
    names |= set(VARIABLE.findall(compose)) | set(COMPOSE_KEY.findall(compose))
    names |= set(ENV_LINE.findall((root / '.env.example').read_text()))
    for script in sorted((root / 'scripts').glob('*.sh')):
        names |= set(VARIABLE.findall(script.read_text()))
    return {name for name in names if SECRET_NAME.search(name)}


def inventory(root):
    return services(root), secrets(root)


def documented(path):
    return set(re.findall(r'`([A-Za-z0-9_-]+)`', path.read_text())) if path.exists() else set()


def secret_leaks(docs):
    """`fichier:ligne: type` pour chaque valeur de secret trouvée sous `docs` (jamais la valeur)."""
    leaks = []
    for path in sorted(p for p in docs.rglob('*') if p.is_file()):
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        relative = path.relative_to(docs).as_posix()
        for number, line in enumerate(text.splitlines(), 1):
            labels = [label for label, pattern in KEY_RE if pattern.search(line)]
            for name, value in ASSIGNMENT.findall(line):
                if SECRET_NAME.search(name) and not NOT_A_VALUE.match(value):
                    labels.append(f'valeur de {name}')
            leaks += [f'{relative}:{number}: {label}' for label in dict.fromkeys(labels)]
    return leaks


def problems(root):
    root = Path(root)
    folder = root / 'docs/deploiement'
    found = []
    architecture = documented(folder / '01-architecture.md')
    found += [f'service absent de docs/deploiement/01-architecture.md : {name}'
              for name in sorted(services(root) - architecture)]
    listed = documented(folder / '04-secrets.md')
    found += [f'secret absent de docs/deploiement/04-secrets.md : {name}' for name in sorted(secrets(root) - listed)]
    found += [f'valeur de secret dans docs/{leak}' for leak in secret_leaks(root / 'docs')]
    return found


def main(argv):
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[1]
    found = problems(root)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        print(f'{len(found)} écart(s) : mettre docs/deploiement/ à jour dans la même tâche (DOC-23).', file=sys.stderr)
        return 1
    print('documentation de déploiement à jour')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
