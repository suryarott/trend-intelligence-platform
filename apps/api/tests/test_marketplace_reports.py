"""Amazon.in All Orders and Flipkart Sales Report files imported as the seller downloads them (app/marketplace_reports.py).

Headers follow the sources in that module's docstring; the cells marked GUESS there (a Flipkart SKU column, negative
return quantities) are exercised here so the behaviour is pinned until a real file confirms or corrects them."""

from datetime import date

import pytest

from app.marketplace_reports import (
    AMAZON_ALL_ORDERS,
    FLIPKART_SALES_REPORT,
    RETURN,
    SALE,
    detect_marketplace_report,
    sign_free,
)
from app.tasks import sales as sales_task

AMAZON_HEADER = (
    "amazon-order-id\tmerchant-order-id\tpurchase-date\tlast-updated-date\torder-status\tfulfillment-channel\t"
    "sales-channel\torder-channel\tship-service-level\tproduct-name\tsku\tasin\titem-status\tquantity\tcurrency\t"
    "item-price\titem-tax\tshipping-price\tshipping-tax\tgift-wrap-price\tgift-wrap-tax\titem-promotion-discount\t"
    "ship-promotion-discount\tship-city\tship-state\tship-postal-code\tship-country\tpromotion-ids\t"
    "is-business-order\tpurchase-order-number\tprice-designation"
)
FLIPKART_HEADER = (
    "Seller GSTIN,Order ID,Order Item ID,Product Title/Description,FSN,SKU,HSN Code,Event Type,Event Sub Type,"
    "Order Type,Fulfilment Type,Order Date,Order Approval Date,Item Quantity,Price before discount,Total Discount,"
    "Price after discount (Price before discount-Total discount),Shipping Charges,"
    "Final Invoice Amount (Price after discount+Shipping Charges),Buyer Invoice Date"
)


def amazon_row(order_id, purchase_date, status, sku, qty, price, discount="", item_status="Shipped", promo=""):
    cells = {"amazon-order-id": order_id, "purchase-date": purchase_date, "order-status": status, "sku": sku,
             "item-status": item_status, "quantity": qty, "item-price": price, "item-promotion-discount": discount,
             "sales-channel": "Amazon.in", "currency": "INR", "promotion-ids": promo}
    return "\t".join(cells.get(h, "") for h in AMAZON_HEADER.split("\t"))


def flipkart_row(item_id, event, order_date, sku, qty, price_after="", discount=""):
    cells = {"Order Item ID": item_id, "Event Type": event, "Order Date": order_date, "SKU": sku,
             "Item Quantity": qty, "Total Discount": discount, "FSN": "FSN123",
             "Price after discount (Price before discount-Total discount)": price_after,
             "Buyer Invoice Date": "2026-11-15"}
    return ",".join(f'"{cells.get(h, "")}"' for h in FLIPKART_HEADER.split(","))  # quoted, as Excel saves "2,598.00"


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)


async def upload(admin_conn, org_id, csv_text):
    upload_id = await admin_conn.fetchval(
        "INSERT INTO sales_uploads (organization_id, filename, status) VALUES ($1, 'r.txt', 'pending') RETURNING id", org_id)
    await sales_task._parse_sales_csv(str(upload_id), str(org_id), csv_text)
    return await admin_conn.fetchrow("SELECT * FROM sales_uploads WHERE id = $1", upload_id)


async def cleanup(admin_conn, org_id):
    await admin_conn.execute("DELETE FROM sales_history WHERE organization_id = $1", org_id)
    await admin_conn.execute("DELETE FROM sales_uploads WHERE organization_id = $1", org_id)


def test_reports_are_recognised_by_their_header_row_only():
    assert detect_marketplace_report(AMAZON_HEADER.split("\t")) is AMAZON_ALL_ORDERS
    assert detect_marketplace_report(FLIPKART_HEADER.split(",")) is FLIPKART_SALES_REPORT
    assert detect_marketplace_report(["Date", "SKU", "Units Sold", "Order ID"]) is None  # a plain sales file


def test_only_the_preset_columns_are_read():
    assert FLIPKART_SALES_REPORT.field_for("Price after discount (Price before discount-Total discount)") == "revenue"
    assert FLIPKART_SALES_REPORT.field_for("Buyer Invoice Date") is None  # the alias table would read it as a date
    assert FLIPKART_SALES_REPORT.field_for("FSN") is None
    assert AMAZON_ALL_ORDERS.field_for("purchase-date") == "date"
    assert AMAZON_ALL_ORDERS.field_for("ship-city") is None


def test_sign_free_drops_the_sign_the_event_carries():
    assert [sign_free(x) for x in ("2", "-2", "(2)", " -1,299.00 ", "")] == ["2", "2", "2", "1,299.00", ""]


@pytest.mark.parametrize("event,family,sign", [
    ("Sale", SALE, 1), ("Cancellation", SALE, -1), ("Return", RETURN, 1), ("Return Cancellation", RETURN, -1),
])
def test_flipkart_events(event, family, sign):
    line = FLIPKART_SALES_REPORT.classify({"line_id": "OI-1", "event": event})
    assert (line.line_id, line.family, line.sign) == (f"OI-1:{family}", family, sign)


def test_an_unknown_flipkart_event_fails_loudly():
    with pytest.raises(ValueError, match="Event Type 'Adjustment'"):
        FLIPKART_SALES_REPORT.classify({"line_id": "OI-1", "event": "Adjustment"})


