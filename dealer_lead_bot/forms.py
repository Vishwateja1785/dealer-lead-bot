"""Finding, filling and submitting the inquiry form on a VDP.

The hard parts, in the order they bite:
  * the form is often behind a "Check Availability" button, in a modal
  * it is sometimes inside an iframe (third-party lead providers)
  * field names are inconsistent, so fields are classified from every label
    source available rather than from `name` alone
  * several CTAs look like inquiry forms but are finance or trade-in forms,
    which must not be filled in with a test lead
"""
from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass, field as dc_field

from playwright.sync_api import ElementHandle, Frame, Page

from . import patterns as pat
from .browser import dismiss_overlays
from .config import LeadIdentity, RunConfig
from .models import RunResult

# Inputs we are willing to type into.
TEXTISH = ("text", "email", "tel", "number", "search", "url", None, "")


@dataclass
class FormTarget:
    frame: Frame
    form: ElementHandle
    score: int
    how: str
    fields: dict[str, ElementHandle] = dc_field(default_factory=dict)


# ---------------------------------------------------------------- descriptors

_DESCRIPTOR_JS = r"""
el => {
  const bits = [];
  const push = v => { if (v) bits.push(String(v)); };
  push(el.getAttribute('name'));
  push(el.getAttribute('id'));
  push(el.getAttribute('placeholder'));
  push(el.getAttribute('aria-label'));
  push(el.getAttribute('autocomplete'));
  push(el.getAttribute('data-name'));
  push(el.getAttribute('title'));
  // label[for=id]
  const id = el.getAttribute('id');
  if (id) {
    const esc = (window.CSS && CSS.escape) ? CSS.escape(id) : id;
    const l = document.querySelector('label[for="' + esc + '"]');
    if (l) push(l.innerText);
  }
  // wrapping <label>
  const w = el.closest('label');
  if (w) push(w.innerText);
  // aria-labelledby
  const ab = el.getAttribute('aria-labelledby');
  if (ab) ab.split(/\\s+/).forEach(x => {
    const n = document.getElementById(x); if (n) push(n.innerText);
  });
  return bits.join(' | ').slice(0, 300);
}
"""


def describe(el: ElementHandle) -> str:
    try:
        return el.evaluate(_DESCRIPTOR_JS) or ""
    except Exception:
        return ""


def classify(descriptor: str, input_type: str | None, tag: str) -> str | None:
    """Map a field descriptor to one of our known field kinds."""
    if pat.FIELD_SKIP.search(descriptor):
        return None
    if input_type == "email":
        return "email"
    if input_type == "tel":
        return "phone"
    if tag == "textarea":
        return "comments"
    for kind, rx in pat.FIELD_PATTERNS:
        if re.search(rx, descriptor, re.I):
            return kind
    return None


# ------------------------------------------------------------- form discovery

def _scopes(page: Page) -> list[Frame]:
    """The main frame plus any iframes, which is where third-party lead forms live."""
    out = [page.main_frame]
    with contextlib.suppress(Exception):
        for f in page.frames:
            if f is not page.main_frame:
                out.append(f)
    return out


