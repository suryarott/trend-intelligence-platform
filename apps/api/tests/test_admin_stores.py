"""Admin -> Stores (app/routers/admin_stores.py, migration 0091): only platform admins; competitor domains clients type queue as pending;
an admin adds, approves, rejects, unblocks and allows the anti-bot proxy, every change audited; the engine role may write only its crawl
columns, so it can drop a store but never approve one."""

import json
import uuid

import asyncpg
import httpx
import pytest

from app.auth.session import issue_app_token
from app.routers.admin_stores import store_domain


@pytest.mark.parametrize("text, domain", [
    ("https://www.Allbirds.com/collections/men", "allbirds.com"),
    ("allbirds.com", "allbirds.com"),
    ("shop.gymshark.com/?ref=x", "shop.gymshark.com"),
    ("http://ikea.com#top", "ikea.com"),
    ("Allbirds", None),  # a plain name
    ("127.0.0.1", None),
    ("https://acme.com:8443/", None),
    ("https://user@acme.com/", None),
    ("", None),
    (None, None),
])
def test_store_domain(text, domain):
    assert store_domain(text) == domain


async def user(admin_conn, org, role):
    uid = await admin_conn.fetchval(
        "INSERT INTO users (organization_id, role_id, email) VALUES ($1, (SELECT id FROM roles WHERE name = $2), $3) RETURNING id",
        org, role, f"{uuid.uuid4().hex[:8]}@test.invalid")
    return uid, {"Authorization": f"Bearer {issue_app_token(uid, org, role)}"}


@pytest.fixture
async def web(asgi_app):
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        yield client


@pytest.fixture
async def admin(admin_conn, make_org):
    org = await make_org()
    uid, headers = await user(admin_conn, org, "platform_admin")
    yield uid, headers
    await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", uid)
    await admin_conn.execute("DELETE FROM collector_scrape_targets WHERE domain LIKE 'zz%'")


async def test_only_platform_admins_can_see_or_change_the_stores(web, admin_conn, make_org):
    _, client = await user(admin_conn, await make_org(), "client_admin")
    assert (await web.get("/admin/stores", headers=client)).status_code == 403
    assert (await web.post("/admin/stores", headers=client, json={"domain": "zzstore.com"})).status_code == 403
    assert (await web.patch(f"/admin/stores/{uuid.uuid4()}", headers=client, json={"status": "approved"})).status_code == 403
    assert await admin_conn.fetchval("SELECT count(*) FROM collector_scrape_targets WHERE domain = 'zzstore.com'") == 0


async def test_an_admin_adds_a_store_approved_once_per_domain_and_it_is_audited(web, admin_conn, admin):
    uid, headers = admin
    first = await web.post("/admin/stores", headers=headers, json={"domain": "https://www.ZZStore.com/shop"})
    assert first.status_code == 201
    body = first.json()
    assert (body["domain"], body["status"], body["source"], body["kind"], body["allow_stealth"]) == ("zzstore.com", "approved", "admin", "unknown", False)
    again = await web.post("/admin/stores", headers=headers, json={"domain": "zzstore.com"})
    assert again.json()["id"] == body["id"]
    assert await admin_conn.fetchval("SELECT count(*) FROM audit_logs WHERE actor_user_id = $1 AND action = 'store.add'", uid) == 2
    assert (await web.post("/admin/stores", headers=headers, json={"domain": "Allbirds"})).status_code == 422


async def test_a_clients_competitor_domains_queue_as_pending_and_plain_names_are_listed(web, admin_conn, admin, make_org, monkeypatch):
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)  # the profile save's graph rebuild
    _, headers = admin
    org = await make_org()
    await admin_conn.execute("INSERT INTO business_profiles (organization_id) VALUES ($1) ON CONFLICT DO NOTHING", org)
    _, client = await user(admin_conn, org, "client_admin")
    saved = await web.put(f"/business-profiles/{org}", headers=client, json={"competitors": ["https://www.zzrival.com/", "ZZ Plain Rival", "zzrival.com"]})
    assert saved.status_code == 200
    row = await admin_conn.fetchrow("SELECT status, source FROM collector_scrape_targets WHERE domain = 'zzrival.com'")
    assert (row["status"], row["source"]) == ("pending", "client")
    listed = (await web.get("/admin/stores", headers=headers, params={"status": "pending"})).json()
    assert "zzrival.com" in [s["domain"] for s in listed["stores"]] and "ZZ Plain Rival" in listed["competitor_names"]

    # An admin's decision is not undone by a client saving the same domain again.
    await admin_conn.execute("UPDATE collector_scrape_targets SET status = 'rejected' WHERE domain = 'zzrival.com'")
    await web.put(f"/business-profiles/{org}", headers=client, json={"competitors": ["zzrival.com"]})
    assert await admin_conn.fetchval("SELECT status FROM collector_scrape_targets WHERE domain = 'zzrival.com'") == "rejected"
    await admin_conn.execute("DELETE FROM business_profiles WHERE organization_id = $1", org)  # make_org's teardown deletes the org


