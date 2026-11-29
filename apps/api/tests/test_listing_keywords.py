"""Missing keywords in a listing title (app/listing_keywords.py): how titles are split into terms, that a term needs several top listings
(so a competitor's brand never shows), and how the gaps from the top listings, searched keywords and related searches are merged and
ordered. Pure rules, no database: the endpoint is tested in tests/test_keywords.py."""

from app import listing_keywords as lk

TOP = [
    "Orthopedic Dog Bed for Large Dogs, Memory Foam, Waterproof Liner - Barkbox",
    "Furhaven Orthopedic Dog Bed with Removable Washable Cover, Memory Foam",
    "Bedsure Orthopedic Dog Beds for Large Dogs - Waterproof, Washable Cover",
    "Memory Foam Dog Bed, Bolster Sofa, Washable Cover, 36 inch",
]


def test_titles_split_into_folded_words_and_adjacent_pairs_without_stop_words_or_numbers():
    assert lk.title_terms("Dog Beds for Large Dogs, 36 inch") == {"dog", "bed", "large", "dog bed", "large dog"}  # "for" and "36" break pairs
    assert lk.title_terms("Glass bus") == {"glass", "bus", "glass bus"}  # not plurals


def test_a_term_counts_only_when_several_top_listings_use_it_so_one_brand_never_shows():
    counts = lk.top_listing_counts(TOP)
    assert (counts["memory foam"], counts["washable cover"], counts["orthopedic dog"]) == (3, 3, 3)
    assert "barkbox" not in counts and "furhaven" not in counts and "waterproof" not in counts  # 2 of 4: below MIN_TOP_LISTINGS


def test_gaps_merge_sources_and_put_the_most_agreed_first():
    gaps, covered = lk.keyword_gaps(
        "Dog Bed", "Soft memory foam with a washable cover",
        TOP,
        [("orthopedic dog bed", "google", 40500, 50.0), ("orthopedic dog bed", "amazon", 53556, None), ("dog bed", "google", 110000, 22.0)],
        ["orthopedic dog beds", "calming dog bed"],
    )
    first = gaps[0]
    assert (first.term, first.missing, first.sources, first.search_volume, first.change_pct) == (
        "orthopedic dog bed", ["orthopedic"], ["google", "amazon", "related"], 53556, 50.0)
    assert "dog bed" not in [g.term for g in gaps]  # the title has both words
    memory = next(g for g in gaps if g.term == "memory foam")
    assert (memory.in_top_listings, memory.sources, memory.in_description) == (3, ["top_listings"], True)  # in the description: move it up
    calming = next(g for g in gaps if g.term == "calming dog bed")
    assert (calming.missing, calming.in_description) == (["calming"], False)
    assert covered[:3] == ["bed", "dog", "dog bed"]  # the common terms already in the title, most used first (ties by name)


def test_a_full_title_has_no_gaps_and_nothing_read_gives_nothing():
    assert lk.keyword_gaps("Orthopedic memory foam dog bed", "", [], [("orthopedic dog beds", "amazon", 900, None)], [])[0] == []
    assert lk.keyword_gaps("Dog bed", "", [], [], []) == ([], [])