def _score_form(frame: Frame, form: ElementHandle) -> tuple[int, dict[str, ElementHandle]]:
    """Score a <form> on how much it looks like a vehicle inquiry form."""
    try:
        if not form.is_visible():
            return -1, {}
    except Exception:
        return -1, {}

    fields: dict[str, ElementHandle] = {}
    try:
        els = form.query_selector_all("input, textarea, select")
    except Exception:
        return -1, {}

    n_visible = 0
    for el in els[:60]:
        try:
            tag = (el.evaluate("e => e.tagName") or "").lower()
            itype = (el.get_attribute("type") or "").lower() or None
            if itype in ("hidden", "submit", "button", "image", "reset"):
                continue
            if not el.is_visible():
                continue
            n_visible += 1
            kind = classify(describe(el), itype, tag)
            if kind and kind not in fields:
                fields[kind] = el
        except Exception:
            continue

    has_name = any(k in fields for k in ("first_name", "last_name", "full_name"))
    if "email" not in fields and "phone" not in fields:
        return -1, fields
    if not has_name:
        return -1, fields

    # Scoring is driven by the form's OWN fields. Ambient page copy is only a
    # tie-breaker: a legitimate inquiry modal sits next to payment calculators
    # and carries TCPA consent text ("contact me with offers ... Reply STOP"),
    # and weighting that text heavily scored real forms into the negative.
    score = 40
    score += 20 if "email" in fields else 0
    score += 10 if "phone" in fields else 0
    score += 10 if "comments" in fields else 0
    score += 5 if "zip" in fields else 0

    # Decisive signal: does this form itself ask for finance/trade details?
    own_fields_text = " ".join(
        describe(el) for el in els[:30]
        if (el.get_attribute("type") or "").lower() not in ("hidden", "submit", "button")
    )
    if re.search(r"(down[-_ ]?payment|trade[-_ ]?in|credit[-_ ]?score|annual[-_ ]?income"
                 r"|employer|ssn|social[-_ ]?security|co-?applicant|monthly[-_ ]?payment)",
                 own_fields_text, re.I):
        score -= 45

    ctx = ""
    with contextlib.suppress(Exception):
        ctx = (form.evaluate(
            "e => ((e.closest('section,div,aside,dialog')||e).innerText||'').slice(0,600)") or "")
    inquiry_signals = re.search(
        r"(check\s+availability|confirm\s+availability|about\s+this\s+vehicle"
        r"|this\s+vehicle|vin\b|stock\s*#|e-?price|interested\s+in|inquir)", ctx, re.I)
    if inquiry_signals:
        score += 20
    elif re.search(r"(contact|quote|more\s+info|message)", ctx, re.I):
        score += 10
    # A promotional capture popup ("$250 OFF -- Not Interested") has no vehicle
    # context at all; that absence, not the promo wording alone, is the signal.
    if pat.PROMO_FORM_CONTEXT.search(ctx) and not inquiry_signals:
        score -= 30
    # A giant form is a credit application, not an inquiry.
    if n_visible > 14:
        score -= 25
    return score, fields


# Plenty of lead forms are React/Vue components with no <form> element at all,
# so searching only for <form> silently misses them. This finds a visible email
# or phone input and climbs to the nearest ancestor that also holds a name field
# and a button -- i.e. the container a human would recognise as the form.
_PSEUDO_FORM_JS = r"""
() => {
  const visible = el => el.getClientRects().length > 0 &&
                        getComputedStyle(el).visibility !== 'hidden';
  const seeds = Array.from(document.querySelectorAll(
      'input[type=email], input[type=tel], input[name*=email i], input[id*=email i]'))
    .filter(visible);
  const keys = [];
  let n = 0;
  for (const seed of seeds) {
    let node = seed;
    for (let depth = 0; depth < 8 && node && node.parentElement; depth++) {
      node = node.parentElement;
      if (node.tagName === 'FORM') break;           // real <form>: handled already
      const inputs = node.querySelectorAll('input:not([type=hidden])');
      const buttons = node.querySelectorAll('button, input[type=submit], [role=button]');
      if (inputs.length >= 2 && buttons.length >= 1) {
        if (!node.hasAttribute('data-dlb-form')) {
          const key = 'pf' + (n++);
          node.setAttribute('data-dlb-form', key);
          keys.push(key);
        }
        break;
      }
    }
  }
  return keys;
}
"""


def _pseudo_forms(frame: Frame) -> list[ElementHandle]:
    """Form-like containers that are not <form> elements."""
    try:
        keys = frame.evaluate(_PSEUDO_FORM_JS)
    except Exception:
        return []
    out: list[ElementHandle] = []
    for key in keys:
        with contextlib.suppress(Exception):
            el = frame.query_selector(f'[data-dlb-form="{key}"]')
            if el:
                out.append(el)
    return out


