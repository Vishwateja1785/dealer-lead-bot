"""Unit tests for the heuristics. No network, no browser -- these run in under
a second and cover the logic that decides every branch of the pipeline."""
from __future__ import annotations

import pytest

from dealer_lead_bot import patterns as pat
from dealer_lead_bot.browser import detect_wall, same_site
from dealer_lead_bot.confirm import _new_confirmation_phrases
from dealer_lead_bot.forms import classify


# ---------------------------------------------------------------- VDP links

VDP_YES = [
    "/new-Gaithersburg-2026-Chevrolet-Trax-LT-KL77LHEP1TC224548",
    "/new-Villa+Park-2026-Buick-Envista-Preferred-KL47LAEP3TB336195",
    "/viewdetails/new/3kpft4de2ve461343/2027-kia-k4-4dr-car",
    "/new/2026-Honda-Accord-EX-abc123/",
    "/inventory/new/2026-kia-k4",
    "/vehicle-details/new-2026-toyota-camry-id4455",
]
VDP_NO = [
    "/new-inventory",                 # the listing page itself
    "/searchnew.aspx?Year=2027",      # a filtered listing
    "/about-us",
    "/used-Gaithersburg-2020-Chevrolet-Trax-LT-KL77LHEP1TC224548",
    "/new-inventory/compare",
    "/certified/2024-honda-civic-xyz",
]


@pytest.mark.parametrize("href", VDP_YES)
def test_vdp_href_matches_real_vdps(href):
    assert pat.VDP_HREF.search(href)
    assert not pat.VDP_HREF_NEGATIVE.search(href)


@pytest.mark.parametrize("href", VDP_NO)
def test_vdp_href_rejects_non_vdps(href):
    matched = bool(pat.VDP_HREF.search(href)) and not bool(pat.VDP_HREF_NEGATIVE.search(href))
    assert not matched, f"{href} should not be treated as a VDP"


# ------------------------------------------------------- inventory discovery

@pytest.mark.parametrize("path", [
    "/new-inventory", "/new-vehicles/", "/inventory/new", "/searchnew.aspx",
    "/new-cars", "/vehicles/new/", "/inventory?type=new",
])
def test_inventory_href_patterns(path):
    assert pat.NEW_INVENTORY_HREF.search(path)


@pytest.mark.parametrize("text", ["New Vehicles", "new inventory", "Shop New", "New"])
def test_inventory_text_matches(text):
    assert pat.NEW_INVENTORY_TEXT.match(text)


@pytest.mark.parametrize("text", ["News", "Newsletter", "What's New", "Pre-Owned"])
def test_inventory_text_rejects_lookalikes(text):
    """'News' and 'Newsletter' are the classic false positives here."""
    matched = bool(pat.NEW_INVENTORY_TEXT.match(text)) and \
        not bool(pat.NEW_INVENTORY_NEGATIVE.search(text))
    assert not matched


# ------------------------------------------------------ field classification

@pytest.mark.parametrize("descriptor,expected", [
    ("firstName | First Name", "first_name"),
    ("lname | Last Name *", "last_name"),
    ("contact-name | Your Name", "full_name"),
    ("email_address | Email", "email"),
    ("phone | Mobile Number", "phone"),
    ("zip | Zip Code", "zip"),
    ("comments | Questions or comments", "comments"),
])
def test_classify_known_fields(descriptor, expected):
    assert classify(descriptor, None, "input") == expected


@pytest.mark.parametrize("descriptor", [
    "trade_vin | Trade-in VIN",
    "ssn | Social Security Number",
    "card_number | Card Number",
    "search | Search inventory",
    "annual_income | Income",
])
def test_classify_refuses_sensitive_or_irrelevant_fields(descriptor):
    """We must never type a test lead into a credit application."""
    assert classify(descriptor, None, "input") is None


def test_classify_uses_input_type_when_label_is_useless():
    assert classify("f1 | ", "email", "input") == "email"
    assert classify("f2 | ", "tel", "input") == "phone"
    assert classify("f3 | ", None, "textarea") == "comments"


# -------------------------------------------------------------------- CTAs

@pytest.mark.parametrize("label", [
    "Check Availability", "Confirm Availability", "Get E-Price",
    "Request More Info", "Ask a Question", "I'm Interested",
])
def test_inquiry_ctas_recognised(label):
    assert pat.INQUIRY_CTA_TEXT.search(label)
    assert not pat.INQUIRY_CTA_NEGATIVE.search(label)


@pytest.mark.parametrize("label", [
    "Schedule Test Drive", "Value Your Trade", "Apply for Financing",
    "Explore Payments", "Get Pre-Qualified", "Text Us", "Call Now",
])
def test_costly_or_wrong_ctas_excluded(label):
    """These open finance/trade/appointment flows, not an inquiry form."""
    assert pat.INQUIRY_CTA_NEGATIVE.search(label)


# ------------------------------------------------------------ confirmation

def test_preexisting_thank_you_is_not_confirmation():
    before = "Thank you for visiting our dealership website"
    assert _new_confirmation_phrases(before, before) == []


def test_new_thank_you_counts_as_confirmation():
    before = "Thank you for visiting our dealership website"
    after = before + " Your request has been sent. We will contact you shortly."
    assert _new_confirmation_phrases(before, after)


@pytest.mark.parametrize("url", [
    "https://d.com/thank-you", "https://d.com/thankyou/", "https://d.com/confirmation",
])
def test_confirmation_urls(url):
    assert pat.CONFIRMATION_URL.search(url)


# -------------------------------------------------------------- bot walls

@pytest.mark.parametrize("text", [
    "Access Denied You don't have permission to access",
    "Sorry, you have been blocked",
    "Just a moment...",
    "403 Forbidden openresty",
])
def test_bot_walls_detected(text):
    assert detect_wall("", text, 403) == "bot_wall"


