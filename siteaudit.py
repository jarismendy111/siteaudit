"""
SiteAudit: audit a small-business website from the command line.

    python siteaudit.py example.com
    python siteaudit.py site-one.com site-two.com --json
    python siteaudit.py example.com --pagespeed      # needs PAGESPEED_API_KEY

Reports HTTPS and the certificate, the mobile viewport, response time,
contact calls-to-action, online booking, structured data, thin or outdated
content, dead or parked domains, free-builder badges, and Google Ads /
Meta Pixel tags already on the site, then a 0-100 site score from ten
weighted checks (config.SCORE_WEIGHTS).
"""
import argparse
import json
import os
import sys
from dataclasses import asdict

from site_auditor import apply_pagespeed_score, audit_website, audit_websites_concurrently, site_score

try:  # optional: read PAGESPEED_API_KEY from a .env file
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

PASS, WARN, FAIL, INFO = "PASS", "WARN", "FAIL", "INFO"


def _yes_no(ok, label, good, bad, bad_status=WARN):
    return (PASS, label, good) if ok else (bad_status, label, bad)


def report_rows(r):
    """(status, check, detail) rows for one AuditResult."""
    if r.skipped_by_robots:
        return [(INFO, "robots.txt", "the site asks bots not to crawl it (run with --ignore-robots to audit anyway)")]

    rows = [_yes_no(r.is_https, "HTTPS", "served over HTTPS", "not served over HTTPS", FAIL)]
    if r.ssl_warning or not r.ssl_valid:
        rows.append((FAIL, "Certificate", "invalid certificate: visitors see a security warning"))

    if r.is_site_down or (not r.reachable and r.fetch_error):
        rows.append((FAIL, "Site up", r.fetch_error or "down, parked or not responding"))
        return rows
    if r.likely_blocked:
        rows.append((WARN, "Readable", f"bot protection answered (HTTP {r.status_code}); content not checked"))
        return rows

    if r.pagespeed_score is not None:
        rows.append(_yes_no(not r.is_slow, "Speed (PageSpeed mobile)", f"{r.pagespeed_score}/100", f"{r.pagespeed_score}/100 (slow)"))
    elif r.load_time_seconds is not None:
        rows.append(_yes_no(not r.is_slow, "Response time", f"{r.load_time_seconds:.1f}s", f"{r.load_time_seconds:.1f}s (slow)"))

    if not r.content_checked:
        rows.append((INFO, "Content", "page could not be read, content checks skipped"))
        return rows

    rows.append(_yes_no(r.has_viewport_meta, "Mobile viewport", "set", "missing: page won't scale on phones", FAIL))
    rows.append(_yes_no(r.has_cta, "Call to action", "click-to-call / contact link found", "no clear way to call or contact"))
    rows.append(_yes_no(r.has_contact_form, "Contact form", "found", "none found"))
    rows.append((PASS if r.has_booking else INFO, "Online booking", "found" if r.has_booking else "none found"))
    rows.append(_yes_no(r.has_structured_data, "Structured data", "schema.org markup found", "no schema.org / JSON-LD markup"))
    rows.append(_yes_no(not r.is_thin_content, "Content", f"{r.word_count} words", f"thin: {r.word_count} words"))
    if r.copyright_year:
        rows.append(_yes_no(not r.is_outdated_copyright, "Copyright year", str(r.copyright_year), f"{r.copyright_year} (looks outdated)"))
    else:
        rows.append((INFO, "Copyright year", "none found"))
    rows.append(_yes_no(not r.has_builder_badge, "Builder badge", "none",
                        f"free-builder badge ({r.builder_badge_matched})" if r.builder_badge_matched else "free-builder badge"))

    tags = [name for flag, name in ((r.google_ads_tag, "Google Ads tag"), (r.meta_pixel, "Meta Pixel")) if flag]
    rows.append((INFO, "Ad tags", ", ".join(tags) if tags else "none found"))
    kinds = [name for flag, name in ((r.franchise, "franchise"), (r.referral_network, "lead-referral network"),
                                     (r.nonprofit, "nonprofit")) if flag]
    if kinds:
        rows.append((INFO, "Business type", ", ".join(kinds)))
    if r.founded_year:
        rows.append((INFO, "Founded", f"{r.founded_year} ({r.years_in_business} years)"))
    return rows


def print_report(label, r):
    target = r.final_url or label
    status = f" (HTTP {r.status_code})" if r.status_code else ""
    print(f"\n{label} -> {target}{status}")
    rows = report_rows(r)
    width = max(len(check) for _, check, _ in rows)
    for state, check, detail in rows:
        print(f"  {state:<4}  {check:<{width}}  {detail}")
    counts = {s: sum(1 for st, _, _ in rows if st == s) for s in (PASS, WARN, FAIL)}
    print(f"  {counts[PASS]} passed, {counts[WARN]} warnings, {counts[FAIL]} failed")
    score = site_score(r)
    print(f"  Site score: {score}/100" if score is not None else "  Site score: not scored (the page couldn't be read)")


def as_json(r):
    data = asdict(r)
    for noisy in ("site_text", "owner_candidates"):
        data.pop(noisy, None)
    data["site_score"] = site_score(r)
    return data


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit small-business websites.")
    parser.add_argument("urls", nargs="+", help="site URLs or bare domains")
    parser.add_argument("--json", action="store_true", help="print raw results as JSON")
    parser.add_argument("--ignore-robots", action="store_true", help="audit even if robots.txt disallows it")
    parser.add_argument("--pagespeed", action="store_true",
                        help="use Google PageSpeed Insights for speed (needs PAGESPEED_API_KEY)")
    args = parser.parse_args(argv)

    respect = not args.ignore_robots
    if len(args.urls) == 1:
        results = {args.urls[0]: audit_website(args.urls[0], respect_robots=respect)}
    else:
        results = audit_websites_concurrently(args.urls, respect_robots=respect)

    if args.pagespeed:
        key = os.environ.get("PAGESPEED_API_KEY")
        if not key:
            print("--pagespeed needs PAGESPEED_API_KEY set; using response time instead.", file=sys.stderr)
        else:
            for url, result in results.items():
                if result.content_checked:
                    apply_pagespeed_score(result, url if "://" in url else "https://" + url, key)

    ordered = [(u, results[u]) for u in dict.fromkeys(args.urls) if u in results]
    if args.json:
        print(json.dumps({u: as_json(r) for u, r in ordered}, indent=2, default=str))
    else:
        for url, result in ordered:
            print_report(url, result)


if __name__ == "__main__":
    main()
