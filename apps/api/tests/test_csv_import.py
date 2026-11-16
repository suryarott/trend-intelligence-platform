"""Messy real-world spreadsheets (2026-10-05: a client's CSV was refused with "Missing required
column(s): description"). Files saved by Excel come in different encodings and separators, product
exports rarely carry a description, and the header wording varies from shop to shop."""

from decimal import Decimal

import pytest

from app.catalog_fields import decode_csv_bytes, sniff_delimiter
from app.tasks import catalog as catalog_task


@pytest.fixture(autouse=True)
def no_side_effects(monkeypatch):
    """No LLM calls and no Celery broker in tests."""

    class _NoLLM:
        async def extract_attributes(self, text):
            raise RuntimeError("no LLM in tests")

    monkeypatch.setattr(catalog_task, "get_llm_client", lambda: _NoLLM())
    from app.tasks import client_graph

    monkeypatch.setattr(client_graph.build_client_graph_task, "delay", lambda *a, **k: None)


async def upload(admin_conn, org_id, csv_text):
    upload_id = await admin_conn.fetchval(
        "INSERT INTO catalog_uploads (organization_id, filename, status) VALUES ($1, 't.csv', 'pending') RETURNING id", org_id)
    await catalog_task._parse_catalog_csv(str(upload_id), str(org_id), csv_text)
    return await admin_conn.fetchrow("SELECT * FROM catalog_uploads WHERE id = $1", upload_id)


def test_files_saved_by_excel_are_read_whatever_their_encoding():
    assert decode_csv_bytes("﻿SKU,Name\n".encode("utf-8")) == "SKU,Name\n"  # UTF-8 with the BOM Excel adds
    assert decode_csv_bytes("Café Mug".encode("cp1252")) == "Café Mug"  # "CSV (Comma delimited)" on Windows is not UTF-8
    assert decode_csv_bytes(b"caf\xe9") == "café"  # never raises: a stray byte must not block an upload


def test_the_separator_is_detected():
    assert sniff_delimiter("SKU;Product Name;Price\nA;B;1,5\n") == ";"  # Excel in many countries
    assert sniff_delimiter("SKU\tProduct Name\tPrice\nA\tB\t1\n") == "\t"
    assert sniff_delimiter("SKU,Product Name,Price\nA,B,1\n") == ","
    assert sniff_delimiter("") == "," and sniff_delimiter("justonecolumn\nrow\n") == ","
    assert sniff_delimiter('"A, Inc";"Name";"Price"\n') == ";"  # commas inside quoted text do not count


def test_a_decimal_comma_is_not_read_as_a_thousands_separator():
    from app.catalog_fields import clean_count, clean_price, clean_rate

    assert clean_price("89,50") == Decimal("89.50")  # was read as 8,950
    assert clean_price("€1.200,50") == Decimal("1200.50")
    assert clean_price("$1,200") == Decimal("1200.00") and clean_price("1,200,000") == Decimal("1200000.00")
    assert clean_price("12,5") == Decimal("12.50") and clean_price("1.5") == Decimal("1.50")
    assert clean_rate("0,5", "rate") == 0.5
    assert clean_count("1,200", "stock") == 1200 and clean_count("35", "stock") == 35


def test_currency_written_as_letters_or_rupee_sign_is_read():
    from app.catalog_fields import clean_money, clean_price

    assert clean_price("₹1,299") == Decimal("1299.00")  # Indian exports: the rupee sign was refused
    assert clean_price("Rs. 1,299") == Decimal("1299.00") and clean_price("1299 INR") == Decimal("1299.00")
    assert clean_price("USD 20") == Decimal("20.00") and clean_money("Rs.4,20", "unit cost") == Decimal("4.20")


def test_values_past_what_the_database_holds_fail_the_row_not_the_upload():
    from app.catalog_fields import clean_count, clean_lead_time_days, clean_price

    for raw in ("1e309", "1299999999", "100000000"):
        with pytest.raises(ValueError):
            clean_price(raw)  # "1e309" used to raise decimal.InvalidOperation, which failed the whole upload
    assert clean_price("99999999") == Decimal("99999999.00")
    with pytest.raises(ValueError):
        clean_count("5000000000", "stock")
    assert clean_lead_time_days("3 weeks") == 21 and clean_lead_time_days("730") == 730
    for raw in ("1000000", "200 weeks", "1.2.3"):
        with pytest.raises(ValueError):
            clean_lead_time_days(raw)


async def test_a_catalog_without_a_description_column_imports_and_uses_the_name(admin_conn, make_org):
    """Most real product exports have no description. It used to refuse the whole file."""
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id,
            "SKU,Product Name,Price,Current Stock\nCB-1,Kashmir Willow Cricket Bat,65.39,40\nBR-1,Carbon Badminton Racket,55,25\n")
        assert result["status"] == "completed" and result["success_count"] == 2 and result["error_count"] == 0
        rows = {r["sku"]: r for r in await admin_conn.fetch("SELECT sku, name, description FROM products WHERE organization_id = $1", org_id)}
        assert rows["CB-1"]["description"] == "Kashmir Willow Cricket Bat"  # the name stands in, so matching and categorising still work
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_a_blank_description_in_one_row_is_fine_too(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id, "Product Name,Description\nMug,\nPlate,Round ceramic plate\n")
        assert result["success_count"] == 2 and result["error_count"] == 0
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_semicolon_separated_catalog_with_other_wording_for_the_headers(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id,
            "Item Code;Item Name;Unit Price;Qty On Hand;Weekly Sales;Lead Time Days\nSH-1;Trail Shoe;89,50;120;15;30\n")
        assert result["status"] == "completed" and result["success_count"] == 1, result["errors"]
        row = await admin_conn.fetchrow(
            "SELECT p.sku, p.name, p.price, i.current_stock, i.avg_weekly_sell_through, i.lead_time_days FROM products p "
            "JOIN product_inventory i ON i.product_id = p.id WHERE p.organization_id = $1", org_id)
        assert (row["sku"], row["name"], row["price"], row["current_stock"], float(row["avg_weekly_sell_through"]), row["lead_time_days"]) == (
            "SH-1", "Trail Shoe", Decimal("89.50"), 120, 15.0, 30)
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_a_file_with_no_product_name_column_says_what_it_found_and_what_to_do(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id, "SKU,Qty,Price\nA-1,5,9.99\n")
        assert result["status"] == "failed"
        message = result["errors"]
        assert "Product Name" in message and "SKU, Qty, Price" in message and "rename" in message.lower()
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)


async def test_a_row_with_no_name_is_rejected_on_its_own(admin_conn, make_org):
    org_id = await make_org()
    try:
        result = await upload(admin_conn, org_id, "Product Name,Price\nMug,5\n,7\n")
        assert result["success_count"] == 1 and result["error_count"] == 1 and "missing name" in result["errors"]
    finally:
        await admin_conn.execute("DELETE FROM catalog_uploads WHERE organization_id = $1", org_id)
