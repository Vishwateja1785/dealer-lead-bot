"""End-to-end run for one dealership homepage."""
from __future__ import annotations

import contextlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import BrowserContext, Page

from . import patterns as pat
from .browser import detect_wall, dismiss_overlays, goto, has_captcha, page_state
from .confirm import SubmissionWatcher, collect_evidence, snapshot_text, wait_for_outcome
from .config import LeadIdentity, RunConfig
from .discovery import find_inventory_page
from .forms import fill_form, find_submit, locate_inquiry_form, reveal
from .models import Outcome, RunResult
from .vdp import open_vehicle


def _slug(url: str) -> str:
    host = urlparse(url).netloc or url
    return re.sub(r"[^a-z0-9]+", "-", host.lower()).strip("-")


def _shot(page: Page, cfg: RunConfig, result: RunResult, name: str) -> None:
    """Save a screenshot. Artifacts are the evidence trail for every claim."""
    d = Path(cfg.artifacts_dir) / _slug(result.homepage)
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{name}.png"
    with contextlib.suppress(Exception):
        page.screenshot(path=str(p), full_page=False)
        result.screenshots.append(str(p))


def _normalise_homepage(url: str) -> str:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def run_one(ctx: BrowserContext, homepage: str, lead: LeadIdentity,
            cfg: RunConfig) -> RunResult:
    """Run the full homepage -> inventory -> VDP -> inquiry pipeline once."""
    homepage = _normalise_homepage(homepage)
    result = RunResult(homepage=homepage)
    t0 = time.time()
    page = ctx.new_page()

    try:
        # ---- 1. homepage ------------------------------------------------
        status = goto(page, homepage, cfg)
        html, text = page_state(page)
        result.platform = pat.fingerprint(html)
        result.log("homepage", f"status={status} url={page.url}", platform=result.platform)
        _shot(page, cfg, result, "01-homepage")

        wall = detect_wall(html, text, status)
        if wall == "bot_wall":
            result.outcome = Outcome.BLOCKED_BOT_PROTECTION
            result.error = "site refused the browser (bot protection)"
            return result
        if wall == "parked":
            result.outcome = Outcome.ERROR
            result.error = "domain is parked / not a dealership site"
            return result

        dismissed = dismiss_overlays(page)
        if dismissed:
            result.log("homepage.overlays", f"dismissed {dismissed}")

        # ---- 2. inventory ----------------------------------------------
        inv = find_inventory_page(page, homepage, cfg, result)
        if not inv:
            result.outcome = Outcome.NO_INVENTORY_PAGE
            _shot(page, cfg, result, "02-no-inventory")
            return result
        result.inventory_url = inv
        result.log("inventory", f"{inv} via {result.inventory_strategy}")
        _shot(page, cfg, result, "02-inventory")

        # ---- 3 & 4. vehicle + form, retried across several vehicles ------
        tried: set[str] = set()
        for attempt in range(1, cfg.max_vehicle_attempts + 1):
            if page.url != inv:
                with contextlib.suppress(Exception):
                    goto(page, inv, cfg)

            vehicle = open_vehicle(page, homepage, cfg, result, skip=tried)
            if not vehicle:
                result.log("vehicle", f"attempt {attempt}: no vehicle reachable")
                break
            tried.add(vehicle)
            result.vehicle_url = vehicle
            result.log("vehicle", f"attempt {attempt}: {vehicle}", title=result.vehicle_title)
            _shot(page, cfg, result, f"03-vehicle-attempt{attempt}")

            dismiss_overlays(page)
            target = locate_inquiry_form(page, cfg, result)
            if not target:
                result.log("form", f"attempt {attempt}: no inquiry form on this vehicle")
                continue

            result.form_strategy = f"{target.how}(score={target.score})"
            _shot(page, cfg, result, f"04-form-attempt{attempt}")

            filled = fill_form(target, lead, result)
            result.fields_filled = filled
            essential = ("email" in filled or "phone" in filled) and any(
                k in filled for k in ("first_name", "last_name", "full_name"))
            if not essential:
                result.log("form", f"attempt {attempt}: could not fill required fields")
                result.outcome = Outcome.FILL_FAILED
                continue
            _shot(page, cfg, result, f"05-filled-attempt{attempt}")

            if has_captcha(page):
                result.outcome = Outcome.BLOCKED_CAPTCHA
                result.error = "human-verification challenge on the inquiry form"
                result.log("captcha", "captcha present -- not attempting to solve it")
                _shot(page, cfg, result, "06-captcha")
                return result

            submit = find_submit(target)
            if submit is None:
                result.log("submit", f"attempt {attempt}: no submit control found")
                result.outcome = Outcome.FILL_FAILED
                continue

            if cfg.dry_run:
                result.outcome = Outcome.SUBMITTED_UNCONFIRMED
                result.error = "dry run: stopped before clicking submit"
                result.log("submit", "dry run -- form was filled but not submitted")
                return result

            # ---- submit and gather evidence ------------------------------
            # A consent banner that mounts late can sit on top of the submit
            # button and swallow the click, so clear overlays one last time.
            dismiss_overlays(page)
            reveal(submit)
            url_before = page.url
            text_before = snapshot_text(page)
            with SubmissionWatcher(page, homepage=homepage) as watcher:
                clicked = False
                try:
                    submit.click(timeout=8000)
                    clicked = True
                except Exception:
                    with contextlib.suppress(Exception):
                        submit.click(timeout=4000, force=True)
                        clicked = True
                if not clicked:
                    result.log("submit", "click intercepted; dispatching directly")
                    with contextlib.suppress(Exception):
                        submit.evaluate("e => e.click()")
                result.log("submit", "clicked submit")
                evidence = wait_for_outcome(page, watcher, url_before, text_before)
                result.lead_post_urls = [u for u, _ in watcher.posts]

            _shot(page, cfg, result, "06-after-submit")
            result.confirmation_evidence = evidence

            if evidence:
                result.outcome = Outcome.CONFIRMED
            elif has_captcha(page):
                result.outcome = Outcome.BLOCKED_CAPTCHA
                result.error = "captcha appeared on submit"
            else:
                result.outcome = Outcome.SUBMITTED_UNCONFIRMED
            return result

        # Fell out of the retry loop without submitting.
        if result.outcome is Outcome.ERROR:
            result.outcome = Outcome.NO_FORM if result.vehicle_url else Outcome.NO_VEHICLE
        return result

    except Exception as e:
        result.outcome = Outcome.ERROR
        result.error = f"{type(e).__name__}: {e}"[:300]
        _shot(page, cfg, result, "99-error")
        return result
    finally:
        result.duration_s = round(time.time() - t0, 1)
        _write_result(result, cfg)
        with contextlib.suppress(Exception):
            page.close()


def _write_result(result: RunResult, cfg: RunConfig) -> None:
    d = Path(cfg.artifacts_dir) / _slug(result.homepage)
    d.mkdir(parents=True, exist_ok=True)
    (d / "result.json").write_text(
        json.dumps(result.to_dict(), indent=2), encoding="utf-8")
