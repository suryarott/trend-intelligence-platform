"""Admin -> Market data (app/market_uploads.py, app/routers/admin_market_data.py, migration 0094): the universal listing-snapshot CSV is checked row by
row, good rows are stored once per capture, bad rows are reported by line, and only platform admins can upload."""

import uuid
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest

from app.auth.session import issue_app_token
from app.market_uploads import MAX_ERRORS, REQUIRED, TEMPLATE, MissingColumns, parse_listings

TODAY = date(2026, 10, 27)
HEAD = "marketplace,country,captured_on,page_type,query,rank,product_id,title,price,currency,url,city,mrp,rating,rating_count,in_stock,badges"


def line(**over):
    base = {"marketplace": "Meesho", "country": "in", "captured_on": "2026-10-27", "page_type": "search", "query": "  kurti   for women ", "rank": "1",
            "product_id": "4f8kq2", "title": "Rayon Printed Kurti", "price": "₹1,289", "currency": "inr", "url": "https://www.meesho.com/k/p/4f8kq2",
            "city": "", "mrp": "999", "rating": "4.1", "rating_count": "12,450", "in_stock": "Yes", "badges": "Free Delivery; Bestseller"}
    base.update(over)
    return ",".join(f'"{base[c]}"' for c in HEAD.split(","))


def test_a_good_row_is_cleaned_into_the_stored_shape():
    (row,), report = parse_listings(HEAD + "\n" + line(), TODAY)
    assert (row["marketplace"], row["country"], row["query"], row["currency"]) == ("meesho", "IN", "kurti for women", "INR")
    assert (row["price"], row["mrp"], row["rating"], row["rating_count"], row["in_stock"]) == (Decimal("1289.00"), Decimal("999.00"), Decimal("4.1"), 12450, True)
    assert row["badges"] == ["Free Delivery", "Bestseller"] and row["source"] == "upload" and row["city"] == ""
    assert report == {"read": 1, "rejected": 0, "duplicates": 0, "errors": []}


@pytest.mark.parametrize("over, words", [
    ({"country": "GB"}, "country must be one of"),
    ({"captured_on": "27/10/2026"}, "captured_on must be a date"),
    ({"captured_on": "2026-11-30"}, "in the future"),
    ({"page_type": "home"}, "page_type must be one of"),
    ({"rank": "0"}, "rank must be 1 or more"),
    ({"price": "free"}, "not a number"),
    ({"price": ""}, "price is empty"),
    ({"currency": "Rupees"}, "3-letter code"),
    ({"rating": "9"}, "rating must be 0 to 5"),
    ({"in_stock": "maybe"}, "in_stock must be yes or no"),
    ({"url": "meesho.com/p/1"}, "not an http(s) link"),
    ({"marketplace": "Meesho India!"}, "marketplace must be"),
    ({"title": ""}, "product_id and title are required"),
])
def test_a_bad_row_is_reported_by_line_and_the_good_rows_are_kept(over, words):
    rows, report = parse_listings("\n".join([HEAD, line(rank="1"), line(**{"rank": "2", "product_id": "x2", **over})]), TODAY)
    assert len(rows) == 1 and report["rejected"] == 1
    assert report["errors"][0]["line"] == 3 and words in report["errors"][0]["message"]


def test_a_file_without_a_required_column_is_refused_whole_and_repeats_count_once():
    with pytest.raises(MissingColumns, match="price"):
        parse_listings(HEAD.replace(",price", "") + "\n", TODAY)
    rows, report = parse_listings("\n".join([HEAD, line(), line(rank="5")]), TODAY)  # the same product on the same capture twice
    assert len(rows) == 1 and report["duplicates"] == 1


def test_errors_listed_are_capped_but_every_bad_row_is_counted():
    body = "\n".join([HEAD] + [line(product_id=f"p{i}", price="?") for i in range(MAX_ERRORS + 7)])
    rows, report = parse_listings(body, TODAY)
    assert rows == [] and report["rejected"] == MAX_ERRORS + 7 and len(report["errors"]) == MAX_ERRORS


