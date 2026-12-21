# dealer-lead-bot

A command-line tool that takes **any dealership homepage URL**, finds the new-vehicle
inventory on its own, opens a vehicle details page, and submits an inquiry as
**Test Lead** — then reports whether the site actually confirmed the submission.

No URLs are hard-coded. **There are zero LLM calls**: every decision is made by
deterministic heuristics that live in [`dealer_lead_bot/patterns.py`](dealer_lead_bot/patterns.py).

```
python -m dealer_lead_bot https://www.somedealership.com
```

## How it works

Five stages, each of which reports its own reasoning into the run log:

| Stage | What it does |
|---|---|
| **1. Homepage** | Loads the page, fingerprints the platform (Dealer.com, DealerInspire, DealerOn, Sincro/CDK, Team Velocity, …), dismisses cookie banners, and detects bot walls or parked domains so they are reported distinctly rather than as pipeline failures. |
| **2. Inventory discovery** | Three independent strategies, tried in order: **(a)** score every anchor on the homepage, **(b)** probe conventional paths (`/new-inventory`, `/searchnew.aspx`, …), **(c)** parse `sitemap.xml`. Each candidate is *validated* by checking the page it lands on really lists new vehicles, so a wrong guess costs one page load instead of the run. |
| **3. Vehicle selection** | Scores VDP-looking links, then verifies the page it opened is genuinely a vehicle details page using JSON-LD structured data, a rendered VIN/stock number, or a year+make heading beside inquiry controls. |
| **4. Inquiry form** | Looks for an inline form, then clicks ranked inquiry CTAs ("Check Availability", "Get E-Price") to open modal forms, and searches inside iframes. Fields are classified from `name`, `id`, `placeholder`, `aria-label`, `autocomplete` **and** the associated `<label>` text. |
| **5. Confirmation** | Submits, then collects independent evidence (below). |

### What counts as "confirmed"

Clicking submit proves nothing, so success is only claimed on positive evidence:

- a **lead-shaped POST that returned 2xx** (network evidence), or
- **navigation to a thank-you/confirmation URL** (routing evidence), or
- **confirmation wording that was not on the page before submitting** (DOM evidence).

That last one matters: a "Thank you for visiting our website" string sitting in a
footer must not count as a confirmed lead, so the page text is snapshotted before
and after and only *new* phrases are considered. Anything short of this is reported
as `submitted_unconfirmed`, never as success.

### Outcomes

| Outcome | Meaning |
|---|---|
| `confirmed` | Submitted and the site acknowledged it. **This is the only success.** |
| `submitted_unconfirmed` | The form was submitted but nothing acknowledged it. |
| `blocked_captcha` | A human-verification challenge guards the form. |
| `blocked_bot_protection` | The site refused the browser before any page loaded. |
| `no_inventory_page` / `no_vehicle` / `no_form` | The pipeline stopped at that stage. |
| `fill_failed` | A form was found but could not be completed. |

## Setup

Requires Python 3.12+.

```powershell
uv sync
uv run playwright install chromium
```

Then copy `.env.example` to `.env` and fill in a **test mailbox and phone number**:

```
LEAD_EMAIL=your-test-mailbox@example.com
LEAD_PHONE=3125550147
LEAD_ZIP=60018
```

Contact details are read from the environment and `.env` is gitignored, so no real
email address or phone number is ever committed.

## Usage

```powershell
python -m dealer_lead_bot https://www.somedealership.com
```

```powershell
python -m dealer_lead_bot https://www.somedealership.com --dry-run
```

```powershell
python -m dealer_lead_bot --file sites.txt --out results.csv
```

Useful flags: `--dry-run` (fill the form, stop before submitting), `--headed`
(watch it work), `--attempts N` (vehicles to try per dealership, default 3),
`--delay S` (seconds between sites in batch mode, default 20), `--json`.

Every run writes `artifacts/<host>/result.json` plus screenshots of the homepage,
inventory page, vehicle page, filled form and post-submit state — so each claimed
outcome has an evidence trail.

## Tests

```powershell
uv run pytest
```

97 unit tests cover the heuristics with no network or browser required: VDP URL
matching across platform conventions, the `News`/`Newsletter` false positives in
inventory-link detection, field classification (including the rule that a test
lead is never typed into a credit application), CTA filtering, bot-wall detection
and the before/after confirmation logic.

## Results

Two numbers matter here, and they are different questions.

### 1. Does the pipeline work on sites it can reach?

**10 of 11 dealerships produced a confirmed live submission.** Each of these was a
real inquiry submitted as Test Lead, confirmed by the evidence rules above:

