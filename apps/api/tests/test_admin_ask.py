"""Ask for platform admins (docs/RAG_PLAN.md, "After launch"): how many questions, how many refused, how many rated down, and the
recent questions themselves, across every client of this market."""

import json

import httpx

from tests.test_switches import user_token


async def logged(admin_conn, org, question, status, *, helpful=None, days_ago=0, latency_ms=1000, answer=()):
    await admin_conn.execute(
        "INSERT INTO ask_logs (organization_id, question, status, answer, latency_ms, helpful, created_at) "
        "VALUES ($1, $2, $3, $4::jsonb, $5, $6, now() - make_interval(days => $7))",
        org, question, status, json.dumps([{"text": t, "sources": [1]} for t in answer]), latency_ms, helpful, days_ago)


async def test_admins_see_counts_rates_and_recent_questions_for_the_window(admin_conn, make_org, asgi_app):
    shop, other = await make_org("Pet Shop"), await make_org("Saree House")
    await logged(admin_conn, shop, "what is rising in pet supplies", "answered", helpful=True, latency_ms=3000,
                 answer=["Dog toys rose to number 1.", "Poop bags rose to number 4."])
    await logged(admin_conn, shop, "slow feeder bowls", "answered", helpful=False, days_ago=1)
    await logged(admin_conn, other, "matcha whisk", "not_enough_data", days_ago=2, latency_ms=90)
    await logged(admin_conn, other, "kurta for diwali", "no_answer", days_ago=3)
    await logged(admin_conn, other, "saree trends", "answered", days_ago=20)  # outside a 7-day window
    _, admin = await user_token(admin_conn, shop, "platform_admin")
    _, client_user = await user_token(admin_conn, shop, "client_admin")

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        assert (await client.get("/admin/ask", headers={"Authorization": f"Bearer {client_user}"})).status_code == 403
        assert (await client.get("/admin/ask?days=0", headers={"Authorization": f"Bearer {admin}"})).status_code == 422
        reply = await client.get("/admin/ask?days=7", headers={"Authorization": f"Bearer {admin}"})

    assert reply.status_code == 200
    report = reply.json()
    assert report["window_days"] == 7
    assert (report["questions"], report["answered"], report["not_enough_data"], report["no_answer"]) == (4, 2, 1, 1)
    assert report["refusal_rate"] == 0.5  # not enough data + no answer, of all questions
    assert (report["rated"], report["thumbs_down"], report["thumbs_down_rate"]) == (2, 1, 0.5)
    assert [r["question"] for r in report["recent"]] == [
        "what is rising in pet supplies", "slow feeder bowls", "matcha whisk", "kurta for diwali"]  # newest first
    first = report["recent"][0]
    assert (first["organization_name"], first["status"], first["helpful"], first["latency_ms"]) == ("Pet Shop", "answered", True, 3000)
    assert first["answer"] == "Dog toys rose to number 1. Poop bags rose to number 4."
    assert report["recent"][2]["answer"] is None


async def test_an_empty_window_has_no_rates(admin_conn, make_org, asgi_app):
    org = await make_org()
    _, admin = await user_token(admin_conn, org, "platform_admin")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=asgi_app), base_url="http://test") as client:
        report = (await client.get("/admin/ask?days=1", headers={"Authorization": f"Bearer {admin}"})).json()
    assert report["questions"] == 0 and report["refusal_rate"] is None and report["thumbs_down_rate"] is None
    assert report["recent"] == []