async def test_an_admin_approves_sets_a_pattern_allows_stealth_and_unblocks_with_each_change_audited(web, admin_conn, admin):
    uid, headers = admin
    store_id = await admin_conn.fetchval(
        "INSERT INTO collector_scrape_targets (domain, source, status, consecutive_failures, last_error, blocked_at) "
        "VALUES ('zzblocked.com', 'client', 'pending', 3, 'blocked', now()) RETURNING id")
    ok = await web.patch(f"/admin/stores/{store_id}", headers=headers, json={"status": "approved", "allow_stealth": True, "use_llm": True,
                                                                             "product_url_pattern": r"/p/\d+", "locale_path": " /us/en/ "})
    assert ok.status_code == 200
    body = ok.json()
    assert (body["status"], body["allow_stealth"], body["use_llm"], body["product_url_pattern"], body["locale_path"]) == ("approved", True, True, r"/p/\d+", "/us/en/")
    assert body["blocked_at"] is not None  # approving is not unblocking
    unblocked = (await web.patch(f"/admin/stores/{store_id}", headers=headers, json={"unblock": True})).json()
    assert (unblocked["blocked_at"], unblocked["consecutive_failures"], unblocked["last_error"]) == (None, 0, None)
    actions = await admin_conn.fetch("SELECT action FROM audit_logs WHERE actor_user_id = $1 ORDER BY created_at", uid)
    assert [a["action"] for a in actions] == ["store.approved", "store.unblock"]
    assert (await web.patch(f"/admin/stores/{store_id}", headers=headers, json={"product_url_pattern": "(unclosed"})).status_code == 422
    assert (await web.patch(f"/admin/stores/{store_id}", headers=headers, json={})).status_code == 422


async def test_the_engine_role_writes_only_its_crawl_columns_and_snapshots_are_insert_only(admin_conn, admin):
    await admin_conn.execute("INSERT INTO collector_scrape_targets (domain, source, status) VALUES ('zzengine.com', 'admin', 'pending')")
    async with admin_conn.transaction():
        await admin_conn.execute("SET LOCAL ROLE app_ingestion")
        await admin_conn.execute("UPDATE collector_scrape_targets SET blocked_at = now(), consecutive_failures = 3 WHERE domain = 'zzengine.com'")
    for statement in ("UPDATE collector_scrape_targets SET status = 'approved' WHERE domain = 'zzengine.com'",
                      "UPDATE collector_scrape_targets SET allow_stealth = true WHERE domain = 'zzengine.com'",
                      "UPDATE collector_scrape_targets SET use_llm = true WHERE domain = 'zzengine.com'",
                      "INSERT INTO collector_scrape_targets (domain, source) VALUES ('zzsneaky.com', 'admin')",
                      "UPDATE competitor_product_snapshots SET price = 0 WHERE false",
                      "DELETE FROM competitor_product_snapshots WHERE false"):
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            async with admin_conn.transaction():
                await admin_conn.execute("SET LOCAL ROLE app_ingestion")
                await admin_conn.execute(statement)
    row = await admin_conn.fetchrow("SELECT status, allow_stealth, blocked_at FROM collector_scrape_targets WHERE domain = 'zzengine.com'")
    assert (row["status"], row["allow_stealth"]) == ("pending", False) and row["blocked_at"] is not None


async def test_the_month_summary_counts_each_store_day_once_and_the_days_the_month_budget_stopped(web, admin_conn, admin):
    from datetime import date, timedelta

    _, headers = admin
    before = (await web.get("/admin/stores", headers=headers)).json()
    today, old = date.today().isoformat(), (date.today() - timedelta(days=40)).isoformat()
    store = lambda credits, stopped: {"domains": {"zzcredits.com": {"credits": credits}}, "credits_used": credits, "stopped": stopped}  # noqa: E731
    ids = []
    # The loader re-reads a day on each run: the second record of today replaces the first, it does not add to it.
    for days_ago, result in ((0, {"stores": {today: store(40, None)}}), (0, {"stores": {today: store(47, "month budget")}}),
                             (40, {"stores": {old: store(500, "month budget")}}), (0, {"days": {}})):
        ids.append(await admin_conn.fetchval(
            "INSERT INTO job_runs (job_name, status, started_at, result_json) VALUES ('collect_scrape_feed', 'ok', now() - make_interval(days => $1), $2::jsonb) RETURNING id",
            days_ago, json.dumps(result)))
    try:
        after = (await web.get("/admin/stores", headers=headers)).json()
        assert after["credits_this_month"] - before["credits_this_month"] == 47
        assert after["budget_stops"]["this_month"] - before["budget_stops"]["this_month"] == 1
        assert after["credits_30d"] - before["credits_30d"] == 47
    finally:
        await admin_conn.execute("DELETE FROM job_runs WHERE id = ANY($1)", ids)


async def test_a_domain_must_be_lower_case_without_a_path(admin_conn, admin):
    for bad in ("ZZUpper.com", "zzpath.com/x", "zzuser@acme.com"):
        with pytest.raises(asyncpg.CheckViolationError):
            await admin_conn.execute("INSERT INTO collector_scrape_targets (domain, source) VALUES ($1, 'admin')", bad)
