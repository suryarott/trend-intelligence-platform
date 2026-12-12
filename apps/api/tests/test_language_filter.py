"""The language filter in ingestion (app/ingestion/common.py) gives the same answer for the same text on every run.

langdetect samples at random unless seeded: before 2026-12-12 this borderline sentence came back Afrikaans on 39 of 50 calls and
English on the rest, so the same post could be embedded on one run and dropped on the next (PR #109's evidence)."""

import langdetect

import app.ingestion.common  # noqa: F401 — importing it seeds langdetect

BORDERLINE = "Shoppers keep asking about namaad3d1aa trail running shoes number 0"


def test_the_same_text_gets_the_same_language_every_time():
    assert len({langdetect.detect(BORDERLINE) for _ in range(50)}) == 1


def test_plain_english_and_hindi_are_still_told_apart():
    assert langdetect.detect("Shoppers keep asking about trail running shoes this winter") == "en"
    assert langdetect.detect("दिवाली के लिए सस्ते दीये कहाँ मिलेंगे") == "hi"
