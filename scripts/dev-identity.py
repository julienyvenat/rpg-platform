#!/usr/bin/env python3
"""Local development issuer: exclusive private files, no production tokens.

Requires rpg-kit (verification shared library): run it with a Python where rpg-kit is installed,
e.g. rpg-kit/.venv/bin/python scripts/dev-identity.py ...
"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import stat
import time
import uuid

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from rpg_kit.identity import InvalidIdentity, validate_claims, verify_token

ISSUER = "urn:rpg:dev:local"


def write_private(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(data)


def b64int(value: int) -> str:
    return base64.urlsafe_b64encode(value.to_bytes((value.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path(".local/identity"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init")
    issue = sub.add_parser("issue")
    issue.add_argument("--subject", required=True)
    issue.add_argument("--audience", required=True)
    issue.add_argument("--use", choices=("user", "service"), default="user")
    issue.add_argument("--campaign", action="append", default=[], help="campaign/slug=gm|player")
    issue.add_argument("--scope", action="append", default=[])
    issue.add_argument("--ttl", type=int)
    issue.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "init":
            args.directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        if args.directory.is_symlink() or stat.S_IMODE(args.directory.stat().st_mode) & 0o077:
            parser.error("Identity directory must be private (mode 700)")
        key_path = args.directory / "private.pem"
        jwks_path = args.directory / "jwks.json"
        if args.command == "init":
            if key_path.exists() or jwks_path.exists():
                parser.error("Identity files already exist; use a new directory")
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            numbers = key.public_key().public_numbers()
            jwks = {"keys": [{"kty": "RSA", "alg": "RS256", "use": "sig", "kid": str(uuid.uuid4()),
                              "n": b64int(numbers.n), "e": b64int(numbers.e)}]}
            write_private(key_path, key.private_bytes(serialization.Encoding.PEM,
                          serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
            write_private(jwks_path, json.dumps(jwks, indent=2).encode() + b"\n")
            print("Development key and public JWKS created")
        else:
            if key_path.is_symlink() or stat.S_IMODE(key_path.stat().st_mode) & 0o077:
                parser.error("Private key must be a private regular file")
            key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
            jwks = json.loads(jwks_path.read_text())
            now = int(time.time())
            ttl = args.ttl if args.ttl is not None else (900 if args.use == "user" else 300)
            campaigns = {}
            for pair in args.campaign:
                cid, role = pair.split("=", 1)
                if cid in campaigns:
                    parser.error("Duplicate campaign")
                campaigns[cid] = role
            claims = {"iss": ISSUER, "aud": args.audience, "sub": args.subject,
                      "iat": now, "nbf": now, "exp": now + ttl, "jti": str(uuid.uuid4()),
                      "roles": ["service"] if args.use == "service" else ["user"],
                      "campaigns": campaigns, "scope": args.scope, "token_use": args.use}
            validate_claims(claims)
            token = jwt.encode(claims, key, algorithm="RS256",
                               headers={"kid": jwks["keys"][0]["kid"], "typ": "at+jwt"})
            verify_token(token, jwks, issuer=ISSUER, audience=args.audience, development=True)
            write_private(args.output, token.encode() + b"\n")
            print("Development token written to private output file")
    except (OSError, ValueError, KeyError, jwt.PyJWTError, InvalidIdentity):
        parser.error("Unable to create development identity; verify inputs and file permissions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