def find_forms(page: Page) -> list[FormTarget]:
    """All plausible inquiry forms currently in the DOM, best first."""
    out: list[FormTarget] = []
    for frame in _scopes(page):
        try:
            forms = frame.query_selector_all("form")
        except Exception:
            continue
        where = "inline" if frame is page.main_frame else "iframe"
        for form in forms[:25]:
            score, fields = _score_form(frame, form)
            if score > 0:
                out.append(FormTarget(frame=frame, form=form, score=score,
                                      how=where, fields=fields))
        # Only pay for the pseudo-form scan if no real <form> qualified here.
        if not any(f.frame is frame for f in out):
            for container in _pseudo_forms(frame)[:8]:
                score, fields = _score_form(frame, container)
                if score > 0:
                    out.append(FormTarget(frame=frame, form=container,
                                          score=score, how=f"{where}:divform",
                                          fields=fields))
    out.sort(key=lambda f: -f.score)
    return out


# Collect every clickable element's label in ONE round trip, tagging the
# elements so we can fetch handles for just the ones we care about. Doing this
# per-element in Python was both slow and -- once a page had 400+ controls --
# incomplete, which is how a visible "Confirm Availability" button got missed.
_LABEL_SCAN_JS = r"""
() => {
  const sel = 'button, a, [role=button], input[type=button], input[type=submit], .btn, [class*=button]';
  const out = [];
  let i = 0;
  document.querySelectorAll(sel).forEach(el => {
    const vis = el.getClientRects().length > 0 &&
                getComputedStyle(el).visibility !== 'hidden';
    if (!vis) return;
    let label = (el.innerText || el.value || el.getAttribute('aria-label') || '').trim();
    label = label.replace(/\s+/g, ' ');
    if (!label || label.length > 60) return;
    const key = 'dlb' + (i++);
    el.setAttribute('data-dlb-cta', key);
    out.push([key, label]);
  });
  return out;
}
"""


def _cta_elements(page: Page) -> list[tuple[ElementHandle, str]]:
    """Buttons/links on the VDP that plausibly open an inquiry form."""
    try:
        labelled = page.evaluate(_LABEL_SCAN_JS)
    except Exception:
        return []

    ranked: list[tuple[int, str, str]] = []
    for key, label in labelled:
        if pat.INQUIRY_CTA_NEGATIVE.search(label):
            continue
        if not pat.INQUIRY_CTA_TEXT.search(label):
            continue
        # Prefer the canonical availability/price CTAs over vaguer ones.
        rank = 0
        if re.search(r"(check|confirm)\s+availability", label, re.I):
            rank = 3
        elif re.search(r"(e-?price|get\s+(your\s+)?price|quote)", label, re.I):
            rank = 2
        elif re.search(r"(request|more\s+info|inquire|interested)", label, re.I):
            rank = 1
        ranked.append((rank, key, label))

    ranked.sort(key=lambda t: -t[0])
    out: list[tuple[ElementHandle, str]] = []
    for _, key, label in ranked:
        with contextlib.suppress(Exception):
            el = page.query_selector(f'[data-dlb-cta="{key}"]')
            if el:
                out.append((el, label))
    return out


def prepare_vdp(page: Page, cfg: RunConfig) -> None:
    """Give a lazy-loading VDP a chance to render its inquiry controls."""
    with contextlib.suppress(Exception):
        page.wait_for_load_state("networkidle", timeout=6000)
    for _ in range(3):
        with contextlib.suppress(Exception):
            page.mouse.wheel(0, 1200)
            page.wait_for_timeout(600)
    with contextlib.suppress(Exception):
        page.mouse.wheel(0, -4000)
        page.wait_for_timeout(500)


