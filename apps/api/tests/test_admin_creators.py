"""Admin -> Creators (app/routers/admin_creators.py): only platform admins; an admin adds a creator by profile address or handle
(approved at once, one row per account), approves or rejects discovered ones, and every change is audited."""

import uuid

import httpx
import pytest

from app.auth.session import issue_app_token
from app.routers.admin_creators import parse_handle


@pytest.mark.parametrize("platform, profile, handle", [
    ("TikTok", "https://www.tiktok.com/@SimplySalFinds", "simplysalfinds"),
    ("TikTok", "@sam.shan.shops", "sam.shan.shops"),
    ("TikTok", "tobesfinds", "tobesfinds"),
    ("TikTok", "https://www.tiktok.com/@x?lang=en", None),  # one letter: not a TikTok handle
    ("Instagram", "https://www.instagram.com/teresalaucar/", "teresalaucar"),
    ("Instagram", "best_home_gadgets", "best_home_gadgets"),
    ("Instagram", "https://evil.example/teresalaucar", None),
    ("YouTube", "https://www.youtube.com/@SheaWhitney", "sheawhitney"),
    ("YouTube", "@KellyStrack", "kellystrack"),
    ("YouTube", "https://www.youtube.com/channel/UCabc123", None),  # channel ids are case-sensitive: @handles only
    ("YouTube", "SheaWhitney", None),
    ("TikTok", "has spaces", None),
])
def test_parse_handle(platform, profile, handle):
    assert parse_handle(platform, profile) == handle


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
    await admin_conn.execute("DELETE FROM tracked_creators WHERE handle LIKE 'zz%'")


async def test_only_platform_admins_can_see_or_change_the_creators(web, admin_conn, make_org):
    _, client = await user(admin_conn, await make_org(), "client_admin")
    assert (await web.get("/admin/creators", headers=client)).status_code == 403
    assert (await web.post("/admin/creators", headers=client, json={"platform": "TikTok", "profile": "zzabc"})).status_code == 403
    assert (await web.patch(f"/admin/creators/{uuid.uuid4()}", headers=client, json={"status": "approved"})).status_code == 403
    assert (await admin_conn.fetchval("SELECT count(*) FROM tracked_creators WHERE handle = 'zzabc'")) == 0


async def test_an_admin_adds_a_creator_approved_once_per_account_and_it_is_audited(web, admin_conn, admin):
    uid, headers = admin
    first = await web.post("/admin/creators", headers=headers, json={"platform": "Instagram", "profile": "https://www.instagram.com/ZZTeresa/", "name": "Teresa"})
    assert first.status_code == 201
    body = first.json()
    assert (body["handle"], body["name"], body["status"], body["source"], body["profile_url"]) == (
        "zzteresa", "Teresa", "approved", "admin", "https://www.instagram.com/zzteresa/")
    again = await web.post("/admin/creators", headers=headers, json={"platform": "Instagram", "profile": "@zzteresa"})
    assert again.status_code == 201 and again.json()["id"] == body["id"]  # the same account: no second row
    assert await admin_conn.fetchval("SELECT count(*) FROM tracked_creators WHERE handle = 'zzteresa'") == 1
    assert await admin_conn.fetchval("SELECT count(*) FROM audit_logs WHERE actor_user_id = $1 AND action = 'creator.add'", uid) == 2
    bad = await web.post("/admin/creators", headers=headers, json={"platform": "YouTube", "profile": "https://www.youtube.com/channel/UC1"})
    assert bad.status_code == 422 and "@channel" in bad.json()["detail"]
    assert (await web.post("/admin/creators", headers=headers, json={"platform": "Pinterest", "profile": "zzpin"})).status_code == 422


