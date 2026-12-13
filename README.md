<a href="https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=pydoll-turnstile">
  <img src="https://raw.githubusercontent.com/CircuitSavage/pydoll-turnstile/master/assets/peak-banner.png" alt="Peak: a solver API for Cloudflare Turnstile and the 5-second challenge" width="100%">
</a>

# pydoll-turnstile

**pydoll-turnstile** solves Cloudflare Turnstile on a [pydoll](https://github.com/autoscrape-labs/pydoll) tab. It reads the sitekey, gets a token from Peak, and writes it into the widget so the protected form or navigation proceeds.

## Why

pydoll drives Chrome over the DevTools Protocol with no webdriver, and it ships its own Turnstile helper, `tab.expect_cloudflare_turnstile()`, which clicks the checkbox for you. On a clean residential IP that click is often enough.

On a datacenter IP it often isn't. The challenge renders, the click lands, and no token arrives, because Cloudflare scores the IP and the session before it scores the click. For those pages this package asks Peak for a token and injects it as the `cf-turnstile-response` value, then calls the widget's success callback.

## Powered by Peak

This package uses [Peak](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=pydoll-turnstile) to solve Turnstile.

- $0.90 per 1,000 successful Turnstile solves, down to $0.35 at volume
- A failed solve is not billed
- 1,000 free solves to start, no card

→ [Get your free API key](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=pydoll-turnstile) · [Docs](https://peak.fo/docs/turnstile?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=pydoll-turnstile) · [Pricing](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=pydoll-turnstile#pricing)

## Install

```bash
pip install pydoll-turnstile pydoll-python
```

Use 0.1.3 or later. Version 0.1.0 does not work with pydoll, 0.1.1 fails on every call made without a proxy, and 0.1.2 finds no sitekey on pages that draw the widget with `turnstile.render()` (see Troubleshooting).

## Quickstart

```python
import asyncio
import os
from pydoll.browser import Chrome
from pydoll_turnstile import solve_turnstile, watch_turnstile

os.environ["PEAK_API_KEY"] = "pk_your_api_key"


async def main():
    async with Chrome() as browser:
        tab = await browser.start()

        # Before the page loads: record turnstile.render() calls.
        await watch_turnstile(tab)
        await tab.go_to("https://protected.example/login")

        # Reads the sitekey, solves via Peak, injects the token.
        await solve_turnstile(tab)

        # the form / navigation can now proceed


asyncio.run(main())
```

## Widgets drawn with `turnstile.render()`

Many sites skip the `<div class="cf-turnstile" data-sitekey="...">` markup and call `turnstile.render(el, {sitekey, callback})` from their own JavaScript. Those pages have no `data-sitekey` and no `data-callback` attribute. Cloudflare puts the iframe in a closed shadow root, so a DOM query can't see it, and the success callback is a closure with no global name.

0.1.3 handles both halves:

- **Sitekey.** `read_sitekey` reads the widget iframe's URL from the browser's resource timing list (`performance.getEntriesByType('resource')`). The sitekey is a path segment of that URL. No setup needed.
- **Callback.** `await watch_turnstile(tab)` registers a script through `Page.addScriptToEvaluateOnNewDocument` that wraps `turnstile.render` and keeps each call's sitekey and callback. `solve_turnstile` then runs the site's own callback with the token. Call it once per tab, before `go_to`.

This runs against Peak's public test page, which draws its widgets with `render()`:

```python
import asyncio
import os
from pydoll.browser import Chrome
from pydoll_turnstile import solve_turnstile, watch_turnstile


async def main():
    async with Chrome() as browser:
        tab = await browser.start()
        await watch_turnstile(tab)
        await tab.go_to("https://peak.fo/demo/cloudflare-turnstile")

        token = await solve_turnstile(tab, api_key=os.environ["PEAK_API_KEY"])
        print(len(token))  # the page's token box is filled; Submit shows "Verified valid"


asyncio.run(main())
```

Without the watch the hidden `cf-turnstile-response` field still gets the token. A plain form post works. A page that waits for its callback, like the test page above, does not react.

## How it works

1. **Read the sitekey.** One `execute_script` call checks, in order: a `render()` call recorded by `watch_turnstile`, the `data-sitekey` attribute, the widget iframe's URL in the resource timing list, and a `0x...` literal in the page source. It polls for up to `sitekey_wait` seconds (10 by default) so a widget that loads late is still found.
2. **Solve via Peak.** `POST https://api.peak.fo/solve` with the sitekey and the tab's current URL. The call runs in a worker thread so the event loop stays free. Without a proxy the task is `turnstiletaskproxyless`. Pass `proxy=` to mint the token from your browser's egress IP, and the task becomes `turnstiletask`. Both bill the same rate.
3. **Inject the token.** `execute_script` sets every `cf-turnstile-response` field, fires `input`/`change`, calls the function named in the widget's `data-callback` attribute, and runs each `render()` callback the watch recorded.

## API

```python
await solve_turnstile(
    tab,                  # a pydoll tab with execute_script
    api_key=None,         # defaults to env PEAK_API_KEY
    proxy=None,           # optional http://user:pass@ip:port, forwarded to Peak
    sitekey=None,         # skip the page lookup when you know the key
    sitekey_wait=10.0,    # seconds to wait for the widget to show up
    url=None,             # defaults to the tab's current URL
    task_type=None,       # None follows the proxy: turnstiletask with one,
                          # turnstiletaskproxyless without
    timeout=180.0,
) -> str                  # the injected token
```

```python
await watch_turnstile(tab)             # once per tab, before go_to
await read_sitekey(tab, wait=0.0)      # sitekey or None; wait= polls for a late widget
await inject_token(tab, token)         # True when a success callback ran
sitekey_from_src(iframe_url)           # sitekey out of a Turnstile iframe URL
```

`current_url(tab)` is exposed too. `inject_token` returns `True` when a `data-callback` function or a recorded `render()` callback ran with the token, and `False` when it only filled the field.

The API key is read from `PEAK_API_KEY` by default; you can also pass it explicitly. Never hardcode a real key.

## Troubleshooting

Every failure raises `PeakError` with a string you can grep for. The last three cases raise nothing.

- **`PeakError: No Turnstile sitekey found on the page.` on 0.1.2, on a page that shows a widget.** The site draws it with `turnstile.render()`. 0.1.2 looked for a `data-sitekey` attribute and a sitekey literal in the HTML, and such a page has neither: the key sits in the URL of an iframe inside a closed shadow root. 0.1.3 reads that URL from the resource timing list. We checked it with pydoll 3.0.1 and headless Chrome on `https://peak.fo/demo/cloudflare-turnstile`: 0.1.2 raised this error, 0.1.3 read the sitekey in under a second and the page answered "Verified valid". Run `pip install -U pydoll-turnstile`.

- **`PeakError: Missing required fields: sitekey, url, proxy`** Versions before 0.1.2 sent `turnstiletask` on every call. Peak requires a proxy for that task, so each call without `proxy=` failed, and that includes the quickstart. 0.1.2 sends `turnstiletaskproxyless` when you pass no proxy, and an explicit `task_type="turnstiletask"` with no proxy falls back the same way. We checked it against pydoll 3.0.1 on a live Chrome with a real Peak solve: 752-character token, field filled, callback fired, 1.1 seconds. Run `pip install -U pydoll-turnstile`.
- **Every solve fails on 0.1.0.** pydoll's `execute_script` returns the whole CDP response (`{"id": ..., "result": {"result": {"value": ...}}}`). Version 0.1.0 unwrapped one level too few and sent that dictionary to Peak as the sitekey and the URL. 0.1.1 fixes the unwrap; it was checked against pydoll 3.0.1 on a live Chrome. Run `pip install -U pydoll-turnstile`.
- **`PeakError: No Turnstile sitekey found on the page after 10s.`** No widget loaded within `sitekey_wait`. Check that the tab is on the page that shows the widget and that the widget isn't waiting on a click or a scroll. Raise `sitekey_wait=` for a slow page, or pass `sitekey=`. [How to find a Cloudflare Turnstile sitekey](https://blog.peak.fo/how-to-find-a-cloudflare-turnstile-sitekey/) shows where sites hide it.
- **`PeakError: No Peak API key.`** Neither `api_key=` nor `PEAK_API_KEY` held a key. Keys start with `pk_`; the free one comes from the [dashboard](https://peak.fo/?utm_source=github&utm_medium=readme&utm_campaign=packages&utm_content=pydoll-turnstile).
- **`PeakError: Peak request failed: ...`** The HTTPS call to `api.peak.fo` failed on your side: DNS, TLS, a firewall, or the `timeout=`. The `proxy=` argument is forwarded to Peak for the solve and is not used for this call. `urllib` does honour an `HTTPS_PROXY` variable in the environment.
- **`PeakError:` followed by Peak's own reason, or `Peak solve failed`.** Peak answered with `success: false`. The usual causes are an unknown key, an empty balance, a sitekey that does not belong to the page URL, or a `proxy=` Peak could not connect through. The [Cloudflare Turnstile error codes](https://blog.peak.fo/cloudflare-turnstile-error-codes/) post covers the widget-side codes (110200, 300030, 600010 and the rest).
- **The token came back and the form still does nothing.** The field is filled, but the site passed a closure to `turnstile.render({callback: ...})`, and a closure has no global name to call. Call `await watch_turnstile(tab)` before `go_to` so the package records that closure and runs it. The watch has to be in place before the page loads; on a page that is already open, reload after calling it. [cf-turnstile-response is empty](https://blog.peak.fo/cf-turnstile-response-empty/) and [the cf-turnstile-response token explained](https://blog.peak.fo/the-cf-turnstile-response-token-explained/) cover the field.
- **The submit returns 403 or the form page again.** The site refused the token. A token works once and expires 300 seconds after Cloudflare issues it. Pass `proxy=` with the browser's own egress so Peak mints the token from the address that submits it. [Cloudflare Turnstile 403](https://blog.peak.fo/cloudflare-turnstile-403-scraper-fix/) walks through the refusal.
- **The page shows "Just a moment..." and has no widget.** That page is the managed 5-second challenge, a separate check from the Turnstile widget. It wants a `cf_clearance` cookie, and this package injects widget tokens. [Turnstile token vs cookie](https://blog.peak.fo/cloudflare-turnstile-token-vs-cookie/) explains the difference, and [the Cloudflare 5-second challenge explained](https://blog.peak.fo/the-cloudflare-5-second-challenge-explained/) covers the interstitial.

Two longer reads: [How to scrape Cloudflare-protected sites without getting blocked](https://blog.peak.fo/how-to-scrape-cloudflare-protected-sites-without-getting-blocked/) and the [2026 Turnstile developer guide](https://blog.peak.fo/how-to-solve-cloudflare-turnstile-in-2026-dev-guide/).

## Related

Other CDP and browser wrappers for the same API: [nodriver-turnstile](https://github.com/CircuitSavage/nodriver-turnstile) · [drissionpage-turnstile](https://github.com/CircuitSavage/drissionpage-turnstile) · [patchright-turnstile](https://github.com/CircuitSavage/patchright-turnstile) · [playwright-turnstile](https://github.com/CircuitSavage/playwright-turnstile) · [camoufox-turnstile](https://github.com/CircuitSavage/camoufox-turnstile) · [selenium-turnstile](https://github.com/CircuitSavage/selenium-turnstile) · [botasaurus-turnstile](https://github.com/CircuitSavage/botasaurus-turnstile) · [puppeteer-extra-plugin-turnstile](https://github.com/CircuitSavage/puppeteer-extra-plugin-turnstile) · [crawlee-turnstile](https://github.com/CircuitSavage/crawlee-turnstile). No browser: [cloudscraper-turnstile](https://github.com/CircuitSavage/cloudscraper-turnstile) · [turnstile-curl](https://github.com/CircuitSavage/turnstile-curl) · [scrapy-turnstile](https://github.com/CircuitSavage/scrapy-turnstile) · [scrapling-turnstile](https://github.com/CircuitSavage/scrapling-turnstile). Agents: [browser-use-turnstile](https://github.com/CircuitSavage/browser-use-turnstile) · [crewai-turnstile](https://github.com/CircuitSavage/crewai-turnstile) · [langchain-turnstile](https://github.com/CircuitSavage/langchain-turnstile). Full list in [awesome-turnstile-solvers](https://github.com/CircuitSavage/awesome-turnstile-solvers).

[cloudflare-turnstile-reversed](https://github.com/CircuitSavage/cloudflare-turnstile-reversed) documents the challenge flow, the widget parameters and the fingerprinting the widget runs before it hands out a token.

## Legitimate use

For automation, QA, and scraping public data you are allowed to access. Respect each target's Terms of Service and robots directives, and do not use this for credential stuffing or other abuse. Not affiliated with Cloudflare or the pydoll project.

## License

MIT. See [LICENSE](./LICENSE).
