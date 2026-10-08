"""Capped probe of the Apify Actors we might collect social evidence with (docs/APIFY_PROBE_2026-10.md).

Runs each Actor on a few catalogue keywords, saves the raw output as JSON and prints items, time and the
real cost per run. Repeat it days later with a new tag to compare the cumulative counters (hashtag posts
and views) and see the weekly growth.

    python scripts/apify_probe.py <tag> [run names...]      e.g.  python scripts/apify_probe.py snap2 ig_hashtag_stats tiktok_hashtag_stats

Reads APIFY_API_TOKEN from this app's .env (never printed). Output goes to <temp dir>/apify_probe/<tag>/.
Each run has a hard dollar cap; the whole default set costs about $1.1 (2026-10-04, Starter plan prices).
"""

import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

TAG = sys.argv[1] if len(sys.argv) > 1 else "snap"
OUT = Path(tempfile.gettempdir()) / "apify_probe" / TAG
OUT.mkdir(parents=True, exist_ok=True)
token = re.search(r"^APIFY_API_TOKEN=(.+)$", (Path(__file__).resolve().parents[1] / ".env").read_text(), re.M).group(1).strip()
API = "https://api.apify.com/v2"
KW = ["bluetooth speaker", "dog bed", "cricket bat"]  # swap in your own catalogue keywords
HT = [k.replace(" ", "") for k in KW]
# The TikTok Actors by clockworks refuse any run capped under $0.50 (a cap, not a charge: billing is per result).
TIKTOK_WEEK = {"searchSection": "/video", "videoSearchSorting": "LATEST", "videoSearchDateFilter": "PAST_WEEK"}

RUNS = {  # name: (actor, input, hard $ cap for the run)
    "ig_hashtag_stats": ("apify/instagram-hashtag-analytics-scraper", {"hashtags": HT}, 0.10),
    "tiktok_hashtag_stats": ("parseforge/tiktok-hashtag-analytics-scraper", {"mode": "specificHashtags", "hashtags": HT, "period": 7, "countryCode": "US", "maxItems": len(HT)}, 0.10),
    "tiktok_week_latest": ("clockworks/tiktok-scraper", {"searchQueries": KW, "resultsPerPage": 25, **TIKTOK_WEEK}, 0.50),
    "tiktok_alltime_current": ("clockworks/tiktok-scraper", {"searchQueries": KW, "resultsPerPage": 10}, 0.50),  # what the connector sends today
    "youtube_week_views": ("streamers/youtube-scraper", {"searchQueries": KW, "maxResults": 15, "maxResultsShorts": 0, "maxResultStreams": 0,
                           "dateFilter": "week", "sortingOrder": "views"}, 0.25),
    "ig_posts": ("apify/instagram-hashtag-scraper", {"hashtags": HT, "resultsType": "posts", "resultsLimit": 15}, 0.15),
    "tiktok_trends_webdata": ("webdata_labs/tiktok-hashtag-trends-scraper", {"countries": ["US"], "periods": ["7"], "scanAllIndustries": True, "maxResults": 150}, 0.40),
    # Sentiment probe (docs/SENTIMENT_PLAN.md, 2026-10-08): one item each, a small number of comments or reviews. Items are real videos and
    # listings the collectors found; swap in current ones when repeating.
    "tiktok_comments": ("clockworks/tiktok-comments-scraper", {"postURLs": ["https://www.tiktok.com/@refashionedhippie/video/7693903568029355294"], "commentsPerPost": 30}, 0.50),
    "youtube_comments": ("streamers/youtube-comments-scraper", {"startUrls": [{"url": "https://www.youtube.com/watch?v=eoYd4FwOmyQ"}], "maxComments": 30}, 0.50),
    "amazon_reviews": ("junglee/amazon-reviews-scraper", {"productUrls": [{"url": "https://www.amazon.com/dp/B0759JPRKY"}], "maxReviews": 20}, 0.50),
}


def call(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                                 data=json.dumps(body).encode() if body is not None else None)
    try:
        return json.load(urllib.request.urlopen(req, timeout=60))
    except urllib.error.HTTPError as e:  # Apify explains 4xx in the body
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:400]}") from None


summary = {}
for name, (actor, run_input, cap) in RUNS.items():
    if sys.argv[2:] and name not in sys.argv[2:]:
        continue
    t0 = time.time()
    try:
        run = call("POST", f"/acts/{actor.replace('/', '~')}/runs?timeout=600&maxTotalChargeUsd={cap}&waitForFinish=0", run_input)["data"]
        while run["status"] not in ("SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"):
            run = call("GET", f"/actor-runs/{run['id']}?waitForFinish=50")["data"]
        items = call("GET", f"/datasets/{run['defaultDatasetId']}/items?clean=true")
        (OUT / f"{name}.json").write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
        summary[name] = {"status": run["status"], "items": len(items), "secs": round(time.time() - t0), "run_id": run["id"]}
    except Exception as exc:  # noqa: BLE001 — one Actor failing must not stop the rest
        summary[name] = {"error": str(exc)[:200]}
time.sleep(35)  # a run's cost is only final some seconds after it ends
total = 0.0
for s in summary.values():
    if "run_id" in s:
        s["cost_usd"] = call("GET", f"/actor-runs/{s['run_id']}")["data"].get("usageTotalUsd")
        total += s["cost_usd"] or 0
print(json.dumps(summary, indent=1))
print("saved to", OUT, "| total cost USD:", round(total, 4))
print("account usage this month USD:", call("GET", "/users/me/usage/monthly")["data"].get("totalUsageCreditsUsdAfterVolumeDiscount"))
