"""The AWS compose file must give every service that runs the analysis the settings it reads. The worker once lacked
DATABASE_URL_PLATFORM_ADMIN (the platform spend guard in app/pipeline.py needs it): it looked for a database on localhost and, on
production, no upload started an analysis. The file is outside the API's own folder, so this runs in CI (the whole repository) and is
skipped where only apps/api is present (the Docker dev container)."""

import pathlib
import re

import pytest

def _compose():
    for parent in pathlib.Path(__file__).resolve().parents:  # the nearest folder above this one that has infra/
        candidate = parent / "infra" / "docker-compose.aws.yml"
        if candidate.exists():
            return candidate
    return None


COMPOSE = _compose()


@pytest.mark.skipif(COMPOSE is None, reason="infra/ is not in this checkout")
@pytest.mark.parametrize("service", ["api", "worker", "migrate"])
def test_the_services_that_read_across_clients_have_the_cross_tenant_login(service):
    text = COMPOSE.read_text(encoding="utf-8")
    block = re.search(rf"^  {service}:\n(.*?)(?=^  \S|\Z)", text, re.S | re.M)  # the service's lines, up to the next service
    assert block, f"no service named {service}"
    assert re.search(r"^\s+DATABASE_URL_PLATFORM_ADMIN: postgresql\+asyncpg://app_admin:", block.group(1), re.M)
