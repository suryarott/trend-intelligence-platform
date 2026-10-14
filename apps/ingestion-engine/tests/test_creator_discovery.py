"""Finding e-commerce creators (app/connectors/creator_discovery.py): selling signals, one candidate per account, and the ranking that
puts creators who sell first."""

import csv
import io

import pytest

from app.connectors import creator_discovery as cd


@pytest.mark.parametrize("bio, links, expected", [
    ("Amazon finds for your home", [], {"shopping words in bio"}),
    ("", ["https://www.amazon.com/shop/teresalaucar"], {"storefront or affiliate link"}),
    ("", ["https://amzn.to/3xyz"], {"storefront or affiliate link"}),
    ("mom of 3", ["https://linktr.ee/someone"], {"link-in-bio page"}),
    ("Use code SAVE10", ["https://shopmy.us/x"], {"shopping words in bio", "storefront or affiliate link"}),
    ("I love dogs", ["https://example.com"], set()),
    ("A coded message", [], set()),  # "code" only as a word
])
def test_selling_signals(bio, links, expected):
    assert cd.selling_signals(bio, links) == expected


def tiktok(handle, fans, bio="", shop=False, plays=100, tag="tiktokmademebuyit"):
    return {"authorMeta": {"name": handle, "nickName": handle.title(), "fans": fans, "signature": bio}, "hasTikTokShopProduct": shop,
            "playCount": plays, "webVideoUrl": f"https://www.tiktok.com/@{handle}/video/{plays}", "searchHashtag": {"name": tag}}


def test_one_candidate_per_account_with_its_best_post_signals_and_the_hashtags_it_posted_under():
    pool = {}
    cd.from_tiktok([tiktok("homefinds", 50_000, "Amazon finds daily", plays=900), tiktok("HomeFinds", 51_000, plays=5_000, tag="amazonfinds", shop=True),
                    {"authorMeta": {"name": "private1", "privateAccount": True, "fans": 1_000_000}}], pool)
    (c,) = pool.values()
    assert (c.handle, c.followers, c.posts_seen, c.best_post_views) == ("homefinds", 51_000, 2, 5_000)
    assert c.selling == {"shopping words in bio", "TikTok Shop product in a post"} and c.found_by == {"tiktokmademebuyit", "amazonfinds"}
    assert c.profile_url == "https://www.tiktok.com/@homefinds"


def test_youtube_affiliate_links_and_paid_videos_count_as_selling():
    pool = {}
    cd.from_youtube([{"channelName": "Kelly", "channelUrl": "https://www.youtube.com/@KellyStrack", "channelUsername": "KellyStrack", "numberOfSubscribers": 1_090_000,
                      "descriptionLinks": [{"url": "https://amzlink.to/az0R9O"}], "isPaidContent": True, "viewCount": 40_000, "url": "https://youtu.be/1",
                      "input": "amazon finds must haves"}], pool)
    (c,) = pool.values()
    assert c.selling == {"affiliate links in video descriptions", "paid promotion video"} and c.followers == 1_090_000


def test_instagram_audience_and_bio_come_from_the_profiles_read_for_the_most_frequent_posters():
    posts = [{"ownerUsername": "anamakesithome", "url": "https://www.instagram.com/p/1/", "likesCount": 10, "inputUrl": "https://www.instagram.com/explore/tags/amazonfinds"},
             {"ownerUsername": "anamakesithome", "url": "https://www.instagram.com/p/2/", "likesCount": 50, "paidPartnership": True},
             {"ownerUsername": "once", "url": "https://www.instagram.com/p/3/"}]
    assert cd.frequent_instagram_owners(posts, 1) == ["anamakesithome"]
    assert cd.frequent_instagram_owners(posts + [{"ownerUsername": "liked", "likesCount": 900}], 3) == ["anamakesithome", "liked", "once"]  # then likes
    pool = {}
    cd.from_instagram(posts, [{"username": "AnaMakesItHome", "biography": "Home decor | LTK", "externalUrl": "https://www.amazon.com/shop/ana",
                               "followersCount": 250_000, "fullName": "Ana"}], pool)
    ana = pool[("Instagram", "anamakesithome")]
    assert (ana.followers, ana.posts_seen, ana.found_by) == (250_000, 2, {"amazonfinds"})
    assert ana.selling == {"shopping words in bio", "storefront or affiliate link", "paid partnership post"}
    assert pool[("Instagram", "once")].followers is None  # not read: no audience, so it cannot be ranked


def test_rank_keeps_sellers_with_enough_followers_largest_first_and_caps_the_list():
    pool = {}
    cd.from_tiktok([tiktok("big_no_selling", 5_000_000), tiktok("small_seller", 9_000, "amazon finds"), tiktok("seller_b", 80_000, "LTK storefront"),
                    tiktok("seller_a", 300_000, "code SAVE")], pool)
    assert [c.handle for c in cd.rank(pool, "TikTok")] == ["seller_a", "seller_b"]
    assert [c.handle for c in cd.rank(pool, "TikTok", top=1)] == ["seller_a"]
    assert cd.rank(pool, "YouTube") == []


def test_the_csv_numbers_each_platform_from_one_and_quotes_formula_like_bios():
    pool = {}
    cd.from_tiktok([tiktok("a1", 90_000, "=cmd amazon finds"), tiktok("a2", 80_000, "amazon finds")], pool)
    cd.from_youtube([{"channelName": "Y", "channelUrl": "https://www.youtube.com/@Y", "numberOfSubscribers": 20_000, "descriptionLinks": ["https://amzn.to/1"]}], pool)
    ranked = cd.rank(pool, "TikTok") + cd.rank(pool, "YouTube")
    rows = list(csv.DictReader(io.StringIO(cd.to_csv(ranked))))
    assert [(r["platform"], r["rank"], r["handle"]) for r in rows] == [("TikTok", "1", "a1"), ("TikTok", "2", "a2"), ("YouTube", "1", "Y")]
    assert rows[0]["bio"] == "'=cmd amazon finds"


def test_as_rows_is_what_tracked_creators_stores():
    pool = {}
    cd.from_tiktok([tiktok("SellerA", 300_000, "code SAVE", shop=True)], pool)
    assert cd.as_rows(cd.rank(pool, "TikTok")) == [{"platform": "TikTok", "handle": "SellerA", "name": "Sellera", "followers": 300_000,
                                                    "profile_url": "https://www.tiktok.com/@SellerA",
                                                    "selling_signals": ["TikTok Shop product in a post", "shopping words in bio"]}]
    assert cd.PLATFORMS == ("TikTok", "Instagram", "YouTube")  # Pinterest dropped (owner, 2026-10-14)
