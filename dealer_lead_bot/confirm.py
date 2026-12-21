"""Deciding whether the site actually accepted the lead.

Clicking submit proves nothing. This module gathers independent evidence and
only reports success when at least one strong signal is present:

  * a lead-shaped POST that returned 2xx          (network evidence)
  * navigation to a thank-you/confirmation URL    (routing evidence)
  * confirmation wording that was NOT on the page before we submitted (DOM
    evidence -- the "before" snapshot is what stops "Thank you for visiting
    our site" in a footer from counting)

Anything less is reported as submitted_unconfirmed, not as success.
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field

from playwright.sync_api import Page, Response

from . import patterns as pat
from .browser import same_site


@dataclass
class SubmissionWatcher:
    """Records lead-shaped POSTs while a submission is in flight."""

    page: Page
    homepage: str = ""
    posts: list[tuple[str, int]] = field(default_factory=list)
    _attached: bool = False

    def _is_lead_post(self, url: str) -> bool:
        """A POST only counts if it is plausibly the dealership's own lead sink."""
        if pat.THIRD_PARTY_NOISE_HOST.search(url):
            return False
        if not pat.LEAD_ENDPOINT.search(url):
            return False
        first_party = same_site(url, self.homepage) if self.homepage else True
        return first_party or bool(pat.LEAD_PROVIDER_HOST.search(url))

    def _on_response(self, resp: Response) -> None:
        try:
            if resp.request.method not in ("POST", "PUT"):
                return
            url = resp.url
            if self._is_lead_post(url):
                self.posts.append((url, resp.status))
        except Exception:
            pass

    def __enter__(self) -> "SubmissionWatcher":
        self.page.on("response", self._on_response)
        self._attached = True
        return self

    def __exit__(self, *exc) -> None:
        if self._attached:
            with contextlib.suppress(Exception):
                self.page.remove_listener("response", self._on_response)

    @property
    def successful_posts(self) -> list[str]:
        return [u for u, s in self.posts if 200 <= s < 400]


def snapshot_text(page: Page) -> str:
    """Visible text across the page and its frames, for before/after comparison."""
    parts: list[str] = []
    with contextlib.suppress(Exception):
        parts.append(page.inner_text("body"))
    with contextlib.suppress(Exception):
        for f in page.frames:
            if f is page.main_frame:
                continue
            with contextlib.suppress(Exception):
                parts.append(f.inner_text("body"))
    return "\n".join(parts)


def _new_confirmation_phrases(before: str, after: str) -> list[str]:
    """Confirmation wording present after submitting that was absent before."""
    before_hits = {m.group(0).strip().lower()
                   for m in pat.CONFIRMATION_TEXT.finditer(before)}
    out: list[str] = []
    for m in pat.CONFIRMATION_TEXT.finditer(after):
        phrase = m.group(0).strip()
        if phrase.lower() not in before_hits:
            out.append(phrase[:80])
    # De-duplicate while preserving order.
    seen, uniq = set(), []
    for p in out:
        k = p.lower()
        if k not in seen:
            seen.add(k)
            uniq.append(p)
    return uniq[:5]


def collect_evidence(page: Page, watcher: SubmissionWatcher,
                     url_before: str, text_before: str) -> list[str]:
    """Evidence that the submission was accepted. Empty list means unconfirmed."""
    evidence: list[str] = []

    for url in watcher.successful_posts:
        evidence.append(f"lead POST 2xx: {url[:120]}")

    if page.url != url_before and pat.CONFIRMATION_URL.search(page.url):
        evidence.append(f"confirmation url: {page.url[:120]}")

    text_after = snapshot_text(page)
    for phrase in _new_confirmation_phrases(text_before, text_after):
        evidence.append(f"new confirmation text: {phrase!r}")

    return evidence


def wait_for_outcome(page: Page, watcher: SubmissionWatcher, url_before: str,
                     text_before: str, timeout_ms: int = 20_000) -> list[str]:
    """Poll for confirmation for up to *timeout_ms*, returning as soon as found."""
    waited, step = 0, 1_500
    evidence: list[str] = []
    while waited < timeout_ms:
        page.wait_for_timeout(step)
        waited += step
        evidence = collect_evidence(page, watcher, url_before, text_before)
        if evidence:
            return evidence
    return evidence
