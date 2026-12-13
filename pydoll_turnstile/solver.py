"""Solve Cloudflare Turnstile on a live pydoll tab via the Peak API.

pydoll drives Chrome over the DevTools Protocol with no webdriver, which is
why people reach for it against Cloudflare. When the browser still stalls on
the Turnstile widget, this reads the sitekey, gets a token from Peak, and
injects it so the form or navigation proceeds.

Everything is async to match pydoll. The Peak HTTP call runs in a worker
thread (``asyncio.to_thread``) so the event loop is never blocked. The
functions take any pydoll tab/page that exposes ``execute_script``.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Optional
from urllib.parse import unquote

from .peak import DEFAULT_API_URL, PeakClient, PeakError

# Looks for a Turnstile sitekey. Order: a turnstile.render() call recorded by
# watch_turnstile(), a data-sitekey attribute, an iframe the DOM can see, the
# widget iframe's entry in the resource timing list, a sitekey literal in the
# page source, then the managed-challenge options. turnstile.render() puts the
# iframe in a closed shadow root where selectors can't reach it, but Chrome
# still lists the frame's URL as a resource, and that URL holds the sitekey.
# Returns a bare sitekey or an iframe URL; sitekey_from_src() handles the URL.
_READ_SITEKEY_JS = r"""
var seen = window.__ptWidgets || [];
for (var i = seen.length - 1; i >= 0; i--) {
    if (seen[i] && seen[i].sitekey) { return String(seen[i].sitekey); }
}
var el = document.querySelector('[data-sitekey]');
if (el && el.getAttribute('data-sitekey')) { return el.getAttribute('data-sitekey'); }
var f = document.querySelector('iframe[src*="challenges.cloudflare.com"]');
if (f && f.getAttribute('src')) { return f.getAttribute('src'); }
try {
    var entries = performance.getEntriesByType('resource');
    for (var k = entries.length - 1; k >= 0; k--) {
        var e = entries[k];
        if (e.initiatorType === 'iframe' &&
            e.name.indexOf('challenges.cloudflare.com') !== -1) { return e.name; }
    }
} catch (err) {}
var m = (document.documentElement.outerHTML || '').match(
    /(?:sitekey|render)\s*[:=]\s*["']((?:0x|1x)[^"']+)["']/i);
if (m) { return m[1]; }
if (window.__cfChlOpt && window.__cfChlOpt.sitekey) {
    return String(window.__cfChlOpt.sitekey);
}
return null;
"""

# Script for watch_turnstile(). Runs before the page's own scripts and wraps
# turnstile.render so the sitekey and the success callback of an explicitly
# rendered widget are kept on the page. Those widgets carry no data-sitekey
# and no data-callback attribute.
_WATCH_RENDER_JS = r"""(function () {
  if (window.top !== window || window.__ptWatching) { return; }
  window.__ptWatching = true;
  window.__ptWidgets = [];
  var wrap = function (ts) {
    try {
      if (!ts || ts.__ptWrapped || typeof ts.render !== 'function') { return; }
      var render = ts.render;
      ts.render = function (container, params) {
        try {
          var p = params || {};
          window.__ptWidgets.push({ sitekey: p.sitekey, callback: p.callback });
        } catch (e) {}
        return render.apply(this, arguments);
      };
      ts.__ptWrapped = true;
    } catch (e) {}
  };
  // api.js refuses to start when "turnstile" is already a property of window,
  // so no setter trap. A script's load event fires before api.js runs the
  // site's onload callback, which is early enough to wrap render.
  var check = function () { try { wrap(window.turnstile); } catch (e) {} };
  document.addEventListener('load', check, true);
  document.addEventListener('readystatechange', check, true);
})();"""

# Injects a solved token: sets every cf-turnstile-response field, fires
# input/change so listeners react, and runs the success callback: the
# data-callback global, plus any callback passed to turnstile.render() that
# watch_turnstile() recorded.
# The token is embedded as a JSON literal in inject_token rather than passed
# as a parameter, since pydoll's execute_script takes none.
_INJECT_TOKEN_BODY = r"""
var fields = document.querySelectorAll(
    'input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"], ' +
    'input#cf-turnstile-response, [name="cf-turnstile-response"]');
