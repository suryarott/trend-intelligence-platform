"""Ad spend guidance (app/ad_guidance.py): scale up, hold or pull back, from a product's demand, stock and price, with the reasons."""

import pytest

from app.ad_guidance import ad_guidance

BUSY = [50.0] * 12  # enough searches for the 4-week change to mean something


def row(momentum=None, curve=BUSY, signal=None, stretch="November to January", risk=None, position=None, action=None, trend=None):
    return {
        "market": None if momentum is None else {"momentum_4w": momentum, "curve": curve},
        "seasonal": None if signal is None else {"signal": signal, "stretch": stretch},
        "restock": None if risk is None else {"risk_level": risk},
        "price": None if position is None else {"position": position},
        "opportunity": {"best_action": action, "top_trend": trend},
    }


@pytest.mark.parametrize("kw, action", [
    (dict(momentum=0.25), "scale_up"),
    (dict(signal="ramp"), "scale_up"),
    (dict(action="ACT_NOW", trend="Cozy blankets"), "scale_up"),
    (dict(momentum=-0.25), "pull_back"),
    (dict(signal="dip"), "pull_back"),
    (dict(momentum=0.40, risk="CRITICAL"), "pull_back"),  # demand up, but nothing left to sell
    (dict(momentum=0.40, risk="WARNING"), "hold"),
    (dict(momentum=0.40, position="high"), "hold"),
    (dict(momentum=0.10), "hold"),
    (dict(momentum=0.40, curve=[4.0] * 12), None),  # too few searches: the change is noise, and nothing else is known
    (dict(momentum=0.40, curve=[4.0] * 12, risk="OK"), "hold"),
])
def test_the_action(kw, action):
    got = ad_guidance(row(**kw))
    assert (got["action"] if got else None) == action


def test_each_action_says_why():
    assert ad_guidance(row(momentum=0.25, signal="ramp")) == {
        "action": "scale_up", "reasons": ["Google interest up 25% over 4 weeks", "searches usually rise in November to January"]}
    assert ad_guidance(row(momentum=-0.3, risk="CRITICAL")) == {"action": "pull_back", "reasons": [
        "stock runs out before new stock can arrive: ads would sell what you cannot replace", "Google interest down 30% over 4 weeks"]}
    held = ad_guidance(row(momentum=0.3, position="high"))
    assert held == {"action": "hold", "reasons": ["Google interest up 30% over 4 weeks",
                                                  "your price is above the market: ads convert worse when buyers find it cheaper"]}
    assert ad_guidance(row(momentum=0.05))["reasons"] == ["demand, stock and price give no reason to change spend"]
    assert ad_guidance(row()) is None  # nothing known
    assert ad_guidance(row(action="ACT_NOW"))["reasons"] == ["a matched trend says act now (trend)"]


def test_only_act_now_and_only_a_price_above_the_market_count():
    assert ad_guidance(row(momentum=0.05, action="MONITOR"))["action"] == "hold"  # a weaker trend action is no reason to spend more
    assert ad_guidance(row(momentum=0.30, position="typical"))["action"] == "scale_up"  # a typical price does not hold ads back
    assert ad_guidance(row(momentum=0.30, position="low"))["action"] == "scale_up"
