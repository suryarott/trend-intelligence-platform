"""The HTTP API: who may call it, what it accepts, what it refuses, and a job run end to end against a local site."""

import asyncio
import csv
import io
import json
import time
from types import SimpleNamespace

import pytest
from scrapling import Selector
from fastapi.testclient import TestClient

from app.config import settings
from app.fetcher import Fetcher
from app.main import create_app
from app.proxies import ProxyPool
from app.store import Store

HEAD = {"Authorization": "Bearer test-token"}


def target(site=None, **over):
    base = site.base if site else "https://site.example"
    return {"url_template": f"{base}/search?q={{keyword}}", "row_selector": ".item", "selectors": {"name": "a.name::text", "price": ".price::text"}, **over}


@pytest.fixture
def client():
    with TestClient(create_app(store=Store(":memory:"), run_worker=False)) as c:
        yield c


@pytest.fixture
def live(site):
    """The real worker and the real fetcher against the local site, with no pauses."""
    fetcher = Fetcher(ProxyPool([]), sleep=lambda s: asyncio.sleep(0))
    with TestClient(create_app(store=Store(":memory:"), fetcher=fetcher, run_worker=True)) as c:
        yield c


def wait_for(client, job_id, want=("completed", "failed", "cancelled"), seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        job = client.get(f"/v1/jobs/{job_id}", headers=HEAD).json()
        if job["status"] in want:
            return job
        time.sleep(0.1)
    raise AssertionError(f"job still {job['status']}: {job}")


# --- who may call it ----------------------------------------------------------------------------------------------------------


def test_every_v1_route_needs_the_token_but_health_does_not(client):
    assert client.get("/health").json()["status"] == "ok"
    for method, path in [("get", "/v1/jobs"), ("get", "/v1/proxies"), ("post", "/v1/jobs"), ("get", "/v1/jobs/x"), ("get", "/v1/jobs/x/results"),
                         ("post", "/v1/jobs/x/cancel"), ("delete", "/v1/jobs/x")]:
        assert getattr(client, method)(path).status_code == 401, path
        assert getattr(client, method)(path, headers={"Authorization": "Bearer wrong"}).status_code == 401, path
    assert client.get("/v1/jobs", headers={"Authorization": "Basic test-token"}).status_code == 401
    assert client.get("/v1/jobs", headers=HEAD).status_code == 200


def test_without_a_configured_token_the_service_refuses_everything_but_health(client, monkeypatch):
    monkeypatch.setattr(settings, "api_token", "")
    assert client.get("/v1/jobs", headers=HEAD).status_code == 503
    assert client.get("/v1/jobs", headers={"Authorization": "Bearer "}).status_code == 503
    assert client.get("/health").json()["token_set"] is False


def test_the_interactive_docs_are_off_unless_asked_for(client):
    assert client.get("/docs").status_code == 404 and client.get("/openapi.json").status_code == 404


# --- creating a job --------------------------------------------------------------------------------------------------------------


def test_a_job_is_queued_with_its_keywords_trimmed_and_repeats_dropped(client, site):
    r = client.post("/v1/jobs", headers=HEAD, json={"name": "beds", "keywords": [" dog bed ", "dog bed", "", "cat toy"], "target": target(site)})
    assert r.status_code == 202
    job = r.json()
    assert job["status"] == "queued" and job["total"] == 2 and job["name"] == "beds" and job["counts"]["queued"] == 2
    assert job["target"]["selectors"] == {"name": "a.name::text", "price": ".price::text"} and job["options"]["use_proxy"] is True


@pytest.mark.parametrize("body, message", [
    ({"target": {"selectors": {"a": "h1::text"}}}, "at least one keyword or address"),
    ({"keywords": ["a"], "target": {"selectors": {"a": "h1::text"}}}, "url_template"),
    ({"keywords": ["a"], "target": {"url_template": "https://s.example/", "selectors": {"a": "h1::text"}}}, "url_template"),
    ({"urls": ["https://s.example/a"], "target": {"selectors": {}}}, "between 1 and 20 selectors"),
    ({"urls": ["https://s.example/a"], "target": {"selectors": {"1bad": "h1::text"}}}, "selector name"),
    ({"urls": ["https://s.example/a"], "target": {"selectors": {"a": "h1::text"}}, "surprise": 1}, "Extra inputs"),
    ({"urls": ["https://s.example/a"], "target": {"selectors": {"a": "h1::text"}}, "options": {"max_attempts": 99}}, "less than or equal to 6"),
])
def test_a_job_that_makes_no_sense_is_refused_with_a_reason(client, body, message):
    r = client.post("/v1/jobs", headers=HEAD, json=body)
    assert r.status_code == 422 and message in r.text


def test_a_selector_that_is_not_css_is_refused_before_anything_is_queued(client):
    r = client.post("/v1/jobs", headers=HEAD, json={"urls": ["https://s.example/a"], "target": {"selectors": {"a": "div[[["}}})
    assert r.status_code == 422 and "not a valid CSS selector" in r.text
    assert client.get("/v1/jobs", headers=HEAD).json() == []


def test_addresses_inside_our_network_are_refused_at_creation(client, monkeypatch):
    monkeypatch.setattr(settings, "allow_private_hosts", False)
    for url in ("http://169.254.169.254/latest/meta-data/", "file:///etc/passwd", "https://user:pw@s.example/", "https://s.example:8443/"):
        r = client.post("/v1/jobs", headers=HEAD, json={"urls": [url], "target": {"selectors": {"a": "h1::text"}}})
        assert r.status_code == 422, url
    r = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["x"], "target": {"url_template": "http://10.0.0.5/s?q={keyword}", "selectors": {"a": "h1::text"}}})
    assert r.status_code == 422 and "10.0.0.5" in r.text