if (!fields.length) {
    var holder = document.querySelector('.cf-turnstile') || document.body;
    var inp = document.createElement('input');
    inp.type = 'hidden';
    inp.name = 'cf-turnstile-response';
    holder.appendChild(inp);
    fields = [inp];
}
fields.forEach(function (f) {
    f.value = token;
    f.dispatchEvent(new Event('input', { bubbles: true }));
    f.dispatchEvent(new Event('change', { bubbles: true }));
});
var called = false;
document.querySelectorAll('[data-callback]').forEach(function (w) {
    var name = w.getAttribute('data-callback');
    try {
        if (name && typeof window[name] === 'function') {
            window[name](token);
            called = true;
        }
    } catch (e) {}
});
(window.__ptWidgets || []).forEach(function (w) {
    if (w && typeof w.callback === 'function') {
        try { w.callback(token); called = true; } catch (e) {}
    }
});
return called;
"""


def _value(result):
    """Unwrap what pydoll's execute_script returns.

    pydoll returns the CDP Runtime.evaluate response, shaped like
    ``{"id": 4, "result": {"result": {"type": "string", "value": ...}}}``.
    Walk down to the RemoteObject and return its ``value`` (``None`` for
    ``null`` / ``undefined``). Anything that is not a CDP response is
    returned unchanged, so a tab that hands back raw values works too.
    """
    node = result
    for _ in range(3):
        if isinstance(node, dict) and isinstance(node.get("result"), dict):
            node = node["result"]
        else:
            break
    if isinstance(node, dict) and "type" in node:
        return node.get("value")
    return result


async def _run_js(tab, script: str):
    return _value(await tab.execute_script(script))


_SRC_QUERY_RE = re.compile(r"[?&]sitekey=([^&#]+)")
_SRC_PATH_RE = re.compile(r"/([0-9]x[0-9A-Za-z_-]{16,})(?=[/?#]|$)")


def sitekey_from_src(src: Optional[str]) -> Optional[str]:
    """Pull the sitekey out of a Turnstile iframe URL.

    Cloudflare puts it in the path today
    (``.../turnstile/f/av0/rch/abcde/0x4AAAAAAA.../auto/...``). Older widgets
    used a ``?sitekey=`` parameter. Both forms are read.
    """
    if not src or "challenges.cloudflare.com" not in src:
        return None
    match = _SRC_QUERY_RE.search(src)
    if match:
        return unquote(match.group(1))
    match = _SRC_PATH_RE.search(src)
    return match.group(1) if match else None


def _clean_sitekey(value) -> Optional[str]:
    """Accept a bare sitekey or an iframe URL that holds one."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if "challenges.cloudflare.com" in value:
        return sitekey_from_src(value)
    return value or None


async def watch_turnstile(tab) -> None:
    """Record ``turnstile.render()`` calls on every page ``tab`` loads.

    Call it once on the tab, before the navigation that shows the widget.
    Sites that draw the widget from JavaScript pass the sitekey and the
    success callback to ``render``, so neither shows up as an attribute. With
    the watch in place ``solve_turnstile`` reads the sitekey from the recorded
    call and runs the recorded callback with the token.

    The script is registered through the DevTools command
    ``Page.addScriptToEvaluateOnNewDocument`` and stays active for the life
    of the tab.
    """
    try:
        from pydoll.commands import PageCommands
    except ImportError as exc:  # pragma: no cover - pydoll is the host library
        raise PeakError("watch_turnstile needs pydoll-python installed") from exc
    send = getattr(tab, "_execute_command", None) or getattr(
        tab, "execute_command", None
    )
    if send is None:
        raise PeakError(
            "watch_turnstile needs a pydoll tab that can send DevTools commands"
        )
    # Chrome ignores the script on a session where the Page domain is off.
    enable = getattr(tab, "enable_page_events", None)
    if enable is not None:
        await enable()
    else:
        await send(PageCommands.enable())
    await send(
        PageCommands.add_script_to_evaluate_on_new_document(source=_WATCH_RENDER_JS)
    )


async def read_sitekey(tab, wait: float = 0.0, poll: float = 0.25) -> Optional[str]:
    """Return the Turnstile sitekey on the current page, or None.

    ``wait`` is how many seconds to keep looking for a widget that loads
    late. The default checks once.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(wait, 0.0)
    while True:
        sitekey = _clean_sitekey(await _run_js(tab, _READ_SITEKEY_JS))
        if sitekey:
            return sitekey
        if loop.time() >= deadline:
            return None
        await asyncio.sleep(poll)


async def inject_token(tab, token: str) -> bool:
    """Inject a solved token into the page's Turnstile widget.

    Returns True when a success callback ran with the token: a
    ``data-callback`` function, or a ``turnstile.render()`` callback recorded
    by ``watch_turnstile``. False when the token went to the field(s) only.
    """
    script = "var token = " + json.dumps(token) + ";\n" + _INJECT_TOKEN_BODY
    return bool(await _run_js(tab, script))


async def current_url(tab) -> Optional[str]:
    try:
        href = await _run_js(tab, "return window.location.href")
    except Exception:
        return None
    return href if isinstance(href, str) else None


async def solve_turnstile(
    tab,
    api_key: Optional[str] = None,
    proxy: Optional[str] = None,
    sitekey: Optional[str] = None,
    url: Optional[str] = None,
    task_type: Optional[str] = None,
    api_url: Optional[str] = None,
    timeout: float = 180.0,
    sitekey_wait: float = 10.0,
) -> str:
    """Solve the Turnstile challenge on a pydoll ``tab``'s current page.

    Reads the sitekey from the page (unless ``sitekey`` is given), waiting up
    to ``sitekey_wait`` seconds for the widget to show up, asks Peak
    for a token, injects it, and returns the token. ``api_key`` defaults to
    the ``PEAK_API_KEY`` environment variable; ``url`` defaults to the tab's
    current URL. Pass ``proxy`` to mint the token from the browser's egress
    IP; omit it and Peak solves without one. ``task_type=None`` picks
    ``turnstiletask`` with a proxy and ``turnstiletaskproxyless`` without.

    Raises :class:`~pydoll_turnstile.peak.PeakError` on failure.
    """
    api_key = api_key or os.environ.get("PEAK_API_KEY")

    if sitekey is None:
        sitekey = await read_sitekey(tab, wait=sitekey_wait)
    if not sitekey:
        raise PeakError(
            "No Turnstile sitekey found on the page after "
            f"{sitekey_wait:g}s. Is the widget on this page? Pass sitekey= "
            "if you already know it."
        )

    if url is None:
        url = await current_url(tab)

    client = PeakClient(
        api_key, api_url=api_url or DEFAULT_API_URL, proxy=proxy, timeout=timeout
    )
    token = await asyncio.to_thread(client.solve, sitekey, url, proxy, task_type)
    await inject_token(tab, token)
    return token
