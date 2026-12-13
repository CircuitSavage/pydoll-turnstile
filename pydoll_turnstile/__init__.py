"""pydoll-turnstile: solve Cloudflare Turnstile on a pydoll tab via Peak.

Public API::

    from pydoll_turnstile import solve_turnstile, watch_turnstile
    await watch_turnstile(tab)          # before the page loads
    token = await solve_turnstile(tab, api_key="pk_...")
"""

from __future__ import annotations

from .peak import (
    DEFAULT_API_URL,
    TASK_CLOUDFLARE_5S,
    TASK_TURNSTILE,
    TASK_TURNSTILE_PROXYLESS,
    PeakClient,
    PeakError,
    build_solve_payload,
)
from .solver import (
    current_url,
    inject_token,
    read_sitekey,
    sitekey_from_src,
    solve_turnstile,
    watch_turnstile,
)

__version__ = "0.1.3"

__all__ = [
    "solve_turnstile",
    "read_sitekey",
    "watch_turnstile",
    "sitekey_from_src",
    "inject_token",
    "current_url",
    "PeakClient",
    "PeakError",
    "build_solve_payload",
    "DEFAULT_API_URL",
    "TASK_TURNSTILE",
    "TASK_TURNSTILE_PROXYLESS",
    "TASK_CLOUDFLARE_5S",
    "__version__",
]
