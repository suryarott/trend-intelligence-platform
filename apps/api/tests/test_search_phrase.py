"""The search phrase stored on a product (app/llm.py clean_search_query) and the broader phrases it may be read through
(app/phrases.py): the first production upload had phrases nobody searches for ("braided usbc cable": 0 searches a month)."""

import pytest

from app.llm import clean_search_query
from app.phrases import broader_phrases


@pytest.mark.parametrize("raw,expected", [
    ("Braided USB-C Cable", ["braided usb c cable"]),
    ("braided usbc cable", ["braided usb c cable"]),  # nobody searches the joined form
    ("  Pour-Over   Coffee Dripper! ", ["pour over coffee dripper"]),
    ("dog bed", ["dog bed"]),
    ("", []), (None, []), ("   ", []), ("!!!", []),
    ("Büro-Stuhl ergonomisch", ["büro stuhl ergonomisch"]),  # a letter of any language is a letter (it became "b ro stuhl")
    ("办公椅", ["办公椅"]), ("Fauteuil de bureau_noir", ["fauteuil de bureau noir"]),
])
def test_the_phrase_is_stored_the_way_people_search_it(raw, expected):
    assert clean_search_query(raw) == expected


def test_broader_phrases_drop_the_leading_words_down_to_two():
    assert broader_phrases("foldable aluminum laptop stand") == ["aluminum laptop stand", "laptop stand"]
    assert broader_phrases("orthopedic dog bed") == ["dog bed"]
    assert broader_phrases("dog bed") == [] and broader_phrases("yoga") == []
    assert broader_phrases("sleeping bag and pad") == []  # names two things: its tail is not a smaller version of it


def test_a_hashtag_keeps_letters_of_any_language():
    from app.insights import hashtag_for

    assert hashtag_for("Büro Stuhl") == "bürostuhl" and hashtag_for("办公椅") == "办公椅"
    assert hashtag_for("dog bed") == "dogbed" and hashtag_for("usb-c cable (6ft)") == "usbccable6ft"
    assert hashtag_for("ab") is None and hashtag_for("!!!") is None and hashtag_for("x" * 41) is None


# --- a phrase longer than three words is asked about once more -----------------------------------------------------------------------


async def test_a_four_word_phrase_is_sent_back_once_for_the_product_type_and_a_short_one_is_not():
    from app import llm

    client = llm.GeminiLLMClient(api_key="k")
    asked = []

    async def fake(name, description, parameters, prompt, max_tokens):
        asked.append((name, prompt))
        if name == "shorter_search_phrase":
            return {"search_query": "Dog Bowl"}
        return {"category": "pet_supplies", "tags": [], "use_case": [], "material": [], "occasion": [], "target_activity": [], "style_tags": [],
                "search_query": "slow feeder dog bowl"}

    client._tool_call = fake
    attrs = await client.extract_attributes("Slow Feeder Dog Bowl. Maze-pattern bowl.")
    assert attrs["search_query"] == ["dog bowl"]
    assert [n for n, _ in asked] == ["product_attributes", "shorter_search_phrase"]
    assert '"slow feeder dog bowl" is too specific' in asked[1][1] and "Slow Feeder Dog Bowl" in asked[1][1]  # it is told the phrase and the product

    asked.clear()

    async def short(name, description, parameters, prompt, max_tokens):
        asked.append(name)
        return {"category": "pet_supplies", "tags": [], "use_case": [], "material": [], "occasion": [], "target_activity": [], "style_tags": [], "search_query": "dog bed"}

    client._tool_call = short
    assert (await client.extract_attributes("Dog bed"))["search_query"] == ["dog bed"] and asked == ["product_attributes"]  # two words: no second call


@pytest.mark.parametrize("answer", [{"search_query": "bowl"}, {"search_query": "slow feeder dog bowl set"}, {"search_query": ""}, {}])
async def test_an_answer_that_is_not_two_or_three_words_keeps_the_original_phrase(answer):
    from app import llm

    client = llm.GeminiLLMClient(api_key="k")

    async def fake(name, description, parameters, prompt, max_tokens):
        return answer if name == "shorter_search_phrase" else {"category": "home", "tags": [], "use_case": [], "material": [], "occasion": [], "target_activity": [], "style_tags": [], "search_query": "slow feeder dog bowl"}

    client._tool_call = fake
    assert (await client.extract_attributes("x"))["search_query"] == ["slow feeder dog bowl"]


async def test_a_failing_second_call_never_fails_the_product():
    from app import llm

    client = llm.GeminiLLMClient(api_key="k")

    async def fake(name, description, parameters, prompt, max_tokens):
        if name == "shorter_search_phrase":
            raise RuntimeError("rate limited")
        return {"category": "home", "tags": [], "use_case": [], "material": [], "occasion": [], "target_activity": [], "style_tags": [], "search_query": "slow feeder dog bowl"}

    client._tool_call = fake
    assert (await client.extract_attributes("x"))["search_query"] == ["slow feeder dog bowl"]