def test_the_template_has_every_required_column_and_its_example_row_passes():
    assert all(c in TEMPLATE.splitlines()[0].split(",") for c in REQUIRED)
    rows, report = parse_listings(TEMPLATE, TODAY)
    assert len(rows) == 1 and report["rejected"] == 0


# --- over HTTP, with the database -------------------------------------------------------------------------------------------------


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
    uid, headers = await user(admin_conn, await make_org(), "platform_admin")
    yield uid, headers
    await admin_conn.execute("DELETE FROM audit_logs WHERE actor_user_id = $1", uid)
    await admin_conn.execute("DELETE FROM marketplace_listing_snapshots WHERE marketplace LIKE 'zz%'")


def capture(day: date, rows: int, market: str = "zzmeesho", bad: int = 0) -> bytes:
    lines = [HEAD] + [line(marketplace=market, captured_on=day.isoformat(), rank=str(i + 1), product_id=f"p{i}") for i in range(rows)]
    lines += [line(marketplace=market, captured_on=day.isoformat(), product_id=f"bad{i}", price="n/a") for i in range(bad)]
    return "\n".join(lines).encode("utf-8")


async def test_only_platform_admins_can_upload_or_read(web, admin_conn, make_org):
    _, client = await user(admin_conn, await make_org(), "client_admin")
    files = {"file": ("week.csv", capture(date.today(), 2), "text/csv")}
    assert (await web.post("/admin/market-data/listings", headers=client, files=files)).status_code == 403
    assert (await web.get("/admin/market-data", headers=client)).status_code == 403
    assert (await web.get("/admin/market-data/template.csv", headers=client)).status_code == 403


async def test_an_upload_stores_good_rows_once_reports_bad_ones_and_is_audited(web, admin_conn, admin):
    uid, headers = admin
    today = date.today()
    first = await web.post("/admin/market-data/listings", headers=headers, files={"file": ("week.csv", capture(today, 3, bad=2), "text/csv")})
    assert first.status_code == 200
    body = first.json()
    assert (body["read"], body["inserted"], body["rejected"], body["already_stored"]) == (5, 3, 2, 0)
    assert body["errors"][0]["line"] == 5 and body["captures"] == [{"marketplace": "zzmeesho", "country": "IN", "captured_on": today.isoformat(), "rows": 3}]
    again = (await web.post("/admin/market-data/listings", headers=headers, files={"file": ("week.csv", capture(today, 3), "text/csv")})).json()
    assert (again["inserted"], again["already_stored"]) == (0, 3)  # the same capture uploaded twice adds nothing
    assert await admin_conn.fetchval("SELECT count(*) FROM marketplace_listing_snapshots WHERE marketplace = 'zzmeesho'") == 3
    assert await admin_conn.fetchval("SELECT count(*) FROM audit_logs WHERE actor_user_id = $1 AND action = 'market_data.upload'", uid) == 2
    summary = [s for s in (await web.get("/admin/market-data", headers=headers)).json() if s["marketplace"] == "zzmeesho"]
    assert summary == [{"marketplace": "zzmeesho", "country": "IN", "source": "upload", "captured_on": today.isoformat(), "queries": 1, "rows": 3}]


async def test_a_wrong_file_is_refused_with_a_reason(web, admin):
    _, headers = admin
    assert (await web.post("/admin/market-data/listings", headers=headers, files={"file": ("week.xlsx", b"x", "application/octet-stream")})).status_code == 400
    missing = await web.post("/admin/market-data/listings", headers=headers, files={"file": ("week.csv", b"marketplace,country\nzz,IN\n", "text/csv")})
    assert missing.status_code == 422 and "missing required columns" in missing.json()["detail"]
    template = await web.get("/admin/market-data/template.csv", headers=headers)
    assert template.status_code == 200 and template.text.startswith("marketplace,country,captured_on")