def test_the_size_limit_and_the_proxy_requirement_are_enforced(client, monkeypatch):
    monkeypatch.setattr(settings, "max_items_per_job", 3)
    r = client.post("/v1/jobs", headers=HEAD, json={"keywords": list("abcd"), "target": target()})
    assert r.status_code == 422 and "at most 3" in r.text
    monkeypatch.setattr(settings, "require_proxy", True)
    r = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a"], "target": target(), "options": {"use_proxy": False}})
    assert r.status_code == 422 and "without a proxy" in r.text


# --- uploading a file ------------------------------------------------------------------------------------------------------------


def upload(client, name, content, spec, **kw):
    return client.post("/v1/jobs/upload", headers=HEAD, files={"file": (name, io.BytesIO(content), "text/plain")}, data={"spec": json.dumps(spec)}, **kw)


def test_a_csv_of_keywords_becomes_a_job_named_after_the_file(client, site):
    r = upload(client, "beds.csv", b"keyword,notes\ndog bed,a\ncat toy,b\ndog bed,again\n,blank\n", {"target": target(site)})
    assert r.status_code == 202
    job = r.json()
    assert job["total"] == 2 and job["name"] == "beds.csv" and job["skipped"] == 2


def test_a_text_file_with_addresses_needs_no_template(client):
    r = upload(client, "pages.txt", b"https://s.example/a\nhttps://s.example/b\n", {"name": "pages", "target": {"selectors": {"t": "h1::text"}}})
    assert r.status_code == 202 and r.json()["total"] == 2 and r.json()["name"] == "pages"


@pytest.mark.parametrize("name, content, spec, code, message", [
    ("k.xlsx", b"x", {"target": {"selectors": {"a": "h1::text"}}}, 422, "upload a .txt"),
    ("k.txt", b"# nothing\n", {"target": {"selectors": {"a": "h1::text"}}}, 422, "no keywords or addresses"),
    ("k.txt", b"dog bed\n", {"target": {"selectors": {"a": "h1::text"}}}, 422, "url_template"),
    ("k.txt", b"https://s.example/a\n", {"target": {}}, 422, "spec"),
])
def test_an_upload_that_cannot_be_used_is_refused_with_a_reason(client, name, content, spec, code, message):
    r = upload(client, name, content, spec)
    assert r.status_code == code and message in r.text


def test_a_spec_that_is_not_json_is_refused(client):
    r = client.post("/v1/jobs/upload", headers=HEAD, files={"file": ("k.txt", io.BytesIO(b"a\n"), "text/plain")}, data={"spec": "{nope"})
    assert r.status_code == 422 and "spec" in r.text


def test_a_file_over_the_size_limit_is_refused_without_being_read_whole(client, monkeypatch):
    monkeypatch.setattr(settings, "max_upload_bytes", 100)
    r = upload(client, "k.txt", b"keyword\n" * 50, {"target": target()})
    assert r.status_code == 413


def test_an_upload_needs_the_token(client):
    r = client.post("/v1/jobs/upload", files={"file": ("k.txt", io.BytesIO(b"a"), "text/plain")}, data={"spec": "{}"})
    assert r.status_code == 401


# --- reading, cancelling, deleting -----------------------------------------------------------------------------------------------


def test_jobs_are_listed_newest_first_and_an_unknown_job_is_404(client, site):
    for name in ("one", "two"):
        client.post("/v1/jobs", headers=HEAD, json={"name": name, "keywords": ["a"], "target": target(site)})
    assert [j["name"] for j in client.get("/v1/jobs", headers=HEAD).json()] == ["two", "one"]
    assert len(client.get("/v1/jobs?limit=1", headers=HEAD).json()) == 1
    for path in ("/v1/jobs/nope", "/v1/jobs/nope/results"):
        assert client.get(path, headers=HEAD).status_code == 404
    assert client.post("/v1/jobs/nope/cancel", headers=HEAD).status_code == 404
    assert client.delete("/v1/jobs/nope", headers=HEAD).status_code == 404


