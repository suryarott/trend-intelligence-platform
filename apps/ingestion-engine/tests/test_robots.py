"""app/robots.py: RFC 9309 robots.txt, the cases urllib.robotparser gets wrong (repeated `User-agent: *` groups)."""

from app.robots import Robots

# Shaped like Flipkart's robots.txt (read 2026-11-01): `User-agent: *` repeated, the search rule in a later group.
FLIPKART = """User-agent: Mediapartners-Google
Allow: /

User-agent: *
Disallow: /reviews/
Disallow: */~cs-*

# more groups for everyone
User-agent: *
Disallow: /checkout/

User-agent: Googlebot
User-agent: *
Disallow: /search?
Sitemap: https://www.flipkart.com/sitemap.xml
"""


def test_repeated_star_groups_are_combined():
    rp = Robots(FLIPKART)
    assert not rp.can_fetch("*", "https://www.flipkart.com/search?q=kurti")
    assert rp.can_fetch("*", "https://www.flipkart.com/womens-kurtas-kurtis/pr?sid=clo,cfv,cib,rkt")
    assert not rp.can_fetch("*", "https://www.flipkart.com/reviews/ITM123")
    assert not rp.can_fetch("*", "https://www.flipkart.com/kurta/~cs-abc/pr?sid=clo")
    assert rp.can_fetch("Mediapartners-Google/2.1", "https://www.flipkart.com/search?q=kurti")  # its own group, not `*`
    assert not rp.can_fetch("googlebot", "https://www.flipkart.com/search?q=kurti")
    assert rp.can_fetch("googlebot", "https://www.flipkart.com/reviews/ITM123")  # a specific group replaces `*`


def test_longest_match_wins_and_allow_wins_a_tie():
    rp = Robots("User-agent: *\nDisallow: /shop\nAllow: /shop/new\nDisallow: /x\nAllow: /x\nDisallow: /*.json$\n")
    assert rp.can_fetch("*", "https://a.com/shop/new/1") and not rp.can_fetch("*", "https://a.com/shop/old")
    assert rp.can_fetch("*", "https://a.com/x")
    assert not rp.can_fetch("*", "https://a.com/products.json") and rp.can_fetch("*", "https://a.com/products.json?limit=250")


def test_empty_file_and_empty_disallow_allow_everything():
    assert Robots("").can_fetch("*", "https://a.com/anything?q=1")
    assert Robots("User-agent: *\nDisallow:\n").can_fetch("*", "https://a.com/cart")
