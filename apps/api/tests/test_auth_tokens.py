"""Sign-in token checks, with real signatures: Clerk's RS256 tokens (verified against a key set)
and our own HS256 session tokens. Until now the Clerk path had no test at all. These also pin the
standard attacks: an unsigned token, a token signed with the wrong algorithm (public key used as an
HMAC secret), the wrong issuer, expiry, missing claims and a tampered signature."""

import base64
import hashlib
import hmac
import json
import time
import uuid
from types import SimpleNamespace

import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import HTTPException

from app.auth import identity
from app.auth import session as app_session
from app.config import settings

ISSUER = "https://clerk.example.com"


def _key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


CLERK_KEY, OTHER_KEY = _key(), _key()


@pytest.fixture(autouse=True)
def clerk(monkeypatch):
    """A Clerk issuer whose key set holds CLERK_KEY's public half."""
    monkeypatch.setattr(settings, "clerk_issuer", ISSUER)
    monkeypatch.setattr(settings, "environment", "production")
    fake = SimpleNamespace(get_signing_key_from_jwt=lambda token: SimpleNamespace(key=CLERK_KEY.public_key()))
    monkeypatch.setattr(identity, "_get_jwks_client", lambda: fake)


def clerk_token(key=CLERK_KEY, **overrides):
    now = int(time.time())
    claims = {"sub": "user_abc", "email": "a@example.com", "iss": ISSUER, "iat": now, "exp": now + 600, **overrides}
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key, algorithm="RS256")


# --- Clerk (RS256) ---------------------------------------------------------------------------


def test_a_valid_clerk_token_is_accepted():
    who = identity.verify_identity_token(clerk_token())
    assert (who.external_auth_id, who.email, who.provider) == ("user_abc", "a@example.com", "clerk")


@pytest.mark.parametrize("token", [
    pytest.param(lambda: clerk_token(iss="https://evil.example.com"), id="wrong issuer"),
    pytest.param(lambda: clerk_token(exp=int(time.time()) - 10), id="expired"),
    pytest.param(lambda: clerk_token(sub=None), id="no subject"),
    pytest.param(lambda: clerk_token(key=OTHER_KEY), id="signed by another key"),
    pytest.param(lambda: clerk_token()[:-4] + "AAAA", id="tampered signature"),
    pytest.param(lambda: jwt.encode({"sub": "user_abc", "iss": ISSUER, "exp": int(time.time()) + 600}, key=None, algorithm="none"), id="unsigned (alg none)"),
    pytest.param(lambda: jwt.encode({"sub": "user_abc", "iss": ISSUER, "exp": int(time.time()) + 600}, "x" * 64, algorithm="HS256"), id="HS256 with a guessed secret"),
    pytest.param(lambda: "not-a-token", id="garbage"),
])
def test_a_bad_clerk_token_is_refused_with_401(token):
    with pytest.raises(HTTPException) as err:
        identity.verify_identity_token(token())
    assert err.value.status_code == 401


def test_the_public_key_cannot_be_used_as_an_hmac_secret():
    """Algorithm confusion: forge an HS256 token whose 'secret' is the public key everyone can read."""
    public_pem = CLERK_KEY.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)

    def b64(raw: bytes) -> bytes:
        return base64.urlsafe_b64encode(raw).rstrip(b"=")

    # Built by hand: current PyJWT refuses to sign with a PEM key as an HMAC secret, but an attacker would not use PyJWT.
    signing_input = b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode()) + b"." + b64(json.dumps({"sub": "admin", "iss": ISSUER, "exp": int(time.time()) + 600}).encode())
    forged = (signing_input + b"." + b64(hmac.new(public_pem, signing_input, hashlib.sha256).digest())).decode()
    with pytest.raises(HTTPException) as err:
        identity.verify_identity_token(forged)
    assert err.value.status_code == 401


def test_a_dev_token_is_not_accepted_outside_local_development():
    """Production never takes the dev stand-in, even one signed with the real app secret."""
    now = int(time.time())
    dev = jwt.encode({"sub": "dev_x", "email": "x@example.com", "iss": identity.DEV_TOKEN_ISSUER, "iat": now, "exp": now + 600}, settings.app_jwt_secret, algorithm="HS256")
    with pytest.raises(HTTPException) as err:
        identity.verify_identity_token(dev)
    assert err.value.status_code == 401


def test_without_a_clerk_issuer_the_server_refuses_instead_of_accepting_anything(monkeypatch):
    monkeypatch.undo()  # drop the fixture's fake key set
    monkeypatch.setattr(settings, "clerk_issuer", "")
    monkeypatch.setattr(settings, "environment", "production")
    monkeypatch.setattr(identity, "_jwks_client", None)
    with pytest.raises(HTTPException) as err:
        identity.verify_identity_token(clerk_token())
    assert err.value.status_code == 503


# --- our own session token (HS256) ------------------------------------------------------------


def test_a_session_token_round_trips_with_its_org_and_role():
    user, org = uuid.uuid4(), uuid.uuid4()
    claims = app_session.decode_app_token(app_session.issue_app_token(user, org, "client_admin"))
    assert (claims["sub"], claims["org_id"], claims["role"]) == (str(user), str(org), "client_admin")


@pytest.mark.parametrize("make", [
    pytest.param(lambda: jwt.encode({"sub": "u", "org_id": "o", "role": "client_admin", "exp": int(time.time()) - 5}, settings.app_jwt_secret, algorithm="HS256"), id="expired"),
    pytest.param(lambda: jwt.encode({"sub": "u", "org_id": "o", "exp": int(time.time()) + 60}, settings.app_jwt_secret, algorithm="HS256"), id="no role"),
    pytest.param(lambda: jwt.encode({"sub": "u", "org_id": "o", "role": "super_admin", "exp": int(time.time()) + 60}, "another-secret-" * 4, algorithm="HS256"), id="signed with the wrong secret"),
    pytest.param(lambda: jwt.encode({"sub": "u", "org_id": "o", "role": "super_admin", "exp": int(time.time()) + 60}, key=None, algorithm="none"), id="unsigned"),
    pytest.param(lambda: app_session.issue_app_token(uuid.uuid4(), uuid.uuid4(), "client_viewer")[:-3] + "AAA", id="tampered"),
])
def test_a_bad_session_token_is_refused(make):
    with pytest.raises(jwt.InvalidTokenError):
        app_session.decode_app_token(make())