def test_a_queued_job_can_be_cancelled_and_then_deleted_but_not_deleted_while_it_runs(client, site):
    job_id = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a", "b"], "target": target(site)}).json()["id"]
    assert client.delete(f"/v1/jobs/{job_id}", headers=HEAD).status_code == 409
    cancelled = client.post(f"/v1/jobs/{job_id}/cancel", headers=HEAD).json()
    assert cancelled["status"] == "cancelled" and cancelled["counts"]["cancelled"] == 2
    assert client.delete(f"/v1/jobs/{job_id}", headers=HEAD).status_code == 204
    assert client.get(f"/v1/jobs/{job_id}", headers=HEAD).status_code == 404


def test_the_proxy_status_shows_the_pool_without_credentials(site):
    pool = ProxyPool(["http://user:hunter2@10.0.0.1:3128", "socks5://10.0.0.2:1080"])
    with TestClient(create_app(store=Store(":memory:"), fetcher=Fetcher(pool), run_worker=False)) as c:
        body = c.get("/v1/proxies", headers=HEAD).json()
        assert body["configured"] == 2 and body["ready"] == 2 and body["require_proxy"] is False
        assert "hunter2" not in json.dumps(body) and {p["proxy"] for p in body["proxies"]} == {"http://10.0.0.1:3128", "socks5://10.0.0.2:1080"}
        assert c.get("/health").json()["proxies"] == 2


def test_the_csv_export_neutralises_values_a_spreadsheet_would_run_as_formulas(site):
    store = Store(":memory:")
    job_id = store.create_job("x", {"target": target(site), "options": {}}, [{"keyword": "=cmd"}, {"keyword": "ok"}])
    a, b = store.claim_next(), store.claim_next()
    store.finish_item(a.id, a.job_id, ok=True, http_status=200, proxy=None, error=None, attempts=1,
                      rows=[{"name": '=HYPERLINK("http://evil.example","x")', "price": "+1", "tags": ["a", "-b"]}])
    store.finish_item(b.id, b.job_id, ok=False, http_status=404, proxy=None, error="@bad", rows=None, attempts=1)
    with TestClient(create_app(store=store, run_worker=False)) as c:
        text = c.get(f"/v1/jobs/{job_id}/results?format=csv", headers=HEAD).text
    lines = text.strip().splitlines()
    assert lines[0] == "keyword,url,status,error,name,price,tags"
    assert lines[1].startswith("'=cmd,") and "'=HYPERLINK" in lines[1] and "'+1" in lines[1]
    assert lines[2] == "ok,,failed,'@bad,,,"
    assert not any(cell.startswith(("=", "+", "-", "@")) for line in lines[1:] for cell in next(csv.reader([line])))


# --- a job, end to end ---------------------------------------------------------------------------------------------------------------


def test_keywords_are_fetched_read_and_returned_as_json_and_csv(live, site):
    job_id = live.post("/v1/jobs", headers=HEAD, json={"keywords": ["dog bed", "cat toy"], "urls": [f"{site.base}/missing"], "target": target(site)}).json()["id"]
    job = wait_for(live, job_id)
    assert job["status"] == "completed" and job["counts"] == {"queued": 0, "running": 0, "done": 2, "failed": 1, "cancelled": 0}
    assert job["started_at"] and job["finished_at"]
    results = live.get(f"/v1/jobs/{job_id}/results", headers=HEAD).json()
    assert results["total"] == 3
    by = {i["keyword"] or i["url"]: i for i in results["items"]}
    assert by["dog bed"]["rows"] == [{"name": "Orthopedic dog bed", "price": "$19.99"}, {"name": "Cooling dog bed", "price": "$24.50"}]
    assert by["dog bed"]["status"] == "done" and by["dog bed"]["http_status"] == 200 and by["dog bed"]["error"] is None
    assert by[f"{site.base}/missing"]["status"] == "failed" and by[f"{site.base}/missing"]["error"] == "HTTP 404"
    assert sorted(h for h in site.hits if h.startswith("/search")) == ["/search?q=cat+toy", "/search?q=dog+bed"]  # the keyword is URL-encoded
    csv_text = live.get(f"/v1/jobs/{job_id}/results?format=csv", headers=HEAD).text
    assert "keyword,url,status,error,name,price" in csv_text and "Orthopedic dog bed,$19.99" in csv_text


