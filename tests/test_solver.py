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
        run(solve_turnstile(tab, api_key="pk_test"))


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
        run(solve_turnstile(CdpTab(sitekey=None), api_key="pk_test"))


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
