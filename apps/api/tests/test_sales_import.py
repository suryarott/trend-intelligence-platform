"""Sales exports as shops and spreadsheets really write them: other header wording, other date formats, semicolons,
Windows encoding, and the new Returns and Promo columns the forecast reads."""

from datetime import date

import pytest

from app.sales_fields import canonical_header, detect_day_first, parse_promo, parse_sale_date, parse_units
from app.tasks import sales as sales_task


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)


async def upload(admin_conn, org_id, csv_text):
    upload_id = await admin_conn.fetchval(
        "INSERT INTO sales_uploads (organization_id, filename, status) VALUES ($1, 's.csv', 'pending') RETURNING id", org_id)
    await sales_task._parse_sales_csv(str(upload_id), str(org_id), csv_text)
    return await admin_conn.fetchrow("SELECT * FROM sales_uploads WHERE id = $1", upload_id)


def test_header_wording():
    assert [canonical_header(h) for h in ("Order Date", "SKU", "Quantity", "Net Sales", "Channel", "Returns", "Promotion", "Units Sold")] == [
        "date", "sku", "units_sold", "revenue", "sales_channel", "returned_units", "promo", "units_sold"]
    assert canonical_header("Something Else") == "something_else"


@pytest.mark.parametrize("raw,day_first,expected", [
    ("2026-10-05", False, date(2026, 10, 5)),
    ("2026-10-05T14:30:00Z", False, date(2026, 10, 5)),
    ("2026-10-05 14:30:00", False, date(2026, 10, 5)),
    ("10/5/2026", False, date(2026, 10, 5)),  # US: month first
    ("10/5/2026", True, date(2026, 5, 10)),  # a day-first file
    ("10/5/2026 2:30 PM", False, date(2026, 10, 5)),
    ("5-Oct-2026", False, date(2026, 10, 5)),
    ("Oct 5, 2026", False, date(2026, 10, 5)),
    ("5th October 2026", False, date(2026, 10, 5)),
    ("10/05/26", False, date(2026, 10, 5)),
    ("31/12/2026", True, date(2026, 12, 31)),
    ("not a date", False, None), ("", False, None), ("2026-13-45", False, None),
])
def test_dates(raw, day_first, expected):
    assert parse_sale_date(raw, day_first) == expected


def test_a_file_proves_it_is_day_first_only_when_it_shows_it():
    assert detect_day_first(["13/05/2026", "01/06/2026"]) is True
    assert detect_day_first(["05/13/2026", "06/01/2026"]) is False  # month-first (a second number above 12)
    assert detect_day_first(["05/06/2026", "01/02/2026"]) is False  # cannot tell: the US default
    assert detect_day_first(["2026-10-05"]) is False


def test_units_and_promo_cells():
    assert (parse_units("12"), parse_units("1,200"), parse_units("12.0"), parse_units("0")) == (12, 1200, 12, 0)
    assert parse_units("10,000,000") == 10_000_000
    assert (parse_units("1,00,000"), parse_units("12,34,567"), parse_units("1,200.0")) == (100_000, 1_234_567, 1200)  # Indian grouping
    for bad in ("-3", "2.5", "abc", "", "10000001", "1e12", "1,2,3", "12,34,5", "1,2345", "1.2.3,0"):  # groups of three digits  # past UNITS_MAX the Integer column failed the whole upload
        with pytest.raises(ValueError):
            parse_units(bad)
    assert [parse_promo(x) for x in ("", "0", "No", "false", None, "Black Friday", "yes", "1", "TRUE")] == [
        None, None, None, None, None, "Black Friday", "yes", "yes", "yes"]


async def test_an_export_with_its_own_wording_and_us_dates_imports(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id,
            "Order Date,Item Code,Quantity,Net Sales,Channel\n10/5/2026,CB-1,3,195.00,Shopify\n10/6/2026,CB-1,2,130.00,Shopify\n10/6/2026,BR-1,1,55.00,Amazon\n")
        assert result["status"] == "completed" and result["success_count"] == 3 and result["error_count"] == 0, result["errors"]
        rows = await admin_conn.fetch("SELECT sku, sale_date, units_sold, revenue FROM sales_history WHERE organization_id = $1 ORDER BY sale_date, sku", org_id)
        assert [(r["sku"], r["sale_date"], r["units_sold"]) for r in rows] == [("CB-1", date(2026, 10, 5), 3), ("BR-1", date(2026, 10, 6), 1), ("CB-1", date(2026, 10, 6), 2)]
    finally:
        await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM sales_uploads WHERE organization_id = $1", org_id)


