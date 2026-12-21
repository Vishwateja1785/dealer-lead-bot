"""The knowledge base: regexes and selectors that encode how dealership sites
are actually built.

There are no LLM calls anywhere in this tool. Everything it "knows" lives here,
derived from inspecting real dealer sites. Keeping it in one module means the
heuristics can be reviewed, tested and extended without touching pipeline code.
"""
from __future__ import annotations

import re

# --------------------------------------------------------------------------
# Platform fingerprints
#
# ~6 platforms power most franchise dealer websites. Knowing which one we are
# on lets us apply known-good selectors instead of guessing, and lets the
# results table show coverage per platform rather than per site.
# --------------------------------------------------------------------------
PLATFORM_FINGERPRINTS: dict[str, list[str]] = {
    "dealer.com": [r"static\.dealer\.com", r"/static/ddc/", r"\bddc-", r"data-widget-name"],
    "dealerinspire": [r"dealerinspire", r"DealerInspireDealerTheme", r"di-[a-z]+-widget"],
    "dealeron": [r"dealeron", r"\bdlron\b", r"DealerOn"],
    "sincro_cdk": [r"sincrod\.com", r"\bsincro\b", r"cdkglobal"],
    "dealersocket": [r"dealersocket", r"dealerfire"],
    "fusionzone": [r"fusionzone", r"fzautomotive"],
    "dealereprocess": [r"dealereprocess", r"dealer-eprocess"],
    "teamvelocity": [r"teamvelocity", r"apollo-?web"],
    "ebizautos": [r"automanager", r"ebizautos"],
}

# Third-party widgets that change how forms behave (not the site platform itself).
ADDON_FINGERPRINTS: dict[str, list[str]] = {
    "gubagoo": [r"gubagoo"],
    "activengage": [r"activengage"],
    "autofi": [r"autofi"],
    "recaptcha": [r"recaptcha"],
    "hcaptcha": [r"hcaptcha"],
    "turnstile": [r"challenges\.cloudflare\.com/turnstile"],
}

# Markers that the site refused us outright rather than serving its own page.
BOT_WALL_MARKERS: list[str] = [
    r"Access Denied",
    r"You don't have permission to access",
    r"errors\.edgesuite\.net",
    r"Just a moment\.\.\.",
    r"Checking your browser before accessing",
    r"Request unsuccessful\. Incapsula",
    r"\bdatadome\b",
    r"perimeterx",
    r"px-captcha",
    r"\b403 Forbidden\b",
]

# Parked / expired domains: these are not dealer sites at all and should be
# reported distinctly so they don't look like pipeline failures.
PARKED_MARKERS: list[str] = [
    r"forsale\.godaddy\.com",
    r"forsale\.dynadot\.com",
    r"is parked free",
    r"Buy this domain",
    r"domain( name)? (is )?for sale",
]

# --------------------------------------------------------------------------
# Finding the new-vehicle inventory page
# --------------------------------------------------------------------------

# Strong href signals, checked against the URL path.
NEW_INVENTORY_HREF = re.compile(
    r"(/new-inventory|/new-vehicles?|/inventory/new|/new-cars?|/vehicles?/new"
    r"|/newvehicles|/searchnew|/new-car-inventory|/shop/new|/new-suvs?"
    r"|[?&](type|condition|new_or_used|stocktype)=new\b|/new/?$|/new/)",
    re.I,
)

# Link-text signals. Anchored so "News" and "Newsletter" don't match.
NEW_INVENTORY_TEXT = re.compile(
    r"^\s*(shop\s+|view\s+|browse\s+|see\s+|all\s+)?new\b"
    r"(\s+(vehicle|car|truck|suv|inventory|model|arrival))?",
    re.I,
)

# Things that look new-ish but are not a new-vehicle listing page.
NEW_INVENTORY_NEGATIVE = re.compile(
    r"(news|newsletter|what'?s[-_ ]new|new[-_ ]?s\b|pre-?owned|used|certified|cpo"
    r"|specials?$|incentive|finance|service|parts|trade|value-your|sell-us"
    r"|about|career|contact|blog|review|direction|hour)",
    re.I,
)

# Layer 2: direct URL guesses, tried in order when link scanning finds nothing.
INVENTORY_URL_GUESSES: list[str] = [
    "/new-inventory/index.htm",
    "/new-inventory",
    "/new-vehicles",
    "/new-vehicles/",
    "/inventory/new",
    "/new-cars",
    "/searchnew.aspx",
    "/vehicles/new/",
    "/new",
]

# --------------------------------------------------------------------------
# Recognising a vehicle details page (VDP) link on a listing page
# --------------------------------------------------------------------------

