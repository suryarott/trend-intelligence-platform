"""What to buy with a set amount ("I have ₹5L, what should I buy"): the Buy List cut down to a budget (GET /buy-list/budget).

The Buy List is already in priority order (most urgent first, then the riskiest; routers/forecasting.py). The budget is
spent down that order: a line goes in whole when it fits; when it does not, it is cut to the largest multiple of its
minimum order quantity that fits, so the most urgent stock is bought first and nothing below a supplier's MOQ is
suggested. What is left after a cut line can still buy cheaper lines further down.

A line with no unit cost cannot be priced, so it is listed apart and never counted as free. Money is worked in whole
cents so rounding never lets a plan go over the budget."""

from __future__ import annotations


def _cents(amount: float) -> int:
    return round(amount * 100)


def affordable_qty(order_qty: int, unit_cost_cents: int, moq: int, left_cents: int) -> int:
    """The most of `order_qty` that `left_cents` buys: all of it, or the largest multiple of the MOQ that fits (0 if none)."""
    if order_qty <= 0 or unit_cost_cents < 0 or moq < 1:
        raise ValueError(f"order_qty, unit cost and moq must be positive (got {order_qty}, {unit_cost_cents}, {moq})")
    if unit_cost_cents == 0 or order_qty * unit_cost_cents <= left_cents:
        return order_qty
    return min(order_qty, (left_cents // (unit_cost_cents * moq)) * moq)


def fit_to_budget(items: list[dict], budget: float) -> dict:
    """`items`: Buy List lines in priority order, each with order_qty, unit_cost (None = not known) and moq.

    Returns the lines bought (each with budget_qty, budget_value and whether it was cut), the lines that did not fit, the
    lines with no cost, and what was spent, left over, and the value of what had to wait."""
    if budget <= 0:
        raise ValueError(f"budget must be positive (got {budget})")
    left = _cents(budget)
    bought, deferred, unpriced = [], [], []
    deferred_cents = 0
    for item in (i for i in items if i["order_qty"] > 0):
        if item["unit_cost"] is None:
            unpriced.append(item)
            continue
        cost = _cents(item["unit_cost"])
        qty = affordable_qty(item["order_qty"], cost, max(1, item["moq"] or 1), left)
        deferred_cents += (item["order_qty"] - qty) * cost
        if qty == 0:
            deferred.append(item)
            continue
        left -= qty * cost
        bought.append({**item, "budget_qty": qty, "budget_value": qty * cost / 100, "cut": qty < item["order_qty"]})
    return {
        "bought": bought, "deferred": deferred, "unpriced": unpriced,
        "totals": {"budget": round(budget, 2), "spent": (_cents(budget) - left) / 100, "left": left / 100,
                   "deferred_value": deferred_cents / 100},
    }