async def test_discovered_creators_are_approved_or_rejected_and_the_list_filters_and_counts(web, admin_conn, admin):
    uid, headers = admin
    found = await admin_conn.fetchval(
        "INSERT INTO tracked_creators (platform, handle, name, followers, profile_url, selling_signals, source) "
        "VALUES ('TikTok', 'zzfound', 'Found', 500000, 'https://www.tiktok.com/@zzfound', '{\"shopping words in bio\"}', 'discovery') RETURNING id")
    listed = (await web.get("/admin/creators?status=pending&platform=TikTok", headers=headers)).json()
    row = next(c for c in listed["creators"] if c["handle"] == "zzfound")
    assert row["status"] == "pending" and row["selling_signals"] == ["shopping words in bio"] and listed["counts"]["pending"] >= 1
    approved = await web.patch(f"/admin/creators/{found}", headers=headers, json={"status": "approved"})
    assert approved.status_code == 200 and approved.json()["status"] == "approved"
    assert not any(c["handle"] == "zzfound" for c in (await web.get("/admin/creators?status=pending", headers=headers)).json()["creators"])
    rejected = await web.patch(f"/admin/creators/{found}", headers=headers, json={"status": "rejected"})
    assert rejected.json()["status"] == "rejected"
    actions = {r["action"] for r in await admin_conn.fetch("SELECT action FROM audit_logs WHERE actor_user_id = $1", uid)}
    assert {"creator.approved", "creator.rejected"} <= actions
    assert (await web.patch(f"/admin/creators/{uuid.uuid4()}", headers=headers, json={"status": "approved"})).status_code == 404
    assert (await web.patch("/admin/creators/not-a-uuid", headers=headers, json={"status": "approved"})).status_code == 422
    assert (await web.patch(f"/admin/creators/{found}", headers=headers, json={"status": "deleted"})).status_code == 422


async def test_adding_an_account_discovery_already_found_approves_it_instead_of_a_second_row(web, admin_conn, admin):
    _, headers = admin
    await admin_conn.execute(
        "INSERT INTO tracked_creators (platform, handle, name, profile_url, source, status) VALUES ('TikTok', 'zzpend', 'Pend', 'https://www.tiktok.com/@zzpend', 'discovery', 'rejected')")
    added = await web.post("/admin/creators", headers=headers, json={"platform": "TikTok", "profile": "https://www.tiktok.com/@ZZPend"})
    assert added.status_code == 201 and (added.json()["status"], added.json()["source"]) == ("approved", "discovery")
    assert await admin_conn.fetchval("SELECT count(*) FROM tracked_creators WHERE handle = 'zzpend'") == 1


def test_the_india_youtube_list_loads_every_channel_as_a_valid_handle():
    """scripts/india_youtube_creators.json (approved 2026-10-27) parses with the same rule Admin -> Creators uses, with no repeats."""
    from pathlib import Path

    from scripts.seed_creators import load

    rows = load(Path(__file__).resolve().parents[1] / "scripts" / "india_youtube_creators.json")
    handles = [r["handle"] for r in rows]
    assert len(rows) == 26 and len(set(handles)) == 26
    assert all(r["platform"] == "YouTube" and r["profile_url"] == f"https://www.youtube.com/@{r['handle']}" for r in rows)
    assert rows[0]["selling_signals"] == ["wholesale / reseller channel", "Kurtis and ethnic wear"]


SELLING_LISTS = ["selling_creators_us_youtube.json", "selling_creators_in_youtube.json",
                 "selling_creators_us_instagram.json", "selling_creators_in_instagram.json"]


@pytest.mark.parametrize("name", SELLING_LISTS)
def test_each_selling_creator_list_loads_with_its_own_evidence(name):
    """The selling-creator lists (2026-12-12): valid handles, no repeats, and each creator's stored signals are the evidence found on its
    own profile, not the wholesale label of the 2026-10 India list."""
    import json
    from pathlib import Path

    from scripts.seed_creators import load

    path = Path(__file__).resolve().parents[1] / "scripts" / name
    doc = json.loads(path.read_text(encoding="utf-8"))
    rows = load(path)
    handles = [r["handle"] for r in rows]
    assert 1 <= len(rows) <= 50 and len(set(handles)) == len(rows)
    for row, creator in zip(rows, doc["creators"]):
        assert row["platform"] == doc["platform"] and row["selling_signals"] == creator["signals"] and creator["signals"]
        assert row["followers"] == creator["followers"]
