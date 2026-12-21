"""Homepage -> new-vehicle inventory listing page.

Three strategies, tried in order and each independently sufficient:

  1. link scan    -- score every anchor on the homepage, follow the best one
  2. url guesses  -- probe the handful of conventional inventory paths
  3. sitemap      -- parse /sitemap.xml for an inventory URL

Each candidate is *validated* by checking that the page it lands on actually
looks like a listing of new vehicles, so a wrong guess costs a page load rather
than the whole run.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from playwright.sync_api import Page

from . import patterns as pat
from .browser import goto, page_state, same_site
from .config import RunConfig
from .models import RunResult


@dataclass
class LinkCandidate:
    url: str
    text: str
    score: int
    why: str


def _normalise(href: str, base: str) -> str | None:
    if not href:
        return None
    href = href.strip()
    if href.startswith(("#", "javascript:", "mailto:", "tel:")):
        return None
    url = urljoin(base, href)
    return url if url.startswith("http") else None


def score_inventory_links(page: Page, homepage: str) -> list[LinkCandidate]:
    """Score every anchor on the page for 'is this the new-inventory page?'.

    Scoring is additive and transparent: the reason string on each candidate
    records exactly which signals fired, which is what the run log reports.
    """
    raw: list[tuple[str, str, bool]] = []
    with contextlib.suppress(Exception):
        raw = page.eval_on_selector_all(
            "a[href]",
            """els => els.map(e => [
                 e.getAttribute('href'),
                 (e.innerText || e.textContent || '').trim().slice(0, 60),
                 !!e.closest('nav, header, [role=navigation], .nav, .navigation, #nav, .menu')
               ])""",
        )

    # Dealer *group* sites routinely redirect a rooftop domain to another host
    # (bommaritochevrolet.com -> bommaritochevysouth.com). Comparing against the
    # URL we were given would then discard every link on the page we landed on,
    # so the reference is the document actually loaded.
    reference = page.url or homepage

    seen: set[str] = set()
    out: list[LinkCandidate] = []
    for href, text, in_nav in raw:
        url = _normalise(href, page.url)
        if not url or url in seen:
            continue
        seen.add(url)
        if not (same_site(url, reference) or same_site(url, homepage)):
            continue

        path = urlparse(url).path + ("?" + urlparse(url).query if urlparse(url).query else "")
        score, why = 0, []

        if pat.NEW_INVENTORY_HREF.search(path):
            score += 50
            why.append("href-pattern")
        if text and pat.NEW_INVENTORY_TEXT.match(text):
            score += 30
            why.append("text-pattern")
        # "New Vehicles" as a nav entry is the single most reliable signal.
        if in_nav:
            score += 15
            why.append("in-nav")
        # Prefer the listing root over a filtered variant. "Shop New Wagons"
        # is a valid inventory link but may hold no vehicles at all, so bare
        # /searchnew.aspx should outrank /searchnew.aspx?BodyType=Wagon.
        if re.search(r"(model|make|trim|/\d{4}/|page=[2-9])", path, re.I):
            score -= 10
            why.append("deep-filter")
        if "?" in path and re.search(
                r"(bodytype|body_style|model|make|trim|year|price|fueltype|drivetrain)",
                path, re.I):
            score -= 14
            why.append("query-filter")
        # Strong negatives: used/CPO/news/etc.
        if pat.NEW_INVENTORY_NEGATIVE.search(path) and not pat.NEW_INVENTORY_HREF.search(path):
            score -= 60
            why.append("negative-path")
        if text and pat.NEW_INVENTORY_NEGATIVE.search(text) and not pat.NEW_INVENTORY_TEXT.match(text):
            score -= 40
            why.append("negative-text")

        if score > 0:
            out.append(LinkCandidate(url=url, text=text or "", score=score, why=",".join(why)))

    out.sort(key=lambda c: (-c.score, len(c.url)))
    return out


def count_vdp_links(page: Page) -> int:
    """How many vehicle-details links this page exposes.

    This is the test for 'is this a listing page'. A real new-inventory page
    links to many VDPs; a marketing or model-overview page links to none.
    """
    try:
        hrefs = page.eval_on_selector_all(
            "a[href]", "els => els.map(e => e.getAttribute('href') || '')"
        )
    except Exception:
        return 0
    good = {
        h for h in hrefs
        if h and pat.VDP_HREF.search(h) and not pat.VDP_HREF_NEGATIVE.search(h)
    }
    return len(good)


def looks_like_new_listing(page: Page, html: str, text: str) -> tuple[bool, str]:
    """Validate a candidate inventory page. Returns (ok, reason)."""
    n = count_vdp_links(page)
    if n >= 4:
        # Guard against landing on the used-inventory page by mistake.
        head = text[:1500].lower()
        used_only = ("pre-owned" in head or "used" in head) and "new" not in head
        if used_only:
            return False, f"{n} vdp links but page reads as used inventory"
        return True, f"{n} vdp-like links"
    if n > 0 and re.search(r"\b(new (vehicle|car|inventory)|showroom)\b", text[:3000], re.I):
        return True, f"{n} vdp links + new-inventory wording"
    return False, f"only {n} vdp-like links"


def _try_candidate(page: Page, url: str, cfg: RunConfig) -> tuple[bool, str]:
    try:
        status = goto(page, url, cfg)
    except Exception as e:
        return False, f"nav error: {type(e).__name__}"
    if status and status >= 400:
        return False, f"http {status}"
    html, text = page_state(page)
    return looks_like_new_listing(page, html, text)


def find_inventory_page(page: Page, homepage: str, cfg: RunConfig,
                        result: RunResult) -> str | None:
    """Locate the new-vehicle listing page. Returns its URL, or None."""

    # ---- strategy 1: score the homepage's own links -----------------------
    candidates = score_inventory_links(page, homepage)
    result.log("discovery.candidates", f"{len(candidates)} scored links",
               top=[(c.score, c.text, c.url, c.why) for c in candidates[:5]])

    for cand in candidates[:5]:
        ok, why = _try_candidate(page, cand.url, cfg)
        result.log("discovery.try_link", f"{cand.url} -> {ok} ({why})", score=cand.score)
        if ok:
            result.inventory_strategy = f"link_scan(score={cand.score},{cand.why})"
            return page.url

    # ---- strategy 2: conventional URL paths -------------------------------
    # Build guesses against the host we actually landed on, after redirects.
    landed = page.url or homepage
    root = f"{urlparse(landed).scheme}://{urlparse(landed).netloc}"
    for guess in pat.INVENTORY_URL_GUESSES:
        url = root + guess
        ok, why = _try_candidate(page, url, cfg)
        result.log("discovery.try_guess", f"{url} -> {ok} ({why})")
        if ok:
            result.inventory_strategy = f"url_guess({guess})"
            return page.url

    # ---- strategy 3: sitemap ---------------------------------------------
    for sm in ("/sitemap.xml", "/sitemap_index.xml"):
        urls = _sitemap_inventory_urls(page, root + sm, landed)
        if not urls:
            continue
        result.log("discovery.sitemap", f"{sm}: {len(urls)} candidate urls", sample=urls[:5])
        for url in urls[:4]:
            ok, why = _try_candidate(page, url, cfg)
            result.log("discovery.try_sitemap", f"{url} -> {ok} ({why})")
            if ok:
                result.inventory_strategy = f"sitemap({sm})"
                return page.url

    return None


def _sitemap_inventory_urls(page: Page, sitemap_url: str, homepage: str) -> list[str]:
    """Pull inventory-looking <loc> entries out of a sitemap, following one
    level of sitemap-index nesting."""
    def fetch(u: str) -> str:
        try:
            r = page.request.get(u, timeout=20_000)
            return r.text() if r.ok else ""
        except Exception:
            return ""

    body = fetch(sitemap_url)
    if not body:
        return []
    locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body, re.I)

    # Nested index: follow children whose name hints at inventory.
    if "<sitemapindex" in body.lower():
        nested = [u for u in locs if re.search(r"(inventory|vehicle|new)", u, re.I)][:3]
        locs = []
        for n in nested:
            locs += re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", fetch(n), re.I)

    out, seen = [], set()
    for u in locs:
        if not same_site(u, homepage) or u in seen:
            continue
        path = urlparse(u).path
        if pat.NEW_INVENTORY_HREF.search(path) and not pat.VDP_HREF.search(path):
            seen.add(u)
            out.append(u)
    # Shortest paths first: those are listing roots rather than filtered views.
    out.sort(key=len)
    return out
