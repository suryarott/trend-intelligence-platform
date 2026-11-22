"""Purchase orders to send a supplier (app/purchase_order_export.py): the open orders as a spreadsheet or a PDF.

A code review on 2026-11-22 found orders could be marked placed but never handed to the supplier; these are the pure
rules. The endpoints are tested against the database in tests/test_purchase_orders.py."""

from datetime import date

import pytest

from app import purchase_order_export as export
from app.purchase_order_export import OrderLine, by_supplier, priced_total, render_csv, render_pdf, supplier_matches

TODAY = date(2026, 11, 22)


def line(supplier="Acme", name="Slide Sandal", qty=10, cost=2.5, sku="SKU-1"):
    return OrderLine(supplier=supplier, sku=sku, product_name=name, qty=qty, placed_on=date(2026, 11, 20),
                     expected_on=date(2026, 12, 18), unit_cost=cost)


def test_a_line_with_no_cost_has_no_value_and_stays_out_of_the_total():
    lines = [line(qty=10, cost=2.5), line(qty=3, cost=None), line(qty=4, cost=0.335)]
    assert [ln.value for ln in lines] == [25.0, None, 1.34]
    assert priced_total(lines) == 26.34


@pytest.mark.parametrize("order_supplier,asked,match", [
    ("Acme", "acme ", True),
    ("Acme", "Acme Ltd", False),
    (None, "", True),  # empty = the orders with no supplier set
    (None, "Acme", False),
    ("Acme", "", False),
])
def test_the_supplier_filter_ignores_case_and_empty_means_none_set(order_supplier, asked, match):
    assert supplier_matches(order_supplier, asked) is match


def test_suppliers_are_grouped_alphabetically_with_no_supplier_last():
    lines = [line(supplier=None, sku="a"), line(supplier="zeta", sku="b"), line(supplier="Acme", sku="c"), line(supplier="zeta", sku="d")]
    assert [(s, [ln.sku for ln in group]) for s, group in by_supplier(lines)] == [("Acme", ["c"]), ("zeta", ["b", "d"]), (None, ["a"])]


def test_the_spreadsheet_opens_in_excel_and_cannot_run_formulas():
    text = render_csv([line(name="=HYPERLINK(evil)", cost=None), line(supplier=None, qty=1200, cost=1.0)])
    rows = text.lstrip("﻿").splitlines()
    assert text.startswith("﻿")
    assert rows[0] == ",".join(export.CSV_HEADER)
    assert rows[1] == "Acme,SKU-1,'=HYPERLINK(evil),10,2026-11-20,2026-12-18,,"
    assert rows[2] == ",SKU-1,Slide Sandal,1200,2026-11-20,2026-12-18,1.00,1200.00"


def test_the_pdf_has_one_purchase_order_per_supplier():
    pdf = render_pdf([line(supplier="Acme"), line(supplier="Bata", name="Chappal — ₹ Café"), line(supplier=None, cost=None)],
                     buyer="Rotte Retail", currency="INR", today=TODAY)
    assert pdf.startswith(b"%PDF-")
    assert pdf.count(b"/Type /Page\n") == 3


def test_a_pdf_with_no_orders_is_refused():
    with pytest.raises(ValueError):
        render_pdf([], buyer="Rotte Retail", currency="INR", today=TODAY)


def test_a_missing_font_fails_loudly_instead_of_printing_boxes(monkeypatch, tmp_path):
    monkeypatch.setattr(export, "FONT_REGULAR", tmp_path / "DejaVuSans.ttf")
    with pytest.raises(RuntimeError, match="fonts-dejavu-core"):
        render_pdf([line()], buyer="Rotte Retail", currency="INR", today=TODAY)
