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

65 unit tests cover the heuristics with no network or browser required: VDP URL
matching across platform conventions, the `News`/`Newsletter` false positives in
inventory-link detection, field classification (including the rule that a test
lead is never typed into a credit application), CTA filtering, bot-wall detection
and the before/after confirmation logic.

## Results

_To be completed after the verification run._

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
