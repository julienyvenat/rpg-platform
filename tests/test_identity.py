from __future__ import annotations

import base64
import importlib.util
import json
from pathlib import Path
import stat
import subprocess
import sys
import time

from cryptography.hazmat.primitives.asymmetric import rsa
import jwt
import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("identity_reference", ROOT / "scripts/identity_reference.py")
identity = importlib.util.module_from_spec(spec)
spec.loader.exec_module(identity)


def b64int(value):
    return base64.urlsafe_b64encode(value.to_bytes((value.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


@pytest.fixture(scope="module")
def keys():
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    numbers = private.public_key().public_numbers()
    jwks = {"keys": [{"kty": "RSA", "alg": "RS256", "use": "sig", "kid": "test-key",
                      "n": b64int(numbers.n), "e": b64int(numbers.e)}]}
    return private, jwks


@pytest.fixture
def claims():
    now = int(time.time())
    return {"iss": "https://hub.jdr.yvenat.eu", "aud": "rpg-characters", "sub": "user/alice",
            "iat": now, "nbf": now, "exp": now + 900, "jti": "dcbd80c6-d729-4eaa-91f3-af552c443c2a", "token_use": "user",
            "roles": ["user"], "campaigns": {"campaign/demo": "gm"},
            "scope": ["characters:read", "characters:state"]}


def encode(keys, claims, **headers):
    return jwt.encode(claims, keys[0], algorithm="RS256",
                      headers={"kid": "test-key", "typ": "at+jwt", **headers})


def verify(keys, token, **kwargs):
    return identity.verify_token(token, keys[1], issuer="https://hub.jdr.yvenat.eu",
                                 audience="rpg-characters", **kwargs)


def test_signed_token_and_narrow_rights(keys, claims):
    principal = verify(keys, encode(keys, claims))
    identity.require_scope(principal, "characters:read")
    with pytest.raises(PermissionError):
        identity.require_scope(principal, "characters:write")
    assert identity.permits(principal, action="state", campaign_id="campaign/demo")
    assert not identity.permits(principal, action="write", campaign_id="campaign/demo")
    assert not identity.permits(principal, action="read", campaign_id="campaign/other")
    assert identity.permits(principal, action="write", owner_sub="user/alice")


@pytest.mark.parametrize("field,value", [
    ("iss", "https://evil.example"), ("aud", "rpg-media"), ("aud", ["rpg-characters"]),
    ("sub", "alice"), ("sub", "service/gm-agents"), ("roles", ["service"]),
    ("roles", "admin"), ("roles", ["root"]), ("roles", [["admin"]]),
    ("campaigns", []), ("campaigns", {"demo": "gm"}),
    ("campaigns", {"campaign/demo": "admin"}), ("campaigns", {"campaign/demo": []}),
    ("scope", "characters:read"), ("scope", ["characters:*"]), ("scope", ["media:generate"]),
    ("exp", True), ("iat", "123"), ("jti", ""), ("jti", "not-a-uuid"), ("token_use", "refresh"),
])
def test_reject_invalid_signed_claims(keys, claims, field, value):
    claims[field] = value
    with pytest.raises(identity.InvalidIdentity, match="^Invalid identity$"):
        verify(keys, encode(keys, claims))


@pytest.mark.parametrize("field", identity.REQUIRED)
def test_missing_claims(keys, claims, field):
    del claims[field]
    with pytest.raises(identity.InvalidIdentity):
        verify(keys, encode(keys, claims))


@pytest.mark.parametrize("kind", ["expired", "future", "long", "nbf-after-exp"])
def test_token_time_boundaries(keys, claims, kind):
    now = int(time.time())
    if kind == "expired":
        claims.update(iat=now-100, nbf=now-100, exp=now-1)
    elif kind == "future":
        claims.update(iat=now+100, nbf=now+100, exp=now+200)
    elif kind == "long":
        claims["exp"] = now+901
    else:
        claims["nbf"] = claims["exp"]
    with pytest.raises(identity.InvalidIdentity):
        verify(keys, encode(keys, claims))


def test_forgery_and_algorithm_confusion(keys, claims):
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    forged = jwt.encode(claims, other, algorithm="RS256", headers={"kid":"test-key", "typ":"at+jwt"})
    for token in (forged, jwt.encode(claims, "s" * 32, algorithm="HS256"),
                  jwt.encode(claims, "", algorithm="none"), "garbage", "x"*16385):
        with pytest.raises(identity.InvalidIdentity):
            verify(keys, token)


@pytest.mark.parametrize("header", [{"kid": "unknown"}, {"typ":"JWT"},
    {"jku":"https://evil.example/jwks"}, {"x5u":"https://evil.example"}, {"crit":[]}])
def test_reject_untrusted_headers(keys, claims, header):
    with pytest.raises(identity.InvalidIdentity):
        verify(keys, encode(keys, claims, **header))


def test_duplicate_or_private_jwks(keys, claims):
    for changed in ({"keys": keys[1]["keys"]*2}, {"keys":[]},
                    {"keys":[{**keys[1]["keys"][0], "d":"secret"}]}):
        with pytest.raises(identity.InvalidIdentity):
            identity.verify_token(encode(keys, claims), changed,
                                  issuer=claims["iss"], audience=claims["aud"])


def test_machine_cannot_impersonate_owner(keys, claims):
    claims.update(sub="service/gm-agents", token_use="service", roles=["service"],
                  exp=claims["iat"]+300)
    principal = verify(keys, encode(keys, claims))
    assert identity.permits(principal, action="state", campaign_id="campaign/demo")
    assert not identity.permits(principal, action="write", owner_sub=principal["sub"], campaign_id="campaign/demo")
    assert not identity.permits(principal, action="state", campaign_id="campaign/other")
    claims["exp"] += 1
    with pytest.raises(identity.InvalidIdentity):
        verify(keys, encode(keys, claims))


def test_player_and_anonymous_views(claims):
    claims["campaigns"]["campaign/demo"] = "player"
    assert not identity.permits(claims, action="read", campaign_id="campaign/demo")
    assert identity.permits(claims, action="read", campaign_id="campaign/demo", public=True)
    assert not identity.permits(None, action="read", campaign_id="campaign/demo", public=True)
    assert not identity.permits(claims, action="read", campaign_id="campaign/other", public=True)
    assert identity.permits(None, action="read", public=True)
    assert not identity.permits(None, action="state", public=True)


def test_development_disabled_in_production(keys, claims):
    claims["iss"] = "urn:rpg:dev:local"
    token = encode(keys, claims)
    with pytest.raises(identity.InvalidIdentity):
        identity.verify_token(token, keys[1], issuer=claims["iss"], audience=claims["aud"])
    assert identity.verify_token(token, keys[1], issuer=claims["iss"], audience=claims["aud"], development=True)


def run_script(directory, *args):
    return subprocess.run([sys.executable, str(ROOT/"scripts/dev-identity.py"),
                           "--directory", str(directory), *args], text=True, capture_output=True)


def test_dev_issuer_round_trip_and_exclusive_files(tmp_path):
    directory = tmp_path / "identity"
    result = run_script(directory, "init")
    assert result.returncode == 0, result.stderr
    key = directory / "private.pem"
    before = key.read_bytes()
    assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    token_file = directory / "user.token"
    result = run_script(directory, "issue", "--subject", "user/alice", "--audience", "rpg-characters",
                        "--scope", "characters:read", "--campaign", "campaign/demo=player",
                        "--output", str(token_file))
    assert result.returncode == 0, result.stderr
    token = token_file.read_text().strip()
    assert token not in result.stdout + result.stderr
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    verified = identity.verify_token(token, json.loads((directory/"jwks.json").read_text()),
                                    issuer="urn:rpg:dev:local", audience="rpg-characters", development=True)
    assert verified["campaigns"] == {"campaign/demo":"player"}
    assert run_script(directory, "init").returncode != 0
    assert key.read_bytes() == before
    assert run_script(directory, "issue", "--subject", "user/alice", "--audience", "rpg-characters",
                      "--output", str(token_file)).returncode != 0
    assert token_file.read_text().strip() == token


def test_dev_issuer_rejects_shared_directory_and_invalid_grant(tmp_path):
    directory = tmp_path / "identity"
    directory.mkdir(mode=0o755)
    assert run_script(directory, "init").returncode != 0
    directory.chmod(0o700)
    assert run_script(directory, "init").returncode == 0
    for extra in (("--ttl", "901"), ("--scope", "media:generate"),
                  ("--campaign", "campaign/demo=admin")):
        output = directory / "bad.token"
        assert run_script(directory, "issue", "--subject", "user/alice", "--audience", "rpg-characters",
                          "--output", str(output), *extra).returncode != 0
        assert not output.exists()
