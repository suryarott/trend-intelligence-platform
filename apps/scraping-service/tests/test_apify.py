"""The paid sources (Walmart, Target through Apify): what is sent to the actor, what comes back as rows, and every limit on the spending.
Apify itself is a small local server that keeps what it was asked, so nothing is bought."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from app import apify
from app.config import settings
from app.main import create_app
from app.store import Store

HEAD = {"Authorization": "Bearer test-token"}
APIFY_TOKEN = "apify-secret-token-123"
WALMART, TARGET = "automation-lab/walmart-scraper", "automly/target-com-scraper"

WALMART_ITEM = {
    "usItemId": "15391351147", "name": "Patio Furniture Set Clearance, 5 Pieces", "brand": "", "price": "189.99", "priceString": "$189.99",
    "wasPrice": "$329.99", "savings": "SAVE $140.00", "onSale": True, "rating": 4.4, "reviewCount": 50, "seller": "Jolifa", "flag": "Clearance",
    "inStock": True, "isSponsored": "True", "thumbnail": "https://i5.walmartimages.com/a.jpg", "url": "https://www.walmart.com/ip/Patio/15391351147",
    "scrapedAt": "2026-10-13T18:02:32Z",
}
TARGET_ITEM = {
    "type": "product", "tcin": "85966360", "title": "Apple iPad (A16) 11-inch Wi-Fi 128GB - Pink", "brand": "Apple", "formattedPrice": "$424.99",
    "regularPrice": 449.99, "isOnSale": True, "availability": "IN_STOCK", "rating": None, "reviewCount": 12, "seller": None,
    "badges": ["Bestseller", "Rarely returned", "Apple iPadOS"], "images": ["https://target.scene7.com/1", "https://target.scene7.com/2"],
    "url": "https://www.target.com/p/apple-ipad/-/A-85966360", "specifications": {"Weight": "1 lb"},
}


class FakeApify:
    def __init__(self, server: ThreadingHTTPServer) -> None:
        self.base = f"http://127.0.0.1:{server.server_address[1]}"
        self.runs: list[dict] = []
        self.aborted: list[str] = []
        self.limit_calls = 0
        self.items: dict[str, list] = {}
        self.run_status = "SUCCEEDED"  # what a started run is, and stays
        self.usage, self.limit = 1.0, 19.0
        self.http_error: int | None = None
        self.bad_tokens = 0
        self.ignore_limit = False
        self.lock = threading.Lock()


@pytest.fixture
def fake():
    holder: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, payload, status=200):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _gate(self) -> bool:
            f: FakeApify = holder["fake"]
            if self.headers.get("Authorization") != f"Bearer {APIFY_TOKEN}":
                f.bad_tokens += 1
                self._json({"error": "bad token"}, 401)
                return False
            if f.http_error:
                self._json({"error": f"secret detail {APIFY_TOKEN}"}, f.http_error)
                return False
            return True

        def do_POST(self):
            f: FakeApify = holder["fake"]
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            if not self._gate():
                return
            parts = urlsplit(self.path)
            if parts.path.startswith("/acts/") and parts.path.endswith("/runs"):
                actor = parts.path.split("/")[2].replace("~", "/")
                with f.lock:
                    f.runs.append({"actor": actor, "query": {k: v[0] for k, v in parse_qs(parts.query).items()}, "input": json.loads(body)})
                    n = len(f.runs)
                return self._json({"data": {"id": f"{n}~{actor.replace('/', '~')}", "status": f.run_status, "defaultDatasetId": f"ds~{actor.replace('/', '~')}"}})
            if parts.path.endswith("/abort"):
                f.aborted.append(parts.path)
                return self._json({"data": {}})
            self._json({}, 404)

        def do_GET(self):
            f: FakeApify = holder["fake"]
            if not self._gate():
                return
            parts = urlsplit(self.path)
            if parts.path == "/users/me/limits":
                f.limit_calls += 1
                return self._json({"data": {"current": {"monthlyUsageUsd": f.usage}, "limits": {"maxMonthlyUsageUsd": f.limit}}})
            if parts.path.startswith("/actor-runs/"):
                run_id = parts.path.split("/")[2]
                return self._json({"data": {"id": run_id, "status": f.run_status, "defaultDatasetId": f"ds~{run_id.split('~', 1)[1]}"}})
            if parts.path.startswith("/datasets/"):
                actor = parts.path.split("/")[2][3:].replace("~", "/")
                limit = int(parse_qs(parts.query).get("limit", ["1000"])[0])
                return self._json(f.items.get(actor, []) if f.ignore_limit else f.items.get(actor, [])[:limit])
            self._json({}, 404)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    holder["fake"] = FakeApify(server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield holder["fake"]
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def _apify_settings(monkeypatch, fake):
    for name, value in {
        "apify_token": APIFY_TOKEN, "apify_base_url": fake.base, "apify_timeout_seconds": 5, "apify_items_per_page": 50,
        "apify_max_items_per_page": 100, "apify_max_items_per_job": 200, "apify_max_usd_per_job": 5.0, "apify_budget_reserve_usd": 1.0,
    }.items():
        monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(apify, "_limits", None)


@pytest.fixture
def client():
    with TestClient(create_app(store=Store(":memory:"), run_worker=True)) as c:
        yield c


@pytest.fixture
def one_at_a_time(monkeypatch):
    """A client whose worker takes one item at a time, so what an item sees of the job's spending does not depend on timing."""
    monkeypatch.setattr(settings, "workers", 1)
    with TestClient(create_app(store=Store(":memory:"), run_worker=True)) as c:
        yield c


