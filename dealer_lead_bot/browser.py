"""Browser lifecycle and page-level helpers.

Deliberately plain: a standard Chromium/Chrome context with no fingerprint
patching. Sites that refuse automated browsers are reported as blocked rather
than worked around.
"""
from __future__ import annotations

import contextlib
import re
from typing import Iterator

from playwright.sync_api import Browser, BrowserContext, Page, sync_playwright

from .config import RunConfig
from . import patterns as pat


@contextlib.contextmanager
def browser_context(cfg: RunConfig) -> Iterator[BrowserContext]:
    """Yield a configured browser context, closing everything afterwards."""
    with sync_playwright() as p:
        launch: dict = {"headless": cfg.headless}
        browser: Browser | None = None
        if cfg.channel:
            try:
                browser = p.chromium.launch(channel=cfg.channel, **launch)
            except Exception:
                browser = None  # fall back to the bundled build
        if browser is None:
            browser = p.chromium.launch(**launch)

        ctx = browser.new_context(
            viewport={"width": cfg.viewport[0], "height": cfg.viewport[1]},
            locale="en-US",
            timezone_id="America/Chicago",
            ignore_https_errors=True,   # several dealer sites have broken cert chains
        )
        ctx.set_default_timeout(cfg.action_timeout_ms)
        ctx.set_default_navigation_timeout(cfg.nav_timeout_ms)
        try:
            yield ctx
        finally:
            with contextlib.suppress(Exception):
                ctx.close()
            with contextlib.suppress(Exception):
                browser.close()


def goto(page: Page, url: str, cfg: RunConfig) -> int | None:
    """Navigate and let client-side rendering settle. Returns the HTTP status."""
    resp = page.goto(url, wait_until="domcontentloaded", timeout=cfg.nav_timeout_ms)
    with contextlib.suppress(Exception):
        page.wait_for_load_state("networkidle", timeout=cfg.settle_ms * 2)
    page.wait_for_timeout(cfg.settle_ms)
    return resp.status if resp else None


def page_state(page: Page) -> tuple[str, str]:
    """Return (html, visible_text) defensively -- some pages tear down mid-read."""
    html = text = ""
    with contextlib.suppress(Exception):
        html = page.content()
    with contextlib.suppress(Exception):
        text = page.inner_text("body")
    return html, text


def detect_wall(html: str, text: str, status: int | None) -> str | None:
    """Classify a page we could not use: bot wall, parked domain, or neither."""
    blob = f"{text}\n{html[:60_000]}"
    if pat.matches_any(blob, pat.PARKED_MARKERS):
        return "parked"
    hit = pat.matches_any(blob, pat.BOT_WALL_MARKERS)
    if hit:
        return "bot_wall"
    # A 403/429 with almost no markup is a refusal even without a known marker.
    if status in (401, 403, 429) and len(html) < 20_000:
        return "bot_wall"
    return None


def has_captcha(page: Page) -> bool:
    """True if a human-verification widget is present on the page or its frames."""
    for sel in pat.CAPTCHA_SELECTORS:
        with contextlib.suppress(Exception):
            el = page.query_selector(sel)
            if el and el.is_visible():
                return True
    return False


# One scan per frame instead of per-element round trips. An arbitrary cap on
# the candidate list is what previously hid a visible "Deny marketing cookies"
# button behind 60 unrelated controls spread across seven frames.
_OVERLAY_SCAN_JS = r"""
() => {
  const sel = 'button, a[role=button], [class*=cookie] button, [id*=cookie] button,'
            + ' [class*=consent] button, [class*=gdpr] button, [aria-label*=close i]';
  const out = [];
  let i = 0;
  document.querySelectorAll(sel).forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) return;
    if (getComputedStyle(el).visibility === 'hidden') return;
    const label = ((el.innerText || el.getAttribute('aria-label') || '')
                    .trim().replace(/\s+/g, ' '));
    if (!label || label.length > 36) return;
    const key = 'ov' + (i++);
    el.setAttribute('data-dlb-overlay', key);
    out.push([key, label]);
  });
  return out;
}
"""


def dismiss_overlays(page: Page) -> list[str]:
    """Close cookie/consent banners that would otherwise intercept our clicks.

    Consent managers often render in an iframe and can mount late, so every
    frame is scanned. Where a banner offers both, declining is preferred over
    accepting, per the privacy-preserving default.
    """
    dismissed: list[str] = []

    frames = [page.main_frame]
    with contextlib.suppress(Exception):
        frames = list(page.frames)

    scored: list[tuple[int, object, str]] = []
    for fr in frames[:12]:
        try:
            labelled = fr.evaluate(_OVERLAY_SCAN_JS)
        except Exception:
            continue
        for key, label in labelled:
            if not pat.CONSENT_DISMISS_TEXT.match(label):
                continue
            rank = 0 if pat.CONSENT_PREFER.search(label) else 1
            with contextlib.suppress(Exception):
                el = fr.query_selector(f'[data-dlb-overlay="{key}"]')
                if el:
                    scored.append((rank, el, label))

    scored.sort(key=lambda t: t[0])
    for _, el, label in scored:
        try:
            el.click(timeout=2500)
            dismissed.append(label)
            page.wait_for_timeout(400)
        except Exception:
            continue
        if len(dismissed) >= 3:
            break
    return dismissed


def same_site(url: str, homepage: str) -> bool:
    """True if *url* is on the same registrable-ish host as *homepage*."""
    def host(u: str) -> str:
        m = re.match(r"https?://([^/]+)", u, re.I)
        return (m.group(1) if m else "").lower().removeprefix("www.")

    a, b = host(url), host(homepage)
    if not a or not b:
        return False
    return a == b or a.endswith("." + b) or b.endswith("." + a)