def locate_inquiry_form(page: Page, cfg: RunConfig, result: RunResult) -> FormTarget | None:
    """Get an inquiry form on screen, opening a modal CTA if necessary."""
    prepare_vdp(page, cfg)
    # Promo interstitials are usually time-delayed, so they appear *during*
    # prepare_vdp and then swallow the click on the inquiry CTA.
    late = dismiss_overlays(page)
    if late:
        result.log("form.late_overlays", f"dismissed {late}")

    # 1. Note any form already on the page, but do not commit to it yet: a VDP
    #    often carries unrelated forms (trade valuation, newsletter) and the
    #    real inquiry path is the "Check/Confirm Availability" button.
    forms = find_forms(page)
    result.log("form.inline_scan", f"{len(forms)} candidate forms",
               scores=[(f.score, f.how, sorted(f.fields)) for f in forms[:4]])
    preexisting = forms[0] if forms else None

    # 2. Click inquiry CTAs and re-scan after each. This is tried before any
    #    pre-existing form, because it is the affordance a customer would use.
    ctas = _cta_elements(page)
    result.log("form.ctas", f"{len(ctas)} inquiry CTAs", labels=[l for _, l in ctas[:8]])
    for el, label in ctas[:5]:
        try:
            el.scroll_into_view_if_needed(timeout=3000)
            el.click(timeout=5000)
        except Exception:
            # Overlays sometimes intercept; a forced click is still a real click
            # on the element the user would have hit.
            try:
                el.click(timeout=3000, force=True)
            except Exception:
                result.log("form.cta_click", f"could not click {label!r}")
                continue
        page.wait_for_timeout(cfg.settle_ms)
        with contextlib.suppress(Exception):
            page.wait_for_load_state("networkidle", timeout=6000)
        forms = find_forms(page)
        if not forms:
            # Third-party modals often mount an iframe a beat later.
            page.wait_for_timeout(3500)
            forms = find_forms(page)
        result.log("form.after_cta", f"{label!r} -> {len(forms)} forms",
                   scores=[(f.score, f.how, sorted(f.fields)) for f in forms[:3]])
        if forms and forms[0].score >= 50:
            forms[0].how = f"cta:{label[:40]}"
            return forms[0]
        # Close whatever opened so the next CTA is clickable.
        with contextlib.suppress(Exception):
            page.keyboard.press("Escape")
            page.wait_for_timeout(500)

    # 3. No CTA produced a form: fall back to whatever was already on the page.
    if preexisting and preexisting.score >= 60:
        preexisting.how = f"{preexisting.how}:preexisting"
        return preexisting
    forms = find_forms(page)
    if forms:
        forms[0].how = f"{forms[0].how}:weak"
        return forms[0]
    return None


# ------------------------------------------------------------------- filling

def _fill(el: ElementHandle, value: str) -> bool:
    try:
        el.scroll_into_view_if_needed(timeout=2500)
    except Exception:
        pass
    for attempt in (1, 2):
        try:
            el.fill(value, timeout=4000)
            got = el.input_value(timeout=2000)
            if got.strip():
                return True
        except Exception:
            if attempt == 2:
                return False
            # Masked / JS-controlled inputs often ignore fill() but accept typing.
            with contextlib.suppress(Exception):
                el.click(timeout=2000)
                el.type(value, delay=35, timeout=6000)
                if el.input_value(timeout=2000).strip():
                    return True
    return False


