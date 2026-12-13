"""Unit tests that stub out the browser and the network.

Run with: pytest -q
"""

import asyncio
import re

import pytest

from pydoll_turnstile import PeakError, solve_turnstile
from pydoll_turnstile import peak, solver


def _extract_token(script):
    m = re.search(r'var token = "(.*?)";', script)
    return m.group(1) if m else None


class FakeTab:
    """Just enough of a pydoll tab for the solver."""

    def __init__(self, sitekey=None, url="https://protected.example/login"):
        self._sitekey = sitekey
        self._url = url
        self.injected = None

    async def execute_script(self, script):
        if "cf-turnstile-response" in script and "forEach" in script:
            self.injected = _extract_token(script)
            return True
        if "window.location.href" in script:
            return self._url
        return self._sitekey


def run(coro):
    return asyncio.run(coro)


def test_solves_and_injects(monkeypatch):
    class FakeClient:
        def __init__(self, api_key, api_url=None, proxy=None, timeout=180.0):
            pass

        def solve(self, sitekey, url, proxy=None, task_type="turnstiletask"):
            assert sitekey == "0x4AAAAAAABkMYinukE8nzKd"
            return "SOLVED-TOKEN"

    monkeypatch.setattr(solver, "PeakClient", FakeClient)

    tab = FakeTab(sitekey="0x4AAAAAAABkMYinukE8nzKd")
    token = run(solve_turnstile(tab, api_key="pk_test"))
    assert token == "SOLVED-TOKEN"
    assert tab.injected == "SOLVED-TOKEN"


def test_raises_when_no_sitekey():
    tab = FakeTab(sitekey=None)
    with pytest.raises(PeakError):
        run(solve_turnstile(tab, api_key="pk_test", sitekey_wait=0))


def test_read_sitekey_returns_none_when_absent():
    tab = FakeTab(sitekey=None)
    assert run(solver.read_sitekey(tab)) is None


def test_build_solve_payload_shape():
    body = peak.build_solve_payload(
        "0xSITEKEY", "https://x.example/", "http://u:p@h:1"
    )
    assert body == {
        "task_type": "turnstiletask",
        "url": "https://x.example/",
        "sitekey": "0xSITEKEY",
        "proxy": "http://u:p@h:1",
    }


def test_build_solve_payload_omits_proxy_when_absent():
    body = peak.build_solve_payload("0xSITEKEY", "https://x.example/")
    assert "proxy" not in body


def test_client_requires_api_key():
    with pytest.raises(PeakError):
        peak.PeakClient(api_key="")


def _cdp(value, type_="string"):
    """The Runtime.evaluate response shape pydoll's execute_script returns."""
    return {"id": 1, "result": {"result": {"type": type_, "value": value}}}


class CdpTab(FakeTab):
    """A tab that answers the way real pydoll does: with the CDP response."""

    async def execute_script(self, script):
        if "cf-turnstile-response" in script and "forEach" in script:
            self.injected = _extract_token(script)
            return _cdp(True, "boolean")
        if "window.location.href" in script:
            return _cdp(self._url)
        if self._sitekey is None:
            return {"id": 1, "result": {"result": {"type": "object", "subtype": "null", "value": None}}}
        return _cdp(self._sitekey)


def test_unwraps_cdp_response(monkeypatch):
    seen = {}

    class FakeClient:
        def __init__(self, api_key, api_url=None, proxy=None, timeout=180.0):
            pass

        def solve(self, sitekey, url, proxy=None, task_type="turnstiletask"):
            seen["sitekey"], seen["url"] = sitekey, url
            return "SOLVED-TOKEN"

    monkeypatch.setattr(solver, "PeakClient", FakeClient)

    tab = CdpTab(sitekey="0x4AAAAAAABkMYinukE8nzKd")
    assert run(solve_turnstile(tab, api_key="pk_test")) == "SOLVED-TOKEN"
    assert seen == {
        "sitekey": "0x4AAAAAAABkMYinukE8nzKd",
        "url": "https://protected.example/login",
    }
    assert tab.injected == "SOLVED-TOKEN"