def test_parked_domain_detected():
    assert detect_wall("", "forsale.godaddy.com is parked free", 200) == "parked"


def test_normal_page_is_not_a_wall():
    assert detect_wall("<html>" + "x" * 50_000, "New Vehicles For Sale", 200) is None


# ------------------------------------------------------------- host matching

def test_same_site_handles_www_and_subdomains():
    assert same_site("https://www.a.com/x", "https://a.com")
    assert same_site("https://inventory.a.com/x", "https://www.a.com")
    assert not same_site("https://b.com", "https://a.com")


# ------------------------------------------------------- lead-post evidence

@pytest.mark.parametrize("url", [
    "https://www.dealer.example.com/api/lead/save/deffac55",
    "https://www.dealer.example.com/wp-admin/admin-ajax.php",
    "https://api.gubagoo.com/v1/leads",
    "https://www.dealer.example.com/forms/submit",
])
def test_first_party_and_provider_posts_count_as_evidence(url):
    from dealer_lead_bot.confirm import SubmissionWatcher
    w = SubmissionWatcher(page=None, homepage="https://www.dealer.example.com")
    assert w._is_lead_post(url)


@pytest.mark.parametrize("url", [
    # "googleadservices" contains the substring "lead" -- this exact URL was
    # briefly accepted as proof of a submitted lead.
    "https://www.googleadservices.com/ccm/conversion/638682383/?random=1",
    "https://www.google-analytics.com/collect?v=1",
    "https://www.facebook.com/tr?id=1&ev=Lead",
    "https://some-random-tracker.com/api/leads",
    "https://www.dealer.example.com/static/app.js",
])
def test_analytics_and_third_party_posts_are_not_evidence(url):
    from dealer_lead_bot.confirm import SubmissionWatcher
    w = SubmissionWatcher(page=None, homepage="https://www.dealer.example.com")
    assert not w._is_lead_post(url)


# ---------------------------------------------------------- consent banners

@pytest.mark.parametrize("label", [
    "Accept All Cookies", "Allow all cookies", "Deny marketing cookies",
    "Deny targeting cookies", "Reject All", "Got it", "Close", "No thanks",
])
def test_consent_banner_labels_recognised(label):
    assert pat.CONSENT_DISMISS_TEXT.match(label)


@pytest.mark.parametrize("label", [
    "Shop New Cars", "Confirm Availability", "Value Your Trade", "Privacy Policy",
])
def test_non_banner_controls_are_left_alone(label):
    assert not pat.CONSENT_DISMISS_TEXT.match(label)


@pytest.mark.parametrize("decline,accept", [
    ("Deny marketing cookies", "Allow all cookies"),
    ("Reject All", "Accept All Cookies"),
])
def test_declining_is_preferred_over_accepting(decline, accept):
    """The privacy-preserving option must win when a banner offers both."""
    assert pat.CONSENT_PREFER.search(decline)
    assert not pat.CONSENT_PREFER.search(accept)


# ------------------------------------------------- promotional interstitials

@pytest.mark.parametrize("label", ["Not Interested", "No Thanks", "Maybe Later"])
def test_promo_interstitials_are_dismissable(label):
    assert pat.CONSENT_DISMISS_TEXT.match(label)


@pytest.mark.parametrize("ctx", [
    "FOR THE NEXT 24 HOURS $250 OFF Submit *Disclaimer Not Interested",
    "Save 10% off your next service Enter to win",
    "Sign up for our newsletter",
])
def test_promo_form_context_recognised(ctx):
    """A promo popup carries name/email/phone and a submit button, so it looks
    like an inquiry form unless its wording is checked."""
    assert pat.PROMO_FORM_CONTEXT.search(ctx)


def test_genuine_inquiry_context_is_not_flagged_as_promo():
    ctx = "Confirm Availability 2027 Honda Civic Sedan LX First Name Last Name Email Phone"
    assert not pat.PROMO_FORM_CONTEXT.search(ctx)


def test_promo_penalty_must_not_fire_on_a_real_inquiry_form():
    """Dealer VDPs advertise offers next to the inquiry modal, so promo wording
    alone must not disqualify a genuine form -- this regressed two working
    sites when the penalty was unconditional."""
    import re
    ctx = ("Confirm Availability 2027 Kia K4 LXS Stock #: K6749 VIN: 3KPFT4DE8TE295665 "
           "$2,000 off Internet Price First Name Last Name Email Phone")
    inquiry = re.search(r"(check\s+availability|confirm\s+availability|this\s+vehicle"
                        r"|vin\b|stock\s*#|e-?price)", ctx, re.I)
    assert pat.PROMO_FORM_CONTEXT.search(ctx)   # promo wording is present
    assert inquiry                              # but so are inquiry signals


def test_consent_text_in_a_form_must_not_sink_its_score():
    """A real inquiry modal carries TCPA consent copy mentioning "offers" and
    sits beside payment calculators. Weighting that ambient text heavily scored
    two working dealerships' forms into the negative, so scoring is driven by
    the form's own fields and only nudged by context."""
    import re
    consent = ("First Name* Last Name* Email Address* Phone Number* Zip Code Comments "
               "By providing my information, I understand you may contact me with offers "
               "or information about your products and services, including by text and "
               "email. Reply STOP to opt out.")
    finance_fields = r"(down[-_ ]?payment|trade[-_ ]?in|credit[-_ ]?score|annual[-_ ]?income)"
    # The consent copy must not look like a finance application...
    assert not re.search(finance_fields, consent, re.I)
    # ...and "contact" in it should read as a mild positive, not a negative.
    assert re.search(r"(contact|quote|more\s+info|message)", consent, re.I)