def fill_form(target: FormTarget, lead: LeadIdentity, result: RunResult) -> dict[str, str]:
    """Populate the form. Returns {field_kind: value} for what was actually set."""
    f = target.fields
    filled: dict[str, str] = {}

    # Name: prefer split fields; fall back to a single full-name field.
    if "first_name" in f and "last_name" in f:
        if _fill(f["first_name"], lead.first_name):
            filled["first_name"] = lead.first_name
        if _fill(f["last_name"], lead.last_name):
            filled["last_name"] = lead.last_name
    elif "full_name" in f:
        if _fill(f["full_name"], lead.full_name):
            filled["full_name"] = lead.full_name
    elif "first_name" in f:
        if _fill(f["first_name"], lead.full_name):
            filled["first_name"] = lead.full_name

    simple = {
        "email": lead.email,
        "phone": lead.phone,
        "zip": lead.zip_code,
        "city": lead.city,
        "comments": lead.comment,
    }
    for kind, value in simple.items():
        if kind in f and _fill(f[kind], value):
            filled[kind] = value

    # Selects: pick an option that matches our identity or a sane default.
    with contextlib.suppress(Exception):
        for sel in target.form.query_selector_all("select"):
            if not sel.is_visible():
                continue
            desc = describe(sel)
            if pat.FIELD_SKIP.search(desc):
                continue
            opts = sel.evaluate(
                "e => Array.from(e.options).map(o => [o.value, (o.text||'').trim()])")
            choice = None
            if re.search(r"(contact|prefer|method|reach)", desc, re.I):
                choice = _pick(opts, r"^e-?mail$|e-?mail")
            elif re.search(r"state|province", desc, re.I):
                choice = _pick(opts, rf"^{lead.state}$|^{lead.state}\b")
            if choice is None:
                choice = _pick(opts, r".", skip_placeholder=True)
            if choice is not None:
                sel.select_option(choice, timeout=3000)
                filled[f"select:{desc[:24]}"] = choice

    # Required consent checkboxes only -- never opt into marketing by default.
    with contextlib.suppress(Exception):
        for cb in target.form.query_selector_all("input[type=checkbox]"):
            if not cb.is_visible():
                continue
            desc = describe(cb)
            # The consent wording is frequently plain text beside the box rather
            # than a associated <label>, so include the surrounding container.
            with contextlib.suppress(Exception):
                desc += " | " + (cb.evaluate(
                    "e => ((e.closest('div,p,li,fieldset')||e).innerText||'').slice(0,200)") or "")
            required = cb.get_attribute("required") is not None or \
                re.search(r"(required|consent|agree|terms|privacy|i\s+authorize"
                          r"|by\s+clicking|telemarketing|contact\s+me)", desc, re.I)
            if required and not re.search(r"(newsletter|subscribe|offers|promo)", desc, re.I):
                if not cb.is_checked():
                    cb.check(timeout=3000)
                    filled[f"checkbox:{desc[:24]}"] = "checked"

    result.log("form.filled", f"{len(filled)} fields", fields=sorted(filled))
    return filled


def _pick(opts: list[list[str]], rx: str, skip_placeholder: bool = False) -> str | None:
    for value, text in opts:
        if skip_placeholder and (not value or re.search(
                r"(select|choose|please|--|^$)", text, re.I)):
            continue
        if re.search(rx, text, re.I) or re.search(rx, value or "", re.I):
            return value if value else text
    return None


def reveal(el: ElementHandle) -> None:
    """Scroll an element into view so an overlay or fold cannot eat the click."""
    with contextlib.suppress(Exception):
        el.scroll_into_view_if_needed(timeout=3000)


def find_submit(target: FormTarget) -> ElementHandle | None:
    """The button that sends the form."""
    form = target.form
    for sel in ("button[type=submit]", "input[type=submit]", "button", "[role=button]",
                "a.btn", "input[type=button]"):
        with contextlib.suppress(Exception):
            for el in form.query_selector_all(sel):
                if not el.is_visible() or not el.is_enabled():
                    continue
                label = (el.inner_text() or el.get_attribute("value") or
                         el.get_attribute("aria-label") or "").strip()
                if sel in ("button[type=submit]", "input[type=submit]") and not label:
                    return el
                if label and pat.SUBMIT_TEXT.match(label) and \
                        not pat.INQUIRY_CTA_NEGATIVE.search(label):
                    return el
    # Fall back to any submit-typed control even without a readable label.
    with contextlib.suppress(Exception):
        for el in form.query_selector_all("button[type=submit], input[type=submit]"):
            if el.is_visible():
                return el
    return None
