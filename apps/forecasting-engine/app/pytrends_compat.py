"""pytrends 4.9.2 (unmaintained) builds urllib3 retries with `method_whitelist=`, a name urllib3 2.0 renamed
to `allowed_methods` and removed. That used to force `urllib3<2.0` on this service, which blocked the urllib3
security fixes (12 known vulnerabilities in 1.26). This translates the old name so a current urllib3 works;
on urllib3 1.26.x (which accepts both names) it is a harmless pass-through. Call apply() before importing
pytrends. ponytail: delete when pytrends is replaced or fixed.
"""

from urllib3.util.retry import Retry


def apply() -> None:
    if getattr(Retry, "_method_whitelist_shim", False):
        return
    original = Retry.__init__

    def init(self, *args, method_whitelist=None, **kwargs):
        if method_whitelist is not None and "allowed_methods" not in kwargs:
            kwargs["allowed_methods"] = method_whitelist
        original(self, *args, **kwargs)

    Retry.__init__ = init
    Retry._method_whitelist_shim = True