async def test_a_day_first_semicolon_file_is_read_as_day_first(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id, "Datum;SKU;Units;Revenue\n13/05/2026;A-1;4;40,50\n02/06/2026;A-1;1;10,00\n")
        assert result["status"] == "failed"  # "Datum" is not a header we know: the message says what to rename
        assert "date" in result["errors"].lower() and "Datum" in result["errors"]
        result = await upload(admin_conn, org_id, "Date;SKU;Units;Revenue\n13/05/2026;A-1;4;40,50\n02/06/2026;A-1;1;10,00\n")
        assert result["status"] == "completed" and result["success_count"] == 2, result["errors"]
        rows = await admin_conn.fetch("SELECT sale_date, units_sold, revenue FROM sales_history WHERE organization_id = $1 ORDER BY sale_date", org_id)
        assert [(r["sale_date"], r["units_sold"], float(r["revenue"])) for r in rows] == [(date(2026, 5, 13), 4, 40.5), (date(2026, 6, 2), 1, 10.0)]
    finally:
        await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM sales_uploads WHERE organization_id = $1", org_id)


@pytest.mark.parametrize("market, expected", [("IN", [date(2026, 10, 5), date(2026, 11, 5)]), ("US", [date(2026, 5, 10), date(2026, 5, 11)])])
async def test_a_file_that_cannot_show_its_date_order_is_read_the_markets_way(admin_conn, make_org, monkeypatch, market, expected):
    """05/10/2026 is 5 October to an Indian seller and May 10 to an American one. Every day in this file is 12 or under,
    so only the market can say which; India used to get the US reading, with day and month swapped."""
    from app.config import settings

    monkeypatch.setattr(settings, "market", market)
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id, "Date,SKU,Units\n05/10/2026,K-1,3\n05/11/2026,K-1,2\n")
        assert result["status"] == "completed" and result["success_count"] == 2, result["errors"]
        rows = await admin_conn.fetch("SELECT sale_date FROM sales_history WHERE organization_id = $1 ORDER BY sale_date", org_id)
        assert [r["sale_date"] for r in rows] == expected
    finally:
        await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM sales_uploads WHERE organization_id = $1", org_id)


async def test_returns_and_promotions_are_stored_and_summed_per_day(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id,
            "date,sku,units_sold,returns,promo\n"
            "2026-10-05,A-1,10,2,Black Friday\n2026-10-05,A-1,5,1,\n"  # two orders the same day: summed
            "2026-10-06,A-1,7,,no\n2026-10-07,A-1,4,x,\n")  # a bad returns cell is a warning, the row still counts
        assert result["status"] == "completed" and result["success_count"] == 4 and result["error_count"] == 0
        assert "returns" in (result["errors"] or "") and "not a" in result["errors"]
        rows = {r["sale_date"]: r for r in await admin_conn.fetch("SELECT sale_date, units_sold, returned_units, promo FROM sales_history WHERE organization_id = $1", org_id)}
        day1, day2, day3 = rows[date(2026, 10, 5)], rows[date(2026, 10, 6)], rows[date(2026, 10, 7)]
        assert (day1["units_sold"], day1["returned_units"], day1["promo"]) == (15, 3, "Black Friday")
        assert (day2["units_sold"], day2["returned_units"], day2["promo"]) == (7, None, None)
        assert (day3["units_sold"], day3["returned_units"]) == (4, None)

        # Re-uploading the same days replaces them, returns and promo included.
        await upload(admin_conn, org_id, "date,sku,units_sold,returns,promo\n2026-10-05,A-1,12,0,\n")
        again = await admin_conn.fetchrow("SELECT units_sold, returned_units, promo FROM sales_history WHERE organization_id = $1 AND sale_date = '2026-10-05'", org_id)
        assert (again["units_sold"], again["returned_units"], again["promo"]) == (12, 0, None)
    finally:
        await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM sales_uploads WHERE organization_id = $1", org_id)


async def test_a_row_with_a_bad_date_or_units_is_rejected_on_its_own_and_says_why(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id, "date,sku,units_sold\n2026-10-05,A-1,3\nyesterday,A-1,3\n2026-10-06,A-1,-4\n2026-10-07,,2\n"
                                                  "2099-01-01,A-1,5\n2026-10-08,A-1,99999999999\n")
        assert result["success_count"] == 1 and result["error_count"] == 5
        errors = result["errors"]
        assert "yesterday" in errors and "-4" in errors and "missing sku" in errors
        assert "in the future" in errors and "too large" in errors
    finally:
        await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
        await admin_conn.execute("DELETE FROM sales_uploads WHERE organization_id = $1", org_id)
