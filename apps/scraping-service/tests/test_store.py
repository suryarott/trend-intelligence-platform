"""The job store: claiming in order, finishing, cancelling, resuming after a restart, and cleaning up."""

import time

from app.store import Store

SPEC = {"target": {"url_template": "https://s.example/?q={keyword}", "selectors": {"t": "h1::text"}}, "options": {"use_proxy": True}}


def make(store, n=3, name="job"):
    return store.create_job(name, SPEC, [{"keyword": f"k{i}"} for i in range(n)])


def finish(store, claimed, ok=True, rows=None):
    store.finish_item(claimed.id, claimed.job_id, ok=ok, http_status=200 if ok else 404, proxy=None, error=None if ok else "HTTP 404",
                      rows=rows if rows is not None else ([{"t": "x"}] if ok else None), attempts=1)


def test_a_new_job_is_queued_with_every_item_waiting():
    store = Store(":memory:")
    job = store.get_job(make(store, 3))
    assert job["status"] == "queued" and job["total"] == 3 and job["counts"] == {"queued": 3, "running": 0, "done": 0, "failed": 0, "cancelled": 0}
    assert job["target"] == SPEC["target"] and store.queue_depth() == {"queued": 3, "running": 0}


def test_items_are_claimed_oldest_job_first_and_in_order_and_the_job_starts_running():
    store = Store(":memory:")
    first, second = make(store, 2, "first"), make(store, 2, "second")
    order = [store.claim_next() for _ in range(4)]
    assert [(c.job_id, c.keyword) for c in order] == [(first, "k0"), (first, "k1"), (second, "k0"), (second, "k1")]
    assert store.claim_next() is None
    job = store.get_job(first)
    assert job["status"] == "running" and job["started_at"] and job["counts"]["running"] == 2
    assert order[0].spec == SPEC


def test_the_job_completes_when_its_last_item_finishes_and_failed_only_when_nothing_worked():
    store = Store(":memory:")
    mixed, broken = make(store, 2, "mixed"), make(store, 2, "broken")
    items = [store.claim_next() for _ in range(4)]
    finish(store, items[0]); finish(store, items[1], ok=False)
    assert store.get_job(mixed)["status"] == "completed" and store.get_job(mixed)["finished_at"]
    finish(store, items[2], ok=False)
    assert store.get_job(broken)["status"] == "running"  # one item still going
    finish(store, items[3], ok=False)
    assert store.get_job(broken)["status"] == "failed"
    assert store.get_job(mixed)["counts"] == {"queued": 0, "running": 0, "done": 1, "failed": 1, "cancelled": 0}


def test_cancelling_stops_the_queued_items_and_leaves_the_running_one_to_finish_without_reviving_the_job():
    store = Store(":memory:")
    job_id = make(store, 3)
    running = store.claim_next()
    assert store.cancel_job(job_id) is True
    job = store.get_job(job_id)
    assert job["status"] == "cancelled" and job["counts"] == {"queued": 0, "running": 1, "done": 0, "failed": 0, "cancelled": 2}
    assert store.claim_next() is None
    finish(store, running)
    assert store.get_job(job_id)["status"] == "cancelled" and store.get_job(job_id)["counts"]["done"] == 1


def test_a_job_that_is_over_or_unknown_cannot_be_cancelled():
    store = Store(":memory:")
    job_id = make(store, 1)
    finish(store, store.claim_next())
    assert store.cancel_job(job_id) is False and store.cancel_job("nope") is False


def test_items_that_were_running_when_the_service_stopped_go_back_in_the_queue(tmp_path):
    path = str(tmp_path / "s.db")
    store = Store(path)
    job_id = make(store, 2)
    store.claim_next()
    assert store.queue_depth() == {"queued": 1, "running": 1}
    again = Store(path)  # a restart
    assert again.queue_depth() == {"queued": 2, "running": 0} and again.get_job(job_id)["total"] == 2
    assert again.claim_next().keyword == "k0"


def test_results_come_back_in_order_with_their_rows_and_errors():
    store = Store(":memory:")
    job_id = make(store, 2)
    a, b = store.claim_next(), store.claim_next()
    finish(store, a, rows=[{"t": "one"}, {"t": "two"}])
    finish(store, b, ok=False)
    out = store.results(job_id, 10, 0)
    assert [(r["keyword"], r["status"], r["rows"], r["error"]) for r in out] == [("k0", "done", [{"t": "one"}, {"t": "two"}], None), ("k1", "failed", [], "HTTP 404")]
    assert [r["keyword"] for r in store.results(job_id, 1, 1)] == ["k1"]


def test_jobs_are_listed_newest_first_and_a_deleted_job_takes_its_items_with_it():
    store = Store(":memory:")
    first, second = make(store, 1, "first"), make(store, 1, "second")
    assert [j["name"] for j in store.list_jobs(10, 0)] == ["second", "first"]
    assert store.delete_job(first) is True and store.delete_job(first) is False
    assert store.results(first, 10, 0) == [] and store.queue_depth()["queued"] == 1 and store.get_job(first) is None


def test_old_finished_jobs_are_purged_and_unfinished_or_recent_ones_are_not():
    store = Store(":memory:")
    old, recent, waiting = make(store, 1, "old"), make(store, 1, "recent"), make(store, 1, "waiting")
    for _ in range(2):
        finish(store, store.claim_next())
    store._db.execute("UPDATE jobs SET finished_at=? WHERE id=?", (time.time() - 40 * 86400, old))
    store._db.execute("UPDATE jobs SET created_at=? WHERE id=?", (time.time() - 90 * 86400, waiting))
    assert store.purge_older_than(30) == 1
    assert store.get_job(old) is None and store.get_job(recent) and store.get_job(waiting)