def wait_for(client, job_id, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        job = client.get(f"/v1/jobs/{job_id}", headers=HEAD).json()
        if job["status"] in ("completed", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job still {job['status']}: {job}")


def run_job(client, source, *, keywords=(), urls=(), **target):
    created = client.post("/v1/jobs", headers=HEAD, json={"keywords": list(keywords), "urls": list(urls), "target": {"source": source, **target}})
    assert created.status_code == 202, created.text
    job = wait_for(client, created.json()["id"])
    items = client.get(f"/v1/jobs/{job['id']}/results", headers=HEAD).json()["items"]
    return job, items


# --- Walmart -----------------------------------------------------------------------------------------------------------------------------


def test_walmart_keywords_are_one_run_each_with_readable_columns_and_a_cost(client, fake):
    fake.items[WALMART] = [WALMART_ITEM, {**WALMART_ITEM, "usItemId": "2", "name": "Second", "onSale": False}]
    job, items = run_job(client, "walmart", keywords=["clearance furniture", "candy"])
    assert job["status"] == "completed" and job["counts"]["done"] == 2
    assert sorted(r["input"]["searchQueries"][0] for r in fake.runs) == ["candy", "clearance furniture"]
    assert all(r["actor"] == WALMART and r["input"]["maxProductsPerSearch"] == 50 and r["input"]["maxSearchPages"] == 1 for r in fake.runs)
    assert all(r["query"]["maxTotalChargeUsd"] == "0.3465" for r in fake.runs)  # 1.5 x the most a run of 50 products can cost
    first = items[0]["rows"][0]
    assert first == {
        "id": "15391351147", "name": "Patio Furniture Set Clearance, 5 Pieces", "brand": None, "price": "$189.99", "was_price": "$329.99",
        "savings": "SAVE $140.00", "on_sale": "yes", "rating": "4.4", "reviews": "50", "seller": "Jolifa", "flag": "Clearance", "in_stock": "yes",
        "sponsored": "yes", "image": "https://i5.walmartimages.com/a.jpg", "product_url": "https://www.walmart.com/ip/Patio/15391351147"}
    assert items[0]["rows"][1]["on_sale"] == "no"
    assert items[0]["proxy"] == "apify" and items[0]["http_status"] is None
    assert items[0]["cost_usd"] == pytest.approx(0.001 + 2 * 0.0046)
    assert job["cost_usd"] == pytest.approx(2 * (0.001 + 2 * 0.0046))


def test_a_walmart_product_without_a_name_is_not_a_row_but_is_still_billed(client, fake):
    fake.items[WALMART] = [WALMART_ITEM, {"usItemId": "9", "price": "1.00"}]
    job, items = run_job(client, "walmart", keywords=["candy"])
    assert [r["id"] for r in items[0]["rows"]] == ["15391351147"]
    assert job["cost_usd"] == pytest.approx(0.001 + 2 * 0.0046)  # Apify charges for what it returned


def test_walmart_addresses_become_searches_or_product_pages_and_category_pages_are_refused_with_a_reason(client, fake):
    fake.items[WALMART] = [WALMART_ITEM]
    urls = [
        "https://www.walmart.com/search?q=Clearance+furniture",
        "https://www.walmart.com/ip/Patio-Furniture-Set/15391351147",
        "https://www.walmart.com/shop/food-and-beverage/candy-new-arrivals",
        "https://www.walmart.com/search?q=",
        "https://www.example.com/search?q=candy",
    ]
    job, items = run_job(client, "walmart", urls=urls)
    by_url = {i["url"]: i for i in items}
    assert len(fake.runs) == 2  # the three refused addresses never reached Apify
    assert [r["input"] for r in fake.runs if "searchQueries" in r["input"]] == [{"searchQueries": ["Clearance furniture"], "maxProductsPerSearch": 50, "maxSearchPages": 1}]
    assert [r["input"] for r in fake.runs if "productUrls" in r["input"]] == [{"productUrls": ["https://www.walmart.com/ip/Patio-Furniture-Set/15391351147"]}]
    assert by_url[urls[0]]["status"] == by_url[urls[1]]["status"] == "done"
    for refused, words in [(urls[2], "category pages"), (urls[3], "no search words"), (urls[4], "not a Walmart address")]:
        assert by_url[refused]["status"] == "failed" and words in by_url[refused]["error"] and by_url[refused]["cost_usd"] == 0
    assert job["counts"] == {"queued": 0, "running": 0, "done": 2, "failed": 3, "cancelled": 0}


# --- Target ------------------------------------------------------------------------------------------------------------------------------


def test_target_keywords_search_pages_categories_and_product_pages_each_get_the_right_input(client, fake):
    fake.items[TARGET] = [TARGET_ITEM, {"type": "category", "title": "not a product"}, {**TARGET_ITEM, "title": ""}]
    urls = ["https://www.target.com/p/apple-ipad/-/A-85966360", "https://www.target.com/c/computers-tablets-deals/-/N-sg5cj",
            "https://www.target.com/s?searchTerm=air+fryer", "https://www.target.com/about", "https://target.com.evil.example/p/x",
            "https://nottarget.com/p/x"]
    job, items = run_job(client, "target", keywords=["air fryer"], urls=urls)
    inputs = [r["input"] for r in fake.runs]
    assert {"searchTerms": ["air fryer"], "maxItems": 50} in inputs
    assert {"startUrls": [{"url": urls[0]}], "maxItems": 1} in inputs
    assert {"startUrls": [{"url": urls[1]}], "maxItems": 50} in inputs
    assert {"startUrls": [{"url": urls[2]}], "maxItems": 50} in inputs
    assert len(inputs) == 4 and all(r["actor"] == TARGET for r in fake.runs)
    refused = {i["url"]: i["error"] for i in items if i["status"] == "failed"}
    assert set(refused) == {urls[3], urls[4], urls[5]} and "search address" in refused[urls[3]]
    assert "not a Target address" in refused[urls[4]] and "not a Target address" in refused[urls[5]]  # a lookalike is not Target either
    row = next(i for i in items if i["keyword"] == "air fryer")["rows"]
    assert row == [{
        "id": "85966360", "title": "Apple iPad (A16) 11-inch Wi-Fi 128GB - Pink", "brand": "Apple", "price": "$424.99", "regular_price": "449.99",
        "on_sale": "yes", "availability": "IN_STOCK", "rating": None, "reviews": "12", "badges": "Bestseller; Rarely returned; Apple iPadOS", "seller": None,
        "image": "https://target.scene7.com/1", "product_url": "https://www.target.com/p/apple-ipad/-/A-85966360"}]  # only products with a title: one row, not three
    assert job["cost_usd"] == pytest.approx(4 * (0.01 + 3 * 0.00155))  # four runs, each returning the three items of the fake dataset


# --- what stops the spending -------------------------------------------------------------------------------------------------------------


def test_a_paid_job_is_refused_up_front_when_apify_is_not_set_up_or_the_job_is_too_big(client, monkeypatch):
    body = {"keywords": ["candy"], "target": {"source": "walmart"}}
    monkeypatch.setattr(settings, "apify_token", "")
    refused = client.post("/v1/jobs", headers=HEAD, json=body)
    assert refused.status_code == 422 and "SCRAPING_APIFY_TOKEN is empty" in refused.text
    monkeypatch.setattr(settings, "apify_token", APIFY_TOKEN)
    monkeypatch.setattr(settings, "apify_max_items_per_job", 3)
    big = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a", "b", "c", "d"], "target": {"source": "walmart"}})
    assert big.status_code == 422 and "at most 3" in big.text
    assert client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a", "b", "c"], "target": {"source": "walmart"}}).status_code == 202


def test_no_run_starts_when_the_month_is_nearly_used_up(client, fake):
    fake.usage, fake.limit = 17.9, 19.0  # a run of 50 Walmart products can cost 0.231; with the 1.00 reserve that is past the limit
    job, items = run_job(client, "walmart", keywords=["candy"])
    assert fake.runs == [] and items[0]["status"] == "failed" and "monthly budget is nearly used up" in items[0]["error"] and items[0]["cost_usd"] == 0
    assert items[0]["proxy"] is None
    assert job["status"] == "failed" and job["cost_usd"] == 0


def test_the_months_usage_is_asked_for_once_and_counted_up_with_what_the_service_spends(one_at_a_time, fake):
    client = one_at_a_time
    fake.items[WALMART] = [WALMART_ITEM] * 40
    fake.usage, fake.limit = 1.0, 1.0 + 1.0 + 0.231 + 0.1  # room for one full run and a little: the second must be refused on our own count
    job, items = run_job(client, "walmart", keywords=["a", "b"])
    assert fake.limit_calls == 1 and len(fake.runs) == 1
    assert sorted(i["status"] for i in items) == ["done", "failed"]
    assert any("monthly budget" in (i["error"] or "") for i in items)


def test_a_job_stops_starting_runs_once_it_has_spent_its_limit(one_at_a_time, fake, monkeypatch):
    client = one_at_a_time
    monkeypatch.setattr(settings, "apify_max_usd_per_job", 0.1)
    fake.items[WALMART] = [WALMART_ITEM] * 10  # 0.001 + 10 x 0.0046 = 0.047 a run
    job, items = run_job(client, "walmart", keywords=["a", "b", "c", "d"], max_rows=10)
    assert [i["status"] for i in items] == ["done", "done", "failed", "failed"] and len(fake.runs) == 2
    assert "spending limit of $0.10" in items[2]["error"]
    assert job["cost_usd"] == pytest.approx(0.094)
    assert fake.runs[0]["input"]["maxProductsPerSearch"] == 10 and fake.runs[0]["query"]["maxTotalChargeUsd"] == "0.0705"


def test_the_products_asked_for_are_capped_by_the_service(client, fake):
    run_job(client, "target", keywords=["a"], max_rows=1000)
    assert fake.runs[0]["input"]["maxItems"] == 100


def test_more_products_than_asked_for_are_cut_and_only_the_kept_ones_are_billed(client, fake):
    fake.items[TARGET] = [{**TARGET_ITEM, "tcin": str(n)} for n in range(30)]
    fake.ignore_limit = True  # an actor that returns more than it was told to
    job, items = run_job(client, "target", keywords=["a"], max_rows=5)
    assert [r["id"] for r in items[0]["rows"]] == ["0", "1", "2", "3", "4"]
    assert job["cost_usd"] == pytest.approx(0.01 + 5 * 0.00155)


# --- when Apify does not deliver ---------------------------------------------------------------------------------------------------------


def test_a_run_that_fails_is_one_failed_item_that_costs_only_its_start(client, fake):
    fake.run_status = "FAILED"
    job, items = run_job(client, "walmart", keywords=["candy"])
    assert items[0]["status"] == "failed" and "ended as failed" in items[0]["error"] and items[0]["cost_usd"] == pytest.approx(0.001)
    assert items[0]["proxy"] == "apify"  # it did go to Apify; a refused item (below) never did
    assert job["cost_usd"] == pytest.approx(0.001) and job["status"] == "failed"


def test_a_run_that_never_finishes_is_stopped(client, fake, monkeypatch):
    monkeypatch.setattr(settings, "apify_timeout_seconds", 0)
    monkeypatch.setattr(apify, "POLL_GRACE_SECONDS", 0)
    fake.run_status = "RUNNING"
    job, items = run_job(client, "walmart", keywords=["candy"])
    assert items[0]["status"] == "failed" and "took too long" in items[0]["error"]
    assert items[0]["cost_usd"] == pytest.approx(0.001)  # the start of a run that was stopped is still paid for
    assert len(fake.aborted) == 1 and fake.aborted[0].startswith("/actor-runs/1~") and fake.aborted[0].endswith("/abort")


def test_a_run_with_no_products_is_done_but_says_so(client, fake):
    fake.items[TARGET] = []
    job, items = run_job(client, "target", keywords=["zzzz"])
    assert items[0]["status"] == "done" and items[0]["rows"] == [] and items[0]["error"] == "Target returned no products for this."
    assert job["cost_usd"] == pytest.approx(0.01)


@pytest.mark.parametrize("code", [401, 402, 500])
def test_an_apify_error_is_a_failed_item_and_the_token_never_appears_anywhere(client, fake, code):
    fake.http_error = code
    job, items = run_job(client, "walmart", keywords=["candy"])
    assert items[0]["status"] == "failed" and items[0]["error"] == f"Apify answered {code}"
    everything = json.dumps([job, items]) + client.get(f"/v1/jobs/{job['id']}/results?format=csv", headers=HEAD).text
    assert APIFY_TOKEN not in everything


def test_apify_being_unreachable_is_one_failed_item(client, monkeypatch):
    monkeypatch.setattr(settings, "apify_base_url", "http://127.0.0.1:9")  # nothing listens there
    job, items = run_job(client, "walmart", keywords=["candy"])
    assert items[0]["status"] == "failed" and items[0]["error"] == "Apify could not be reached"


# --- the job's shape ---------------------------------------------------------------------------------------------------------------------


def test_a_paid_source_takes_no_selectors_and_a_job_without_a_source_still_needs_them(client):
    for extra in ({"selectors": {"a": "h1::text"}}, {"row_selector": ".item"}, {"url_template": "https://x.example/?q={keyword}"}):
        refused = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a"], "target": {"source": "walmart", **extra}})
        assert refused.status_code == 422 and "fixed set of columns" in refused.text
    assert client.post("/v1/jobs", headers=HEAD, json={"urls": ["https://x.example/"], "target": {}}).status_code == 422
    assert client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a"], "target": {"source": "ebay"}}).status_code == 422


def test_a_paid_job_needs_no_proxy_and_is_allowed_even_where_every_fetch_must_use_one(client, monkeypatch, fake):
    monkeypatch.setattr(settings, "require_proxy", True)
    fake.items[TARGET] = [TARGET_ITEM]
    created = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a"], "target": {"source": "target"}, "options": {"use_proxy": False}})
    assert created.status_code == 202
    plain = client.post("/v1/jobs", headers=HEAD, json={"keywords": ["a"], "target": {"url_template": "https://x.example/?q={keyword}", "selectors": {"a": "h1::text"}},
                                                         "options": {"use_proxy": False}})
    assert plain.status_code == 422 and "without a proxy" in plain.text  # a fetched job is still held to it


def test_a_file_of_keywords_or_addresses_runs_as_a_paid_job_without_an_address_template(client, fake):
    fake.items[WALMART] = [WALMART_ITEM]
    spec = json.dumps({"name": "from a file", "target": {"source": "walmart"}})
    done = client.post("/v1/jobs/upload", headers=HEAD, data={"spec": spec},
                       files={"file": ("k.csv", b"keyword\ncandy\ndog bed\n", "text/csv")})
    assert done.status_code == 202, done.text
    job = wait_for(client, done.json()["id"])
    assert job["counts"]["done"] == 2 and job["target"]["source"] == "walmart" and len(fake.runs) == 2


def test_the_csv_has_the_readable_columns_and_no_cost_or_token(client, fake):
    fake.items[WALMART] = [WALMART_ITEM]
    job, _ = run_job(client, "walmart", keywords=["candy"])
    text = client.get(f"/v1/jobs/{job['id']}/results?format=csv", headers=HEAD).text
    header = text.splitlines()[0].split(",")
    assert header[:4] == ["keyword", "url", "status", "error"] and header[4:6] == ["id", "name"] and "was_price" in header
    assert header.count("url") == 1 and header[-1] == "product_url"  # the address asked for and the product's link are different columns
    assert "cost" not in text.lower() and APIFY_TOKEN not in text


# --- the store ---------------------------------------------------------------------------------------------------------------------------


def test_a_database_made_before_paid_sources_gets_its_cost_column_and_keeps_its_jobs(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.executescript(
        """CREATE TABLE jobs (id TEXT PRIMARY KEY, name TEXT, status TEXT NOT NULL, spec TEXT NOT NULL, total INTEGER NOT NULL,
             created_at REAL NOT NULL, started_at REAL, finished_at REAL, error TEXT);
           CREATE TABLE items (id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE, ordinal INTEGER NOT NULL,
             keyword TEXT, url TEXT, status TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0, http_status INTEGER,
             proxy TEXT, error TEXT, rows TEXT, finished_at REAL);
           INSERT INTO jobs VALUES ('abc', 'old', 'completed', '{"target": {"selectors": {"a": "h1"}}, "options": {}}', 1, 1.0, 1.0, 2.0, NULL);
           INSERT INTO items (job_id, ordinal, keyword, status, rows) VALUES ('abc', 0, 'k', 'done', '[{"a": "x"}]');"""
    )
    db.commit()
    db.close()
    store = Store(path)
    assert store.get_job("abc")["cost_usd"] == 0
    assert store.results("abc", 10, 0)[0]["cost_usd"] == 0 and store.results("abc", 10, 0)[0]["rows"] == [{"a": "x"}]
    Store(path)  # opening it again must not try to add the column twice


def test_job_cost_adds_up_the_items_of_one_job_only():
    store = Store(":memory:")
    spec = {"target": {"source": "walmart"}, "options": {}}
    one = store.create_job("one", spec, [{"keyword": "a"}, {"keyword": "b"}])
    two = store.create_job("two", spec, [{"keyword": "c"}])
    for _ in range(3):
        claimed = store.claim_next()
        store.finish_item(claimed.id, claimed.job_id, ok=True, http_status=None, proxy="apify", error=None, rows=[], attempts=1, cost_usd=0.25)
    assert store.job_cost(one) == pytest.approx(0.5) and store.job_cost(two) == pytest.approx(0.25)
    assert store.get_job(one)["cost_usd"] == pytest.approx(0.5)