def test_cdp_null_sitekey_raises():
    with pytest.raises(PeakError):
        run(solve_turnstile(CdpTab(sitekey=None), api_key="pk_test", sitekey_wait=0))


def test_value_handles_undefined_and_raw():
    assert solver._value({"id": 1, "result": {"result": {"type": "undefined"}}}) is None
    assert solver._value("raw") == "raw"
    assert solver._value(None) is None


def test_inject_token_reports_callback():
    assert run(solver.inject_token(CdpTab(), "T")) is True


def test_payload_without_proxy_uses_proxyless_task():
    body = peak.build_solve_payload("0xSITEKEY", "https://x.example/")
    assert body == {
        "task_type": "turnstiletaskproxyless",
        "sitekey": "0xSITEKEY",
        "url": "https://x.example/",
    }


def test_explicit_turnstiletask_without_proxy_falls_back():
    body = peak.build_solve_payload(
        "0xSITEKEY", "https://x.example/", task_type="turnstiletask"
    )
    assert body["task_type"] == "turnstiletaskproxyless"


def test_other_task_types_pass_through():
    body = peak.build_solve_payload(
        "0xSITEKEY", "https://x.example/", "http://u:p@h:1",
        task_type=peak.TASK_CLOUDFLARE_5S,
    )
    assert body["task_type"] == "cloudflare5stask"


def test_client_proxy_selects_proxied_task(monkeypatch):
    sent = {}
    client = peak.PeakClient("pk_test", proxy="http://u:p@h:1")

    def fake_post(payload):
        sent.update(payload)
        return {"success": True, "data": {"token": "T"}}

    monkeypatch.setattr(client, "_post", fake_post)
    assert client.solve("0xSITEKEY", "https://x.example/") == "T"
    assert sent["task_type"] == "turnstiletask"
    assert sent["proxy"] == "http://u:p@h:1"


# --- 0.1.3: widgets drawn with turnstile.render() ---------------------------

IFRAME_PATH = (
    "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/h/b/turnstile/"
    "f/av0/rch/xh3lz/0x4AAAAAAGSWI6OU6d73zgSI/auto/fbE/new/normal?lang=auto"
)
IFRAME_QUERY = (
    "https://challenges.cloudflare.com/turnstile/if/ov2/av0/abc/"
    "?sitekey=0x4AAAAAAABkMYinukE8nzKd&theme=light"
)


def test_sitekey_from_src_path_form():
    assert solver.sitekey_from_src(IFRAME_PATH) == "0x4AAAAAAGSWI6OU6d73zgSI"


def test_sitekey_from_src_query_form():
    assert solver.sitekey_from_src(IFRAME_QUERY) == "0x4AAAAAAABkMYinukE8nzKd"


def test_sitekey_from_src_test_keys_and_junk():
    assert (
        solver.sitekey_from_src(
            "https://challenges.cloudflare.com/x/rch/ab/1x00000000000000000000AA/auto"
        )
        == "1x00000000000000000000AA"
    )
    assert solver.sitekey_from_src("https://example.com/0x4AAAAAAGSWI6OU6d73zgSI/") is None
    assert solver.sitekey_from_src("https://challenges.cloudflare.com/turnstile/v0/api.js") is None
    assert solver.sitekey_from_src(None) is None
    assert solver.sitekey_from_src("") is None


def test_read_sitekey_parses_iframe_url():
    assert run(solver.read_sitekey(CdpTab(sitekey=IFRAME_PATH))) == "0x4AAAAAAGSWI6OU6d73zgSI"


def test_read_sitekey_rejects_url_without_key():
    tab = CdpTab(sitekey="https://challenges.cloudflare.com/turnstile/v0/api.js")
    assert run(solver.read_sitekey(tab)) is None


def test_read_sitekey_script_covers_every_source():
    js = solver._READ_SITEKEY_JS
    for needle in ("__ptWidgets", "data-sitekey", "getEntriesByType('resource')",
                   "initiatorType === 'iframe'", "__cfChlOpt"):
        assert needle in js
    # recorded render() calls win over the attribute scan
    assert js.index("__ptWidgets") < js.index("data-sitekey")