def test_a_cancelled_amazon_line_adds_no_units():
    shipped = AMAZON_ALL_ORDERS.classify({"line_id": "402-1", "sku": "A-1", "order_status": "Shipped"})
    cancelled = AMAZON_ALL_ORDERS.classify({"line_id": "402-1", "sku": "A-1", "order_status": "Shipped",
                                            "item_status": "Cancelled"})
    assert (shipped.line_id, shipped.sign, cancelled.sign) == ("402-1:A-1", 1, 0)


async def test_an_amazon_all_orders_report_imports_per_order_line(admin_conn, make_org):
    org_id = await make_org()
    try:
        report = "\n".join([
            AMAZON_HEADER,
            amazon_row("402-1", "2026-10-05T14:30:00+05:30", "Shipped", "KURTA-M", "2", "1,598.00", "-100.00", promo="DIWALI10"),
            amazon_row("402-2", "2026-10-05T18:00:00+05:30", "Shipped", "KURTA-M", "1", "799.00"),
            amazon_row("402-3", "2026-10-06T09:00:00+05:30", "Cancelled", "KURTA-M", "1", "799.00", item_status="Cancelled"),
        ]) + "\n"
        result = await upload(admin_conn, org_id, report)
        assert result["status"] == "completed" and result["success_count"] == 3 and result["error_count"] == 0, result["errors"]
        rows = await admin_conn.fetch(
            "SELECT sale_date, units_sold, revenue, discount, promo, sales_channel, external_id FROM sales_history "
            "WHERE organization_id = $1 ORDER BY external_id", org_id)
        assert [(r["sale_date"], r["units_sold"], r["sales_channel"]) for r in rows] == [
            (date(2026, 10, 5), 2, "Amazon.in"), (date(2026, 10, 5), 1, "Amazon.in"), (date(2026, 10, 6), 0, "Amazon.in")]
        assert (float(rows[0]["revenue"]), float(rows[0]["discount"]), rows[0]["promo"]) == (1598.0, 100.0, "DIWALI10")
        assert rows[0]["external_id"] == f"{org_id}:amazon_all_orders:402-1:KURTA-M"

        # A later download where order 402-2 was cancelled replaces that line only.
        await upload(admin_conn, org_id, AMAZON_HEADER + "\n" + amazon_row(
            "402-2", "2026-10-05T18:00:00+05:30", "Cancelled", "KURTA-M", "1", "799.00", item_status="Cancelled") + "\n")
        units = await admin_conn.fetchval(
            "SELECT sum(units_sold) FROM sales_history WHERE organization_id = $1 AND sale_date = '2026-10-05'", org_id)
        assert units == 2
    finally:
        await cleanup(admin_conn, org_id)


async def test_a_flipkart_sales_report_nets_events_per_order_item(admin_conn, make_org):
    org_id = await make_org()
    try:
        report = "\n".join([
            FLIPKART_HEADER,
            flipkart_row("OI-1", "Sale", "2026-10-31", "SAREE-RED", "2", "2,598.00", "200.00"),
            flipkart_row("OI-2", "Cancellation", "2026-10-31", "SAREE-RED", "-1"),  # before its Sale row: netted, not floored
            flipkart_row("OI-2", "Sale", "2026-10-31", "SAREE-RED", "1", "1,299.00"),
            flipkart_row("OI-3", "Return", "2026-10-20", "SAREE-RED", "-1", "-1,299.00"),
        ]) + "\n"
        result = await upload(admin_conn, org_id, report)
        assert result["status"] == "completed" and result["success_count"] == 4 and result["error_count"] == 0, result["errors"]
        rows = {r["external_id"].split(":", 2)[2]: r for r in await admin_conn.fetch(
            "SELECT external_id, sale_date, units_sold, returned_units, revenue, sales_channel FROM sales_history "
            "WHERE organization_id = $1", org_id)}
        assert rows["OI-1:sale"]["units_sold"] == 2 and float(rows["OI-1:sale"]["revenue"]) == 2598.0
        assert rows["OI-2:sale"]["units_sold"] == 0
        assert (rows["OI-3:return"]["units_sold"], rows["OI-3:return"]["returned_units"], rows["OI-3:return"]["revenue"]) == (0, 1, None)
        assert {r["sales_channel"] for r in rows.values()} == {"Flipkart"}

        # November's report repeats October order dates (a return of OI-1): October's sale is kept, not replaced.
        await upload(admin_conn, org_id, FLIPKART_HEADER + "\n" + flipkart_row("OI-1", "Return", "2026-10-31", "SAREE-RED", "-1") + "\n")
        day = await admin_conn.fetchrow(
            "SELECT sum(units_sold) AS sold, sum(returned_units) AS returned FROM sales_history "
            "WHERE organization_id = $1 AND sale_date = '2026-10-31'", org_id)
        assert (day["sold"], day["returned"]) == (2, 1)
    finally:
        await cleanup(admin_conn, org_id)


async def test_a_bad_flipkart_row_is_rejected_on_its_own(admin_conn, make_org):
    org_id = await make_org()
    try:
        report = "\n".join([
            FLIPKART_HEADER,
            flipkart_row("OI-1", "Sale", "2026-10-31", "SAREE-RED", "1"),
            flipkart_row("OI-2", "Adjustment", "2026-10-31", "SAREE-RED", "1"),
            flipkart_row("", "Sale", "2026-10-31", "SAREE-RED", "1"),
        ]) + "\n"
        result = await upload(admin_conn, org_id, report)
        assert result["success_count"] == 1 and result["error_count"] == 2
        assert "Adjustment" in result["errors"] and "missing Order Item ID" in result["errors"]
    finally:
        await cleanup(admin_conn, org_id)
