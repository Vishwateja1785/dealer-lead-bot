# Reachability survey — how many dealership sites allow an automated browser?

**Date:** 2026-12-20 · **Method:** load each homepage once in Playwright-driven
Chrome (real Chrome build, no user-agent spoofing, no fingerprint patching),
wait for render, classify the result.

This survey exists because it determines the ceiling on the tool's success rate,
and that ceiling is a property of the dealership web ecosystem, not of the
pipeline.

## Result

28 candidate domains probed. 3 were parked/for-sale domains and 2 did not
resolve, leaving **23 live dealership sites**:

| Classification | Count | Share |
|---|---:|---:|
| Reachable by a standard automated browser | **8** | **35%** |
| Hard-blocked (HTTP 403 before any content) | 15 | 65% |

## The blocking is platform-correlated, not random

Every DealerInspire-hosted site in the sample returned `403` on first contact,
serving a Cloudflare block page from `*.websites.dealerinspire.com`:

| Domain | Status | Block origin |
|---|---|---|
| mccluskeychevrolet.com | 403 | `gm.websites.dealerinspire.com` |
| westherr.com | 403 | `retail.websites.dealerinspire.com` |
| suntrup.com | 403 | `retail.websites.dealerinspire.com` |
| walserauto.com | 403 | `retail.websites.dealerinspire.com` |
| germainhonda.com | 403 | `honda.websites.dealerinspire.com` |
| hillerford.com | 403 | `retail.websites.dealerinspire.com` |

These were domains not previously contacted from this IP, so the blocks are not
accumulated IP reputation from earlier testing.

## Two alternative explanations were tested and ruled out

**1. Is it this IP's reputation rather than automation detection?**
No. `mccluskeychevrolet.com` was loaded in an ordinary interactive browser from
the same IP and the real dealership page rendered normally. The block
distinguishes the automated browser from the interactive one.

**2. Is it a managed challenge that simply needs more time?**
No. Five DealerInspire sites were polled for 28 seconds each after load. None
resolved. The response is `Sorry, you have been blocked` — a Cloudflare WAF
block, not an interstitial that clears itself. (A separate observation: the
*interactive* browser did see a `Verifying you are human` interstitial that
cleared on its own, confirming the two paths are treated differently.)

## Consequence

Getting past this would require defeating bot detection — spoofing the user
agent, patching `navigator.webdriver` and related fingerprinting surfaces, or
routing through residential proxies. **This tool does not do that, by design.**
It runs a standard browser, identifies itself honestly, and reports
`blocked_bot_protection` when a site refuses it.

The practical effect is that on an arbitrary sample of dealership homepages,
roughly one in three is reachable at all. The tool's measured performance should
therefore be read as two separate numbers: how often it succeeds on sites that
permit automated access, and how often an arbitrary site permits access.
