# SiteAudit

Audit a small-business website from the command line: security, mobile
readiness, speed, ways to get in touch, freshness, and red flags like parked
domains or free-builder badges.

I built SiteAudit as the website-checking engine of the lead-research tool I
use at my web agency in Miami. Before I pitch a local business, it tells me
whether their site is actually working for them.

```
$ python siteaudit.py example.com aascalesagency.com

example.com -> https://example.com/ (HTTP 200)
  PASS  HTTPS            served over HTTPS
  WARN  Response time    7.5s (slow)
  PASS  Mobile viewport  set
  WARN  Call to action   no clear way to call or contact
  WARN  Contact form     none found
  INFO  Online booking   none found
  WARN  Structured data  no schema.org / JSON-LD markup
  WARN  Content          thin: 27 words
  INFO  Copyright year   none found
  PASS  Builder badge    none
  INFO  Ad tags          none found
  3 passed, 5 warnings, 0 failed

aascalesagency.com -> https://aascalesagency.com/ (HTTP 200)
  PASS  HTTPS            served over HTTPS
  PASS  Response time    1.3s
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

## Run it

```
pip install -r requirements.txt

python siteaudit.py example.com
python siteaudit.py site-one.com site-two.com   # several sites, audited in parallel
python siteaudit.py example.com --json          # every field, machine-readable
python siteaudit.py example.com --pagespeed     # needs PAGESPEED_API_KEY in your environment or a .env file
```

Tested with Python 3.12.

## How it works

- `site_auditor.py` fetches the homepage, plus the about/team page and, when
  needed, the contact page. It parses the HTML with BeautifulSoup, runs the
  checks above and returns an `AuditResult` dataclass.
- `audit_websites_concurrently()` audits many sites in a thread pool, because
  the work is network wait rather than CPU.
- `names.py` tells a provider's own name ("Jane Doe MD") apart from a business
  name, so the owner's name can be picked out of a page.
- `config.py` holds the thresholds and the text patterns for parked domains,
  builder badges, franchises, referral networks and nonprofits.
- `siteaudit.py` is the command line: it turns each `AuditResult` into the
  PASS / WARN / FAIL report.

## Being polite

SiteAudit respects robots.txt unless you pass `--ignore-robots`, identifies
itself as `SiteAuditBot/1.0`, and audits at most 10 sites at a time.
