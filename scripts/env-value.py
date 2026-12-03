#!/usr/bin/env python3
"""Read operator configuration literally; never source/evaluate a dotenv file.

For public routing/backup configuration and numeric service owners only. Shell environment wins,
then the last COMPOSE_ENV_FILES entry; default file is .env. Interpolation is
deliberately unsupported; callers must validate their own value constraints.
"""
import os
import re
import sys
from pathlib import Path


def read_value(root, key, environ):
    if not re.fullmatch(r'[A-Z][A-Z0-9_]*', key):
        raise ValueError('invalid configuration key')
    if key in environ:
        return environ[key]
    result = ''
    explicit = environ.get('COMPOSE_ENV_FILES', '')
    for name in explicit.split(',') if explicit else ['.env']:
        path = Path(name.strip())
        if not path.is_absolute():
            path = root/path
        if not path.exists() and not explicit:
            continue
        for line in path.read_text().splitlines():
            line = line.strip()
            if line.startswith('export '):
                line = line[7:].lstrip()
            if '=' not in line or line.startswith('#'):
                continue
            candidate, value = line.split('=', 1)
            if candidate.strip() != key:
                continue
            value = value.strip()
            quoted = re.fullmatch(r'''(["'])(.*?)\1(?:\s+\#.*)?''', value)
            result = quoted[2] if quoted else re.split(r'\s+#', value, maxsplit=1)[0].rstrip()
    return result


if __name__ == '__main__':
    print(read_value(Path(os.environ.get('RPG_PLATFORM_ROOT') or Path(__file__).resolve().parents[1]), sys.argv[1], os.environ))