def test_scripts_avoid_the_word_pydoll_rejects():
    # pydoll raises InvalidScriptWithElement on a ReferenceError that names
    # "argument", so the scripts sent through execute_script stay clear of it.
    assert "argument" not in solver._READ_SITEKEY_JS
    assert "argument" not in solver._INJECT_TOKEN_BODY


class LateTab(CdpTab):
    """The widget shows up on the third look."""

    def __init__(self, appear_on=3):
        super().__init__(sitekey=None)
        self.looks = 0
        self.appear_on = appear_on

    async def execute_script(self, script):
        if "getEntriesByType" in script:
            self.looks += 1
            if self.looks >= self.appear_on:
                return _cdp(IFRAME_PATH)
        return await super().execute_script(script)


def test_read_sitekey_waits_for_a_late_widget():
    tab = LateTab()
    assert run(solver.read_sitekey(tab, wait=2, poll=0.01)) == "0x4AAAAAAGSWI6OU6d73zgSI"
    assert tab.looks == 3


def test_read_sitekey_checks_once_by_default():
    tab = LateTab()
    assert run(solver.read_sitekey(tab)) is None
    assert tab.looks == 1


def test_solve_passes_sitekey_wait_and_names_it_in_the_error():
    with pytest.raises(PeakError) as err:
        run(solve_turnstile(CdpTab(sitekey=None), api_key="pk_test", sitekey_wait=0.05))
    assert "0.05s" in str(err.value)


def test_explicit_sitekey_skips_the_lookup(monkeypatch):
    seen = {}

    class FakeClient:
        def __init__(self, api_key, api_url=None, proxy=None, timeout=180.0):
            pass

        def solve(self, sitekey, url, proxy=None, task_type=None):
            seen["sitekey"] = sitekey
            return "T"

    monkeypatch.setattr(solver, "PeakClient", FakeClient)
    tab = LateTab(appear_on=99)
    assert run(solve_turnstile(tab, api_key="pk_test", sitekey="0xGIVEN")) == "T"
    assert seen["sitekey"] == "0xGIVEN"
    assert tab.looks == 0


def test_inject_script_runs_recorded_render_callbacks():
    js = solver._INJECT_TOKEN_BODY
    assert "__ptWidgets" in js and "w.callback(token)" in js
    assert "data-callback" in js


def test_watch_script_wraps_render_without_trapping_window_turnstile():
    js = solver._WATCH_RENDER_JS
    assert "ts.render = function" in js
    assert "sitekey: p.sitekey, callback: p.callback" in js
    assert "defineProperty" not in js
    assert "window.top !== window" in js


class CommandTab:
    """Records DevTools commands the way a pydoll tab receives them."""

    def __init__(self, with_enable=True):
        self.sent = []
        if with_enable:
            self.enable_page_events = self._enable

    async def _enable(self):
        self.sent.append("Page.enable")

    async def _execute_command(self, command):
        self.sent.append(command["method"])
        self.last = command
        return {}


def test_watch_turnstile_enables_page_then_registers_script():
    pytest.importorskip("pydoll")
    tab = CommandTab()
    run(solver.watch_turnstile(tab))
    assert [str(m).split(".")[-1].lower().replace("_", "") for m in tab.sent] == [
        "enable",
        "addscripttoevaluateonnewdocument",
    ]
    assert tab.last["params"]["source"] == solver._WATCH_RENDER_JS


def test_watch_turnstile_sends_page_enable_itself_when_tab_has_no_helper():
    pytest.importorskip("pydoll")
    tab = CommandTab(with_enable=False)
    run(solver.watch_turnstile(tab))
    assert len(tab.sent) == 2
    assert "enable" in str(tab.sent[0]).lower()


def test_watch_turnstile_rejects_a_tab_without_devtools():
    pytest.importorskip("pydoll")
    with pytest.raises(PeakError):
        run(solver.watch_turnstile(object()))


def test_public_exports():
    import pydoll_turnstile as pt

    assert pt.__version__ == "0.1.3"
    for name in ("watch_turnstile", "sitekey_from_src", "read_sitekey", "solve_turnstile"):
        assert name in pt.__all__ and callable(getattr(pt, name))
