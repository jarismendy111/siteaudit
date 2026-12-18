# SiteAudit

[![tests](https://github.com/jarismendy111/siteaudit/actions/workflows/tests.yml/badge.svg)](https://github.com/jarismendy111/siteaudit/actions/workflows/tests.yml)

Audit a small-business website from the command line: security, mobile
readiness, speed, ways to get in touch, freshness, and red flags like parked
domains or free-builder badges, rolled up into a 0-100 site score.

I built SiteAudit as the website-checking engine of the lead-research tool I
use at my web agency in Miami. Before I pitch a local business, it tells me
whether their site is actually working for them.

![SiteAudit report: example.com scores 58/100, aascalesagency.com scores 100/100](docs/report.png)

```
$ python siteaudit.py example.com aascalesagency.com

example.com -> https://example.com/ (HTTP 200)
  PASS  HTTPS            served over HTTPS
  PASS  Response time    0.3s
  PASS  Mobile viewport  set
  WARN  Call to action   no clear way to call or contact
  WARN  Contact form     none found
  INFO  Online booking   none found
  WARN  Structured data  no schema.org / JSON-LD markup
  WARN  Content          thin: 27 words
  INFO  Copyright year   none found
  PASS  Builder badge    none
  INFO  Ad tags          none found
  4 passed, 4 warnings, 0 failed
  Site score: 58/100

aascalesagency.com -> https://aascalesagency.com/ (HTTP 200)
  PASS  HTTPS            served over HTTPS
  PASS  Response time    0.4s
  PASS  Mobile viewport  set
  PASS  Call to action   click-to-call / contact link found
  PASS  Contact form     found
  INFO  Online booking   none found
  PASS  Structured data  schema.org markup found
  PASS  Content          1827 words
  PASS  Copyright year   2026
  PASS  Builder badge    none
  INFO  Ad tags          none found
  9 passed, 0 warnings, 0 failed
  Site score: 100/100
```

## What it checks

| Area | Check |
| --- | --- |
| Security | Served over HTTPS; certificate valid (no "connection is not private" warning) |
| Status | Site down, parked or for-sale domain; bot protection (403/429/503) reported as "couldn't read", not "down" |
| Speed | Response time over 3 s, or the Google PageSpeed mobile score with `--pagespeed` |
| Mobile | Viewport meta tag |
| Getting in touch | Click-to-call or contact link, contact form, online booking (Zocdoc, Calendly, Vagaro, Square and more) |
| Search | schema.org / JSON-LD structured data |
| Content | Thin pages (under 150 words), copyright year of 2019 or earlier |
| Platform | Free site-builder badges (Wix, Weebly, GoDaddy and others) |
| Marketing | Google Ads and Meta Pixel tags, including inside the site's Google Tag Manager container |
| Business type | Franchise, lead-referral network, nonprofit |

The JSON output also carries the year founded, the owner's or doctor's name and
the contact emails published on the site.

## The site score

Ten of the checks are weighted by what a failure costs a small business, and
the weights add up to 100:

| Check | Weight |
| --- | --- |
| HTTPS | 15 |
| Mobile viewport | 15 |
| Call to action (click-to-call or contact link) | 15 |
| Valid certificate | 10 |
| Speed (response in 3 s or less, or PageSpeed 50+) | 10 |
| Contact form | 10 |
| Content (150 words or more) | 10 |
| Structured data | 5 |
| Copyright year (2020 or later) | 5 |
| No free-builder badge | 5 |

A check that can't run (a page with no copyright line, say) is left out and
the rest are rescaled. A site that is down, parked or behind a certificate
warning scores 0. A page SiteAudit couldn't read (robots.txt, bot protection)
isn't scored. Online booking and ad tags are reported but not scored: plenty of
good businesses need neither.

## Run it

```
pip install -r requirements.txt

python siteaudit.py example.com
python siteaudit.py site-one.com site-two.com   # several sites, audited in parallel
python siteaudit.py example.com --json          # every field, machine-readable
python siteaudit.py example.com --pagespeed     # needs PAGESPEED_API_KEY in your environment or a .env file
```

Tested with Python 3.12.

## Tests

```
pip install -r requirements-dev.txt
python -m pytest
```

The tests run offline: every page comes from a fixture in `tests/`, never from
the network. GitHub Actions runs them on every push.

## How it works

- `site_auditor.py` fetches the homepage, plus the about/team page and, when
  needed, the contact page. It parses the HTML with BeautifulSoup, runs the
  checks above and returns an `AuditResult` dataclass.
- `audit_websites_concurrently()` audits many sites in a thread pool, because
  the work is network wait rather than CPU.
- `names.py` tells a provider's own name ("Jane Doe MD") apart from a business
  name, so the owner's name can be picked out of a page.
- `site_score()` turns ten of the checks into the 0-100 score, using the
  weights in `config.SCORE_WEIGHTS`.
- `config.py` holds the thresholds, the score weights and the text patterns
  for parked domains, builder badges, franchises, referral networks and
  nonprofits.
- `siteaudit.py` is the command line: it turns each `AuditResult` into the
  PASS / WARN / FAIL report and the score.

## Being polite

SiteAudit respects robots.txt unless you pass `--ignore-robots`, identifies
itself as `SiteAuditBot/1.0`, and audits at most 10 sites at a time.

## License

MIT. See [LICENSE](LICENSE).
