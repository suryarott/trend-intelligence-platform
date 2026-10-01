"""app/config.py::migration_database_url: the admin URL locally, and on
AWS the current RDS master password from Secrets Manager on the runtime
URL's host and database — escaped, since RDS passwords contain @ / : etc."""

import json
import sys
import types

from sqlalchemy.engine import make_url

from app import config


def test_migration_database_url(monkeypatch):
    monkeypatch.setattr(config.settings, "master_db_secret_arn", "")
    assert config.migration_database_url() == config.settings.database_url_admin

    secret = {"username": "postgres", "password": "p@ss/w:rd#1"}
    calls = []

    class FakeSecrets:
        def get_secret_value(self, SecretId):
            calls.append(SecretId)
            return {"SecretString": json.dumps(secret)}

    monkeypatch.setitem(sys.modules, "boto3", types.SimpleNamespace(client=lambda name: FakeSecrets()))
    monkeypatch.setattr(config.settings, "master_db_secret_arn", "arn:aws:secretsmanager:us-east-2:1:secret:rds!db-x")
    monkeypatch.setattr(config.settings, "database_url", "postgresql+asyncpg://app_user:pw@db.example:5432/trend_intel")

    url = make_url(config.migration_database_url())
    assert calls == ["arn:aws:secretsmanager:us-east-2:1:secret:rds!db-x"]
    assert (url.username, url.password, url.host, url.port, url.database) == (
        "postgres", "p@ss/w:rd#1", "db.example", 5432, "trend_intel"
    )
