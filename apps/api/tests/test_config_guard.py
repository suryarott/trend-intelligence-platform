"""The settings refuse to load outside ENVIRONMENT=local with the public default session secret: production ran on it until
2026-10-25, and anyone who had read app/config.py could have signed a session token for any organization and role."""

import pytest
from pydantic import ValidationError

from app.config import DEV_APP_JWT_SECRET, Settings


@pytest.mark.parametrize("secret", [DEV_APP_JWT_SECRET, ""])
@pytest.mark.parametrize("environment", ["production", "staging"])
def test_outside_local_the_default_or_an_empty_secret_is_refused(environment, secret):
    with pytest.raises(ValidationError, match="APP_JWT_SECRET"):
        Settings(_env_file=None, environment=environment, app_jwt_secret=secret)


def test_outside_local_a_real_secret_loads():
    assert Settings(_env_file=None, environment="production", app_jwt_secret="x" * 64).app_jwt_secret == "x" * 64


def test_local_keeps_the_default():
    assert Settings(_env_file=None, environment="local", app_jwt_secret=DEV_APP_JWT_SECRET).app_jwt_secret == DEV_APP_JWT_SECRET
