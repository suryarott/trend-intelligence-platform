"""Purchase orders to send a supplier: the open orders as a spreadsheet or a printable PDF (routers/purchase_orders.py).

Orders do not keep a price (migration 0086), so a line's unit cost is the product's unit cost on file now (migration 0088),
and the PDF says so. A line with no cost shows none, and the total counts the priced lines only: an unknown cost is never
counted as free.

The PDF is drawn with fpdf2 in DejaVu Sans (apt package fonts-dejavu-core), which has ₹, € and accented letters; the
built-in PDF fonts do not. A missing font fails the export loudly rather than printing boxes."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from fpdf import FPDF

from app.csv_safe import cell
from app.price_events import money

FONT_DIR = Path("/usr/share/fonts/truetype/dejavu")
FONT_REGULAR = FONT_DIR / "DejaVuSans.ttf"
FONT_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"
NO_SUPPLIER = "No supplier set"
COST_NOTE = "Unit costs are the costs on file today, not necessarily the price agreed when the order was placed."

CSV_HEADER = ["Supplier", "SKU", "Product", "Quantity", "Ordered on", "Expected by", "Unit cost", "Line value"]
PDF_COLUMNS = ("SKU", "Product", "Qty", "Ordered", "Expected", "Unit cost", "Value")
PDF_WIDTHS = (24, 52, 14, 22, 22, 24, 32)  # mm, 190 in all: A4 less 10 mm margins
PDF_ALIGN = ("LEFT", "LEFT", "RIGHT", "LEFT", "LEFT", "RIGHT", "RIGHT")


@dataclass(frozen=True)
class OrderLine:
    supplier: str | None
    sku: str | None
    product_name: str
    qty: int
    placed_on: date
    expected_on: date
    unit_cost: float | None  # None = not known

    @property
    def value(self) -> float | None:
        return None if self.unit_cost is None else round(self.qty * self.unit_cost, 2)


def supplier_matches(order_supplier: str | None, asked: str) -> bool:
    """`asked` as typed (case and surrounding spaces ignored); an empty one means the orders with no supplier set."""
    return (order_supplier or "").casefold() == asked.strip().casefold()


def priced_total(lines: list[OrderLine]) -> float:
    return round(sum(line.value for line in lines if line.value is not None), 2)


def by_supplier(lines: list[OrderLine]) -> list[tuple[str | None, list[OrderLine]]]:
    """One group per supplier, alphabetical (case ignored), the orders with no supplier last; line order is kept."""
    groups: dict[str | None, list[OrderLine]] = {}
    for line in lines:
        groups.setdefault(line.supplier, []).append(line)
    return sorted(groups.items(), key=lambda g: (g[0] is None, (g[0] or "").casefold()))


def render_csv(lines: list[OrderLine]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(CSV_HEADER)
    for line in lines:
        writer.writerow([cell(c) for c in [
            line.supplier or "", line.sku, line.product_name, line.qty, line.placed_on.isoformat(), line.expected_on.isoformat(),
            "" if line.unit_cost is None else f"{line.unit_cost:.2f}", "" if line.value is None else f"{line.value:.2f}",
        ]])
    return "﻿" + out.getvalue()  # the BOM makes Excel read accents correctly


def _require_fonts() -> None:
    missing = [str(p) for p in (FONT_REGULAR, FONT_BOLD) if not p.is_file()]
    if missing:
        raise RuntimeError(f"PDF font not installed: {', '.join(missing)} (apt package fonts-dejavu-core)")


def _new_pdf() -> FPDF:
    _require_fonts()
    pdf = FPDF(format="A4")
    pdf.set_margins(10, 12, 10)
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_font("DejaVu", "", str(FONT_REGULAR))
    pdf.add_font("DejaVu", "B", str(FONT_BOLD))
    return pdf


def _pdf_row(line: OrderLine, currency: str) -> tuple[str, ...]:
    return (
        line.sku or "", line.product_name, f"{line.qty:,}", line.placed_on.isoformat(), line.expected_on.isoformat(),
        "" if line.unit_cost is None else money(line.unit_cost, currency), "" if line.value is None else money(line.value, currency),
    )


def _draw_supplier_order(pdf: FPDF, supplier: str | None, lines: list[OrderLine], buyer: str, currency: str, today: date) -> None:
    """One supplier's purchase order, starting on a new page."""
    pdf.add_page()
    pdf.set_font("DejaVu", "B", 16)
    pdf.cell(0, 9, "Purchase order", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", "", 10)
    for label, text in (("From", buyer), ("To", supplier or NO_SUPPLIER), ("Date", today.isoformat())):
        pdf.cell(0, 6, f"{label}: {text}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    pdf.set_font("DejaVu", "", 9)
    with pdf.table(col_widths=PDF_WIDTHS, text_align=PDF_ALIGN, line_height=5.5, first_row_as_headings=True) as table:
        table.row(PDF_COLUMNS)
        for line in lines:
            table.row(_pdf_row(line, currency))
    pdf.ln(3)
    pdf.set_font("DejaVu", "B", 10)
    pdf.cell(0, 6, f"{sum(line.qty for line in lines):,} units · Total {money(priced_total(lines), currency)}", align="R",
             new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("DejaVu", "", 8)
    unpriced = sum(1 for line in lines if line.unit_cost is None)
    if unpriced:
        pdf.cell(0, 5, f"{unpriced} line{'s' if unpriced != 1 else ''} with no unit cost on file, not in the total.", align="R",
                 new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.multi_cell(0, 4, COST_NOTE)


def render_pdf(lines: list[OrderLine], buyer: str, currency: str, today: date) -> bytes:
    """One page (or more) per supplier, each a purchase order of its own."""
    if not lines:
        raise ValueError("render_pdf needs at least one order line")
    pdf = _new_pdf()
    pdf.set_title(f"Purchase orders {today.isoformat()}")
    for supplier, group in by_supplier(lines):
        _draw_supplier_order(pdf, supplier, group, buyer, currency, today)
    return bytes(pdf.output())