def test_a_page_with_no_matching_rows_is_done_with_a_note_and_a_job_where_everything_fails_is_failed(live, site):
    only = {"url_template": f"{site.base}/empty?q={{keyword}}", "row_selector": ".item", "selectors": {"name": "a.name::text"}}
    first = live.post("/v1/jobs", headers=HEAD, json={"keywords": ["x"], "target": only}).json()["id"]
    assert wait_for(live, first)["status"] == "completed"
    item = live.get(f"/v1/jobs/{first}/results", headers=HEAD).json()["items"][0]
    assert item["status"] == "done" and item["rows"] == [] and "no rows matched" in item["error"]
    second = live.post("/v1/jobs", headers=HEAD, json={"urls": [f"{site.base}/missing"], "target": {"selectors": {"a": "h1::text"}}}).json()["id"]
    assert wait_for(live, second)["status"] == "failed"


def test_a_job_uploaded_as_a_file_runs_the_same_way(live, site):
    r = upload(live, "k.csv", b"keyword\ndog bed\n", {"target": target(site, max_rows=1)})
    job = wait_for(live, r.json()["id"])
    items = live.get(f"/v1/jobs/{job['id']}/results", headers=HEAD).json()["items"]
    assert job["status"] == "completed" and [row["name"] for row in items[0]["rows"]] == ["Orthopedic dog bed"]  # max_rows=1


def test_a_keyword_or_address_that_is_too_long_is_refused(client):
    r = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["x" * 201], "target": target()})
    assert r.status_code == 422 and "at most 200 characters" in r.text
    r = client.post("/v1/jobs", headers=HEAD, json={"urls": ["https://s.example/" + "a" * 2000], "target": {"selectors": {"a": "h1::text"}}})
    assert r.status_code == 422 and "at most 200 characters" in r.text
    assert client.post("/v1/jobs", headers=HEAD, json={"keywords": ["x" * 200], "target": target()}).status_code == 202


def test_a_job_that_is_running_cannot_be_deleted(client, site):
    job_id = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a", "b"], "target": target(site)}).json()["id"]
    client.app.state.store.claim_next()  # the worker has taken the first item
    assert client.get(f"/v1/jobs/{job_id}", headers=HEAD).json()["status"] == "running"
    assert client.delete(f"/v1/jobs/{job_id}", headers=HEAD).status_code == 409


def test_a_jobs_options_reach_the_fetcher_proxy_pause_attempts_and_timeout():
    seen = []

    async def get(url, proxy, timeout):
        seen.append((url, proxy, timeout))
        html = "<html><body><h1>Hi</h1></body></html>"
        return SimpleNamespace(status=200, body=html.encode(), headers={}, css=Selector(html).css)

    pool = ProxyPool(["http://10.9.9.9:3128"])
    with TestClient(create_app(store=Store(":memory:"), fetcher=Fetcher(pool, get=get), run_worker=True)) as c:
        direct = c.post("/v1/jobs", headers=HEAD, json={"urls": ["https://s.example/a"], "target": {"selectors": {"h": "h1::text"}},
                                                         "options": {"use_proxy": False, "timeout_seconds": 7}}).json()["id"]
        wait_for(c, direct)
        proxied = c.post("/v1/jobs", headers=HEAD, json={"urls": ["https://s.example/b"], "target": {"selectors": {"h": "h1::text"}}}).json()["id"]
        wait_for(c, proxied)
        assert c.get(f"/v1/jobs/{direct}/results", headers=HEAD).json()["items"][0]["rows"] == [{"h": "Hi"}]
    assert seen == [("https://s.example/a", None, 7), ("https://s.example/b", "http://10.9.9.9:3128", settings.timeout_seconds)]


def test_a_jobs_pause_attempts_timeout_and_proxy_choice_are_passed_to_the_fetcher_as_asked():
    from app.fetcher import Outcome

    seen = []

    class Spy:
        pool = ProxyPool([])

        async def fetch(self, url, **kwargs):
            seen.append((url, kwargs))
            return Outcome(False, 500, error="HTTP 500", attempts=1)

    with TestClient(create_app(store=Store(":memory:"), fetcher=Spy(), run_worker=True)) as c:
        asked = c.post("/v1/jobs", headers=HEAD, json={"urls": ["https://s.example/a"], "target": {"selectors": {"h": "h1::text"}},
                                                        "options": {"use_proxy": False, "delay_seconds": 4, "max_attempts": 5, "timeout_seconds": 9}}).json()["id"]
        wait_for(c, asked)
        default = c.post("/v1/jobs", headers=HEAD, json={"urls": ["https://s.example/b"], "target": {"selectors": {"h": "h1::text"}}}).json()["id"]
        wait_for(c, default)
    assert seen == [
        ("https://s.example/a", {"use_proxy": False, "delay": 4.0, "max_attempts": 5, "timeout": 9}),
        ("https://s.example/b", {"use_proxy": True, "delay": None, "max_attempts": None, "timeout": None}),
    ]