# A VDP URL almost always carries a year and either a VIN or a stock/id token.
VDP_HREF = re.compile(
    # 1. path-style:   /new/2026-chevrolet-trax-.../  or /inventory/new/2026-...
    r"(/(new|inventory|vehicle|vehicledetails|vdp)/[^?]*(19|20)\d{2}"
    # 2. DealerOn-style flat slug: /new-Gaithersburg-2026-Chevrolet-Trax-LT-<VIN>
    r"|/(new)-[^/?]*-(19|20)\d{2}-[^/?]+"
    # 3. a bare 17-character VIN anywhere in the path (I/O/Q never appear in VINs)
    r"|[-_/][A-HJ-NPR-Z0-9]{17}(?=[/?#]|$)"
    # 4. explicit id/stock/vin tokens
    r"|[-_/](id|stk|stock|vin)[-_=/][a-z0-9]{5,}"
    r"|/vehicle-details|/vehicledetails|\.htm\?.*vin=)",
    re.I,
)

VDP_HREF_NEGATIVE = re.compile(
    r"(compare|similar|print|brochure|share|finance-?app|credit|trade|schedule"
    r"|/used|/pre-?owned|/certified|window-?sticker|carfax|autocheck|#)",
    re.I,
)

# A year + make/model-looking title, used to confirm we are on a VDP.
VEHICLE_TITLE = re.compile(r"\b(19|20)\d{2}\b.{0,40}\b[A-Z][a-zA-Z0-9-]{2,}", re.S)

# --------------------------------------------------------------------------
# Finding and opening the inquiry form on a VDP
# --------------------------------------------------------------------------

# Buttons/links that open an inquiry form, often in a modal.
INQUIRY_CTA_TEXT = re.compile(
    r"(check\s+availability|confirm\s+availability|get\s+(e-?price|your\s+price|a\s+quote|quote)"
    r"|request\s+(more\s+)?(info|information|a\s+quote|pricing|details)"
    r"|inquire|contact\s+(us\s+)?(about|seller|dealer)|ask\s+a?\s*question"
    r"|email\s+(us|seller|dealer)|send\s+(us\s+)?(a\s+)?message|more\s+info"
    r"|i'?m\s+interested|price\s+watch|unlock\s+(savings|price)|special\s+(internet\s+)?price)",
    re.I,
)

# CTAs that look similar but lead somewhere useless (or costly).
INQUIRY_CTA_NEGATIVE = re.compile(
    r"(test\s*drive|schedule|appointment|trade|value|finance|credit|apply|pre-?qualif"
    r"|payment|calculator|text\s+us|call|phone|chat|directions|print|share|compare"
    r"|window\s*sticker|carfax|reserve|buy\s+now|checkout|deposit)",
    re.I,
)

# Field classification. Order matters: the first matching label wins, so the
# more specific patterns (first/last name) are checked before the generic ones.
FIELD_PATTERNS: list[tuple[str, str]] = [
    ("first_name", r"(first[-_ ]?name|fname|given[-_ ]?name|^first$)"),
    ("last_name", r"(last[-_ ]?name|lname|surname|family[-_ ]?name|^last$)"),
    ("full_name", r"(full[-_ ]?name|your[-_ ]?name|customer[-_ ]?name|contact[-_ ]?name|^name$|\bname\b)"),
    ("email", r"(e-?mail|email[-_ ]?address)"),
    ("phone", r"(phone|mobile|cell|telephone|tel\b|contact[-_ ]?number)"),
    ("zip", r"(zip|postal|postcode)"),
    ("comments", r"(comment|message|question|note|inquiry|how[-_ ]can[-_ ]we|additional|detail)"),
    ("city", r"\bcity\b"),
    ("state", r"\bstate\b|province"),
    ("address", r"(street|address(?![-_ ]?2)|addr\b)"),
]

# Inputs we must never touch even if they match above.
FIELD_SKIP = re.compile(
    r"(trade|vin|year|make|model|mileage|odometer|ssn|social|license|dob|birth"
    r"|password|card|cvv|account|routing|income|employer|co-?applicant|search)",
    re.I,
)

SUBMIT_TEXT = re.compile(
    r"^\s*(send|submit|send\s+(message|request|inquiry)|request|get\s+(e-?price|quote|price)"
    r"|check\s+availability|confirm|contact\s+me|email\s+me|continue|next|i'?m\s+interested)\s*$",
    re.I,
)

# --------------------------------------------------------------------------
# Confirming the submission
# --------------------------------------------------------------------------

CONFIRMATION_TEXT = re.compile(
    r"(thank\s*you|thanks\s+for|we('ve| have)?\s+received|your\s+(request|message|inquiry|submission)"
    r"\s+(has\s+been|was)\s+(sent|received|submitted)|submission\s+(received|successful)"
    r"|we\s+will\s+(contact|be\s+in\s+touch|reach\s+out|respond)|someone\s+will\s+(contact|be\s+in\s+touch)"
    r"|a\s+representative\s+will|message\s+sent|successfully\s+(sent|submitted|received)"
    r"|request\s+received)",
    re.I,
)

