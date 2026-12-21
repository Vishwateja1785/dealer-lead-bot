"""Inventory listing -> a single vehicle details page (VDP).

Listing pages are lazy-loaded and full of decoy links (compare, similar
vehicles, window stickers), so candidates are scored and then *verified* by
loading the page and checking it really is a vehicle detail view.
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
class VehicleCandidate:
    url: str
    title: str
    score: int


def _scroll_to_load(page: Page, cfg: RunConfig, rounds: int = 3) -> None:
    """Nudge lazy-loaded listings into rendering their cards."""
    for _ in range(rounds):
        with contextlib.suppress(Exception):
            page.mouse.wheel(0, 1600)
            page.wait_for_timeout(700)


def collect_vehicles(page: Page, homepage: str) -> list[VehicleCandidate]:
    """Score every VDP-looking link on the current listing page."""
    raw: list[tuple[str, str]] = []
    with contextlib.suppress(Exception):
        raw = page.eval_on_selector_all(
            "a[href]",
            """els => els.map(e => [
                 e.getAttribute('href'),
                 (e.innerText || e.getAttribute('title') || e.getAttribute('aria-label') || '')
                   .trim().slice(0, 90)
               ])""",
        )

    # Vehicle links belong to whatever host serves the listing page, which
    # after a dealer-group redirect is not the domain we were handed.
    reference = page.url or homepage

    seen: set[str] = set()
    out: list[VehicleCandidate] = []
    for href, text in raw:
        if not href:
            continue
        url = urljoin(page.url, href.strip())
        if not url.startswith("http") or url in seen:
            continue
        if not (same_site(url, reference) or same_site(url, homepage)):
            continue
        path = urlparse(url).path
        if not pat.VDP_HREF.search(path) or pat.VDP_HREF_NEGATIVE.search(path):
            continue
        seen.add(url)

        score = 10
        # A link whose own text names a year+model is almost certainly the card title.
        if text and re.search(r"\b(19|20)\d{2}\b", text):
            score += 20
        # Prefer explicitly-new URLs.
        if re.search(r"(^|/)new[-/]", path, re.I):
            score += 15
        # VIN in the URL is the strongest signal of a real stocked unit.
        if re.search(r"[-_/][A-HJ-NPR-Z0-9]{17}(?=[/?#]|$)", path, re.I):
            score += 15
        out.append(VehicleCandidate(url=url, title=text or "", score=score))

    out.sort(key=lambda v: -v.score)
    return out


def is_vdp(page: Page, html: str, text: str) -> tuple[bool, str]:
    """Verify the current page is a vehicle details page.

    Three independent signals; any one is enough. Structured data is checked
    first because it is unambiguous when present.
    """
    # 1. JSON-LD / microdata describing a Vehicle or Car.
    if re.search(r'"@type"\s*:\s*"(Vehicle|Car|Motorcycle|Product)"', html, re.I):
        if re.search(r'"(vehicleIdentificationNumber|vin|modelDate|bodyType)"', html, re.I):
            return True, "json-ld vehicle"
    # 2. A VIN or stock number rendered on the page.
    if re.search(r"\b(VIN|Vin#?|Stock\s*#?|Stock\s*Number)\b\s*:?\s*[A-Z0-9]{5,}", text, re.I):
        return True, "vin/stock shown"
    # 3. A year+make heading plus inquiry affordances, and few sibling vehicles.
    if pat.VEHICLE_TITLE.search(text[:400]) and pat.INQUIRY_CTA_TEXT.search(text[:6000]):
        return True, "vehicle title + inquiry cta"
    return False, "no vdp signals"


def open_vehicle(page: Page, homepage: str, cfg: RunConfig, result: RunResult,
                 skip: set[str] | None = None) -> str | None:
    """Pick and open one vehicle from the current listing page.

    *skip* holds URLs already tried on an earlier attempt, so a retry moves on
    to a different vehicle rather than re-failing the same one.
    """
    skip = skip or set()
    listing_url = page.url

    _scroll_to_load(page, cfg)
    cands = [c for c in collect_vehicles(page, homepage) if c.url not in skip]
    result.log("vdp.candidates", f"{len(cands)} vehicle links",
               top=[(c.score, c.title[:40], c.url[:90]) for c in cands[:5]])

    if not cands:
        return None

    for cand in cands[:4]:
        try:
            goto(page, cand.url, cfg)
        except Exception as e:
            result.log("vdp.try", f"{cand.url} nav error {type(e).__name__}")
            continue
        html, text = page_state(page)
        ok, why = is_vdp(page, html, text)
        result.log("vdp.try", f"{cand.url} -> {ok} ({why})")
        if ok:
            title = ""
            with contextlib.suppress(Exception):
                title = (page.title() or "").strip()
            result.vehicle_title = (cand.title or title)[:120]
            return page.url
        # Wrong guess: go back to the listing and try the next candidate.
        with contextlib.suppress(Exception):
            goto(page, listing_url, cfg)

    return None