| Dealership | Platform | Inventory found via | Form reached via | Live result |
|---|---|---|---|---|
| criswellchevrolet.com | DealerOn | link scan | Confirm Availability | **confirmed** — `POST /api/lead/save` 2xx + "Thank You" |
| bommaritochevrolet.com | Dealer.com / DealerOn | link scan | Confirm Availability | **confirmed** — "Thank You" + `thankyou` |
| jerrysford.com | DealerOn | url guess | Confirm Availability | **confirmed** — "Thank You" |
| kenganley.com | DealerOn / AutoFi | link scan | Confirm Availability | **confirmed** — "Thank You" |
| vandevere.com | Dealer.com / DealerOn | link scan | Confirm Availability | **confirmed** — `POST /api/lead/save` 2xx |
| hondaofseattle.com | Team Velocity | link scan | Check Availability | **confirmed** |
| lagrangetoyota.com | (unfingerprinted) | link scan | CHECK AVAILABILITY | **confirmed** |
| tomwoodhonda.com | Team Velocity | link scan | I'm Interested | **confirmed** |
| paragonhonda.com | Team Velocity | link scan | CONFIRM AVAILABILITY | **confirmed** |
| happykia.com | Team Velocity | link scan | Confirm Availability | **confirmed** |
| joycehonda.com | Dealer.com / Sincro | link scan | — | `no_form` |

**An honest caveat about that table.** These confirmations accumulated across several
runs as fixes landed; they are not all from one execution of the final code. Re-running
every site live purely to produce a single clean row would mean sending a second real
lead to ten dealerships, and each lead costs a salesperson a phone call. Instead the
final code was validated in one pass in `--dry-run`, which exercises everything except
the submit click:

**Final code, single pass: 10 of 11 sites found the inventory page, opened a vehicle,
located the inquiry form and filled it.** Only `joycehonda.com` failed.

Raw output from every run, with an index explaining what each one shows, is in
[`results/`](results/README.md).

### 2. How many dealership sites can be reached at all?

**Roughly one in three.** Of 23 live dealership sites sampled, 8 were reachable by a
standard automated browser and 15 returned HTTP 403 before serving any content. The
blocking is platform-correlated: every DealerInspire site tested was hard-blocked by
Cloudflare. The full survey, including the two alternative explanations I tested and
ruled out, is in [docs/reachability-survey.md](docs/reachability-survey.md).

The verification set above was therefore drawn from sites that permit automated access.
**On an arbitrary sample of 10 dealership homepages, expect a materially lower success
rate** — most of the shortfall being `blocked_bot_protection`, not pipeline failure.

### What the testing actually caught

The verification runs were worth more than the score. They exposed five real defects:

1. **An ad pixel counted as a submitted lead.** `googleadservices.com` contains the
   substring "lead", so a conversion ping satisfied the lead-POST check. A form that
   silently failed on any site running Google Ads would have reported `confirmed`.
2. **Dealer-group cross-domain redirects.** `bommaritochevrolet.com` serves
   `bommaritochevysouth.com`; matching links against the *input* URL discarded every
   link on the page actually loaded. Two sites failed outright on this.
3. **Forms with no `<form>` element.** Several lead forms are div-based components.
4. **A consent banner covering the submit button.** The scan capped at 60 elements and
   only covered the main frame, so a visible "Deny marketing cookies" button spread
   across seven frames was never found.
5. **Ambient page text sinking a valid form's score.** A genuine inquiry modal carries
   TCPA consent copy ("contact me with offers") and sits beside payment calculators;
   weighting that text heavily scored two working dealerships into the negative. Scoring
   is now driven by the form's own fields.

Each has a regression test, several using the exact string or URL that caused the bug.

## Known limitations

- **CAPTCHA is not solved or bypassed.** When a human-verification challenge
  guards the form the run reports `blocked_captcha` and stops. This is deliberate.
- **Some sites refuse automated browsers outright.** The tool runs a standard
  browser and never spoofs its user agent or patches fingerprinting surfaces, so
  sites fronted by aggressive bot protection return `blocked_bot_protection`.
  Repeated runs against the same site from one IP make this considerably more
  likely, which is why batch mode spaces requests out by default.
- **One lead per run.** The tool deliberately submits a single inquiry per site.
- Dealer group sites that span multiple rooftops may land on one rooftop's inventory.
- **`joycehonda.com` remains unsolved.** A timed "$250 OFF" promotional popup presents a
  lead-shaped form that is not a vehicle inquiry. The tool now declines to submit it --
  reporting `no_form` rather than sending the wrong lead -- but does not reliably reach
  the real inquiry modal behind it.
- **Run artifacts are not committed.** Screenshots show the test mailbox and phone
  number in filled forms, so `artifacts/` is gitignored. Result CSVs are committed:
  they record field *names*, never values.
- The tool submits one inquiry per run and spaces batch requests out by default. Every
  submission creates real work for a real salesperson.