CONFIRMATION_URL = re.compile(r"(thank[-_]?you|thankyou|confirmation|confirm(ed)?|success|submitted)", re.I)

# Endpoints that dealer sites POST leads to. A 2xx here is strong evidence that
# a lead was actually created, independent of what the page renders.
# Boundary-anchored: an unanchored "lead" matches "googleadservices", which is
# how an ad-conversion pixel was briefly mistaken for a submitted lead.
LEAD_ENDPOINT = re.compile(
    r"(?:^|[/._?&=-])"
    r"(leads?|inquir(y|ies|e)|contact|form[-_]?submit|submit[-_]?form|formsubmit"
    r"|sendmail|send[-_]?message|admin-ajax\.php|forms?)"
    r"(?:[/._?&=-]|$)",
    re.I,
)

# Analytics, advertising and tag-manager hosts never constitute lead evidence,
# even when a submission legitimately causes them to fire.
THIRD_PARTY_NOISE_HOST = re.compile(
    r"(google-?analytics|googleadservices|googletagmanager|googlesyndication|doubleclick"
    r"|google\.com/(ads|pagead|ccm)|facebook|fbcdn|connect\.facebook|bing\.com|bat\.bing"
    r"|adsrvr|casalemedia|adnxs|tapad|agkn|imrworldwide|scorecardresearch|quantserve"
    r"|criteo|taboola|outbrain|segment\.(io|com)|hotjar|clarity\.ms|cloudflareinsights"
    r"|sentry|datadoghq|newrelic|optimizely|mouseflow|fullstory|pixel\.|/collect\b)",
    re.I,
)

# Known automotive lead handlers. A POST to one of these counts as first-party
# evidence even though the host differs from the dealership's own domain.
LEAD_PROVIDER_HOST = re.compile(
    r"(eleadtrack|elead-?crm|dealersocket|dealerfire|gubagoo|activix|carnow|activengage"
    r"|dealerinspire|dealer\.com|dealeron|sincrod|cdkglobal|teamvelocity|autofi"
    r"|dealereprocess|fusionzone)",
    re.I,
)

CAPTCHA_SELECTORS: list[str] = [
    "iframe[src*='recaptcha/api2/anchor']",
    "iframe[src*='hcaptcha.com']",
    "iframe[src*='challenges.cloudflare.com']",
    "div.g-recaptcha",
    "div.h-captcha",
    "[data-sitekey]",
]

# Cookie / consent banners that sit on top of the page and swallow clicks.
CONSENT_DISMISS_TEXT = re.compile(
    r"^\s*(accept|accept\s+(all|cookies)|accept\s+all\s+cookies|got\s+it|i\s+agree|agree"
    r"|ok|okay|continue|close|dismiss|allow\s+all(\s+cookies)?|understood|no\s+thanks"
    r"|decline|deny(\s+\w+)*\s*cookies?|reject(\s+all)?(\s+cookies?)?"
    r"|only\s+necessary|necessary\s+only|save\s+(and\s+)?(close|exit)"
    # Promotional interstitials ("$250 OFF ... Not Interested") present a
    # lead-shaped form that is not a vehicle inquiry, so close them too.
    r"|not\s+interested|no\s+thank\s*you|maybe\s+later|skip|x)\s*$",
    re.I,
)

# Wording that marks a form as a promotional capture rather than an inquiry
# about the vehicle being viewed.
PROMO_FORM_CONTEXT = re.compile(
    r"(\$\s*\d[\d,]*\s*off|\d+%\s*off|for\s+the\s+next\s+\d+\s*hours?"
    r"|not\s+interested|limited\s+time|coupon|sweepstakes|enter\s+to\s+win"
    r"|unlock\s+(this\s+)?offer|claim\s+(your\s+)?(offer|discount)|savings\s+event"
    r"|sign\s*up\s+(for|to)|subscribe)",
    re.I,
)

# Preferred first: declining targeting cookies is the privacy-preserving choice.
CONSENT_PREFER = re.compile(r"(deny|reject|decline|necessary|no\s+thanks)", re.I)


def fingerprint(html: str) -> list[str]:
    """Return the platform/addon identifiers visible in a page's HTML."""
    found: list[str] = []
    for name, pats in {**PLATFORM_FINGERPRINTS, **ADDON_FINGERPRINTS}.items():
        if any(re.search(p, html, re.I) for p in pats):
            found.append(name)
    return found


def matches_any(text: str, patterns: list[str]) -> str | None:
    """Return the first pattern in *patterns* that matches *text*, if any."""
    for p in patterns:
        if re.search(p, text, re.I):
            return p
    return None
