"""A spreadsheet cell that cannot run as a formula (CSV injection): text starting with = + - @ or a control character is prefixed with an apostrophe.
Seller names and product titles in the exports come from the outside world, so every cell goes through this."""


def cell(value) -> str:
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
