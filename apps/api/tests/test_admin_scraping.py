"""Admin → Scraping (app/routers/admin_scraping.py, app/scraping_client.py): only platform admins, every call forwarded to the scraping service with
its own token, the service's reasons shown, its failures turned into a plain message, and each job started, cancelled or deleted audited."""

import json
import uuid

import httpx
import pytest

from app import scraping_client
from app.auth.session import issue_app_token
from app.config import settings

JOB = "0123456789abcdef0123456789abcdef"
TARGET = {"url_template": "https://shop.example/search?q={keyword}", "row_selector": ".item", "selectors": {"name": "a::text"}}
JOB_ANSWER = {"id": JOB, "name": "beds", "status": "queued", "total": 2, "counts": {"queued": 2}, "target": TARGET, "options": {}}


class Engine:
    """A fake scraping service: it records every request and answers from a table of (method, path) -> (status, body)."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.answers: dict = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status, body = self.answers.get((request.method, request.url.path), (200, {}))
        if isinstance(body, bytes):
            return httpx.Response(status, content=body, headers={"content-type": "text/csv"})
        return httpx.Response(status, json=body) if body is not None else httpx.Response(status)

    def last(self) -> httpx.Request:
        return self.requests[-1]


@pytest.fixture
def engine(monkeypatch):
    fake = Engine()
    monkeypatch.setattr(scraping_client, "_transport", httpx.MockTransport(fake))
    monkeypatch.setattr(settings, "scraping_engine_token", "engine-token")
    monkeypatch.setattr(settings, "scraping_engine_url", "http://engine.test:8100")
    return fake


async def user(admin_conn, org, role):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
        org, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return uid, {"Authorization": f"Bearer {issue_app_token(uid, org, role)}"}


@pytest.fixture
async def admin(admin_conn, make_org):
    org = await make_org()
    uid, headers = await user(admin_conn, org, "platform_admin")
    yield org, uid, headers
    await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", uid)


@pytest.fixture
async def web(asgi_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        yield client


async def audit(admin_conn, uid, action):
    return await admin_conn.fetchrow("SELECT entity_type, entity_id, details_json FROM audit_logs WHERE actor_user_id = $1 AND action = $2", uid, action)


async def test_only_platform_admins_can_reach_it_and_the_service_is_not_called_for_anyone_else(web, admin_conn, make_org, engine):
    org = await make_org()
    _, client_headers = await user(admin_conn, org, "client_admin")
    for method, path in [("get", "/admin/scraping/status"), ("get", "/admin/scraping/jobs"), ("post", "/admin/scraping/jobs"),
                         ("get", f"/admin/scraping/jobs/{JOB}"), ("post", f"/admin/scraping/jobs/{JOB}/cancel"), ("delete", f"/admin/scraping/jobs/{JOB}")]:
        assert (await getattr(web, method)(path, headers=client_headers)).status_code == 403, path
        assert (await getattr(web, method)(path)).status_code in (401, 403), path
    assert engine.requests == []


async def test_a_job_is_forwarded_with_the_services_own_token_and_audited(web, admin_conn, admin, engine):
    _, uid, headers = admin
    engine.answers[("POST", "/v1/jobs")] = (202, JOB_ANSWER)
    body = {"name": "beds", "keywords": ["dog bed", "cat toy"], "target": TARGET, "options": {"use_proxy": True}}
    r = await web.post("/admin/scraping/jobs", json=body, headers=headers)
    assert r.status_code == 202 and r.json()["id"] == JOB
    sent = engine.last()
    assert sent.headers["authorization"] == "Bearer engine-token" and str(sent.url) == "http://engine.test:8100/v1/jobs"
    assert json.loads(sent.content) == {**body, "urls": []}  # the job as sent, with the list the caller left out empty
    row = await audit(admin_conn, uid, "scraping.job.create")
    assert row["entity_type"] == "scraping_job" and str(row["entity_id"]).replace("-", "") == JOB
    details = json.loads(row["details_json"])
    assert details["hosts"] == ["shop.example"] and details["items"] == 2 and details["source"] == "keywords"


async def test_an_uploaded_file_and_its_spec_are_forwarded_and_audited_with_the_file_name(web, admin_conn, admin, engine):
    _, uid, headers = admin
    engine.answers[("POST", "/v1/jobs/upload")] = (202, JOB_ANSWER)
    spec = json.dumps({"target": TARGET})
    r = await web.post("/admin/scraping/jobs/upload", headers=headers, files={"file": ("beds.csv", b"keyword\ndog bed\n", "text/csv")}, data={"spec": spec})
    assert r.status_code == 202
    sent = engine.last().content
    assert b'filename="beds.csv"' in sent and b"keyword\ndog bed\n" in sent and spec.encode() in sent
    assert engine.last().headers["authorization"] == "Bearer engine-token"
    details = json.loads((await audit(admin_conn, uid, "scraping.job.create"))["details_json"])
    assert details["source"] == "file" and details["file"] == "beds.csv"


async def test_a_paid_job_is_audited_with_its_source_and_a_job_fetched_here_with_none(web, admin_conn, admin, engine):
    _, uid, headers = admin
    engine.answers[("POST", "/v1/jobs")] = (202, JOB_ANSWER)
    engine.answers[("POST", "/v1/jobs/upload")] = (202, JOB_ANSWER)
    paid = {"keywords": ["candy"], "target": {"source": "walmart"}}
    assert (await web.post("/admin/scraping/jobs", json=paid, headers=headers)).status_code == 202
    assert json.loads(engine.last().content)["target"] == {"source": "walmart"}  # forwarded untouched: the service owns what a source means
    assert (await web.post("/admin/scraping/jobs", json={"keywords": ["a"], "target": TARGET}, headers=headers)).status_code == 202
    assert (await web.post("/admin/scraping/jobs/upload", headers=headers, files={"file": ("t.csv", b"url\nhttps://www.target.com/p/x\n", "text/csv")},
                           data={"spec": json.dumps({"target": {"source": "target"}})})).status_code == 202
    assert (await web.post("/admin/scraping/jobs/upload", headers=headers, files={"file": ("n.csv", b"keyword\na\n", "text/csv")}, data={"spec": "[1, 2]"})).status_code == 202
    rows = await admin_conn.fetch("SELECT details_json FROM audit_logs WHERE actor_user_id = $1 AND action = 'scraping.job.create' ORDER BY created_at", uid)
    assert [json.loads(r["details_json"])["provider"] for r in rows] == ["walmart", None, "target", None]


async def test_a_file_over_the_limit_is_refused_here_without_calling_the_service(web, admin, engine):
    _, _, headers = admin
    r = await web.post("/admin/scraping/jobs/upload", headers=headers, files={"file": ("big.txt", b"x" * 5_000_001, "text/plain")}, data={"spec": "{}"})
    assert r.status_code == 413 and engine.requests == []


async def test_the_services_reasons_for_refusing_a_request_are_shown_as_they_are(web, admin, engine):
    _, _, headers = admin
    engine.answers[("POST", "/v1/jobs")] = (422, {"detail": [{"loc": ["body", "target", "selectors"], "msg": "give between 1 and 20 selectors"}]})
    r = await web.post("/admin/scraping/jobs", json={"keywords": ["a"], "target": TARGET}, headers=headers)
    assert r.status_code == 422 and r.json()["detail"] == "target.selectors: give between 1 and 20 selectors"
    engine.answers[("POST", "/v1/jobs")] = (422, {"detail": "http://10.0.0.5/: 10.0.0.5 is not a public address"})
    r = await web.post("/admin/scraping/jobs", json={"keywords": ["a"], "target": TARGET}, headers=headers)
    assert r.status_code == 422 and "not a public address" in r.json()["detail"]
    engine.answers[("GET", f"/v1/jobs/{JOB}")] = (404, {"detail": "no such job"})
    assert (await web.get(f"/admin/scraping/jobs/{JOB}", headers=headers)).status_code == 404
    engine.answers[("POST", f"/v1/jobs/{JOB}/cancel")] = (409, {"detail": "already over"})
    assert (await web.post(f"/admin/scraping/jobs/{JOB}/cancel", headers=headers)).status_code == 409


async def test_when_the_service_is_down_or_refuses_our_token_the_admin_gets_a_plain_message_and_never_the_token(web, admin, engine, monkeypatch):
    _, _, headers = admin
    for status, message in ((401, "did not accept the API's token"), (503, "did not accept the API's token"), (500, "failed (500)"), (502, "failed (502)")):
        engine.answers[("GET", "/v1/jobs")] = (status, {"detail": "secret-token-engine-token leaked here"})
        r = await web.get("/admin/scraping/jobs", headers=headers)
        assert r.status_code == 502 and "engine-token" not in r.text and message in r.json()["detail"], status

    def down(request):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(scraping_client, "_transport", httpx.MockTransport(down))
    r = await web.get("/admin/scraping/jobs", headers=headers)
    assert r.status_code == 502 and "not reachable" in r.json()["detail"]


async def test_without_a_token_the_routes_say_the_engine_is_not_set_up(web, admin, engine, monkeypatch):
    _, _, headers = admin
    monkeypatch.setattr(settings, "scraping_engine_token", "")
    r = await web.get("/admin/scraping/jobs", headers=headers)
    assert r.status_code == 503 and "SCRAPING_ENGINE_TOKEN" in r.json()["detail"] and engine.requests == []


async def test_a_job_id_can_only_be_a_job_id_so_nothing_else_of_the_service_can_be_reached(web, admin, engine):
    _, _, headers = admin
    for bad in ("..%2Fproxies", "..", "ZZZ", "0123", JOB.upper(), JOB + "0", "a" * 31):
        r = await web.get(f"/admin/scraping/jobs/{bad}", headers=headers)
        assert r.status_code in (404, 422), bad
    assert engine.requests == []


async def test_listing_passes_the_page_through_and_status_reports_queue_and_proxies(web, admin, engine):
    _, _, headers = admin
    engine.answers[("GET", "/v1/jobs")] = (200, [JOB_ANSWER])
    assert (await web.get("/admin/scraping/jobs?limit=5&offset=10", headers=headers)).json() == [JOB_ANSWER]
    assert dict(engine.last().url.params) == {"limit": "5", "offset": "10"}
    engine.answers[("GET", "/health")] = (200, {"status": "ok", "queued": 3, "running": 1, "proxies": 2})
    engine.answers[("GET", "/v1/proxies")] = (200, {"configured": 2, "ready": 1, "proxies": []})
    status = (await web.get("/admin/scraping/status", headers=headers)).json()
    assert status == {"reachable": True, "queued": 3, "running": 1, "proxies": {"configured": 2, "ready": 1, "proxies": []}}


async def test_results_come_back_as_json_or_as_a_csv_download(web, admin, engine):
    _, _, headers = admin
    engine.answers[("GET", f"/v1/jobs/{JOB}/results")] = (200, {"job_id": JOB, "total": 1, "items": []})
    assert (await web.get(f"/admin/scraping/jobs/{JOB}/results", headers=headers)).json()["total"] == 1
    assert dict(engine.last().url.params)["format"] == "json"
    engine.answers[("GET", f"/v1/jobs/{JOB}/results")] = (200, b"keyword,url\ndog bed,\n")
    r = await web.get(f"/admin/scraping/jobs/{JOB}/results?format=csv&limit=50", headers=headers)
    assert r.text == "keyword,url\ndog bed,\n" and r.headers["content-type"].startswith("text/csv")
    assert r.headers["content-disposition"] == 'attachment; filename="scrape-01234567.csv"' and dict(engine.last().url.params)["limit"] == "50"
    assert (await web.get(f"/admin/scraping/jobs/{JOB}/results?format=xml", headers=headers)).status_code == 422


async def test_cancelling_and_deleting_a_job_are_audited(web, admin_conn, admin, engine):
    _, uid, headers = admin
    engine.answers[("POST", f"/v1/jobs/{JOB}/cancel")] = (200, {**JOB_ANSWER, "status": "cancelled"})
    assert (await web.post(f"/admin/scraping/jobs/{JOB}/cancel", headers=headers)).json()["status"] == "cancelled"
    assert await audit(admin_conn, uid, "scraping.job.cancel") is not None
    engine.answers[("GET", f"/v1/jobs/{JOB}")] = (200, {**JOB_ANSWER, "status": "cancelled"})
    engine.answers[("DELETE", f"/v1/jobs/{JOB}")] = (204, None)
    assert (await web.delete(f"/admin/scraping/jobs/{JOB}", headers=headers)).status_code == 204
    assert [r.method for r in engine.requests[-2:]] == ["GET", "DELETE"] and await audit(admin_conn, uid, "scraping.job.delete") is not None
    engine.answers[("DELETE", f"/v1/jobs/{JOB}")] = (409, {"detail": "cancel the job before deleting it"})
    r = await web.delete(f"/admin/scraping/jobs/{JOB}", headers=headers)
    assert r.status_code == 409 and "cancel the job" in r.json()["detail"]
