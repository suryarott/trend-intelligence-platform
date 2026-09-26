"""Shared slowapi Limiter instance.

Lives in its own module (not app/main.py) so routers can import `limiter`
to decorate specific routes (e.g. auth.py's tighter per-endpoint limits)
without a circular import — main.py imports the routers, so the routers
can't import the limiter back out of main.py.
"""

from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings

limiter = Limiter(key_func=get_remote_address, default_limits=[settings.rate_limit_default])
