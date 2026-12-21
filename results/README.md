# Verification evidence

Raw output from the runs described in the project README's Results section.
Each row records the outcome, the platform fingerprint, which strategy found
the inventory page, how the form was reached, which field *kinds* were filled
(never their values) and the confirmation evidence collected.

| File | What it is |
|---|---|
| `01-first-live-run.csv` | First live run over the 10-site verification set. 5 confirmed; the 5 failures drove the fixes below. |
| `02-live-after-fixes.csv` | The 5 failures re-run live after fixing cross-domain redirects, div-based forms and consent banners. 3 more confirmed. |
| `03-live-final-retries.csv` | Final live retries of the last two. Bommarito confirmed; joycehonda still unresolved. |
| `04-final-code-single-pass-dryrun.csv` | The **final** code over all 11 sites in one pass, in `--dry-run`. 10/11 reached and filled the inquiry form. |

Screenshots for every run are written to `artifacts/<host>/` but are not
committed: they show the test mailbox and phone number in filled forms.
