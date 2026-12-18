"""SiteAudit tests. They run offline: every page comes from the fixtures
below, never from the network."""
import json

import pytest
import requests
from bs4 import BeautifulSoup

import siteaudit as cli
import site_auditor as sa
from config import SCORE_WEIGHTS
from names import is_person_name

ABOUT = "We repair and replace roofs across Miami-Dade and Broward. " * 20

GOOD_PAGE = f"""<html><head><title>Acme Roofing | Miami roof repair</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<script type="application/ld+json">{{"@type": "RoofingContractor", "name": "Acme Roofing"}}</script>
</head><body>
<a href="tel:+13055550100">Call (305) 555-0100</a>
<form><input type="email" name="email"><textarea name="message"></textarea><button>Send</button></form>
<p>{ABOUT}</p>
<footer>© 2015–2026 Acme Roofing</footer>
</body></html>"""

WEAK_PAGE = """<html><head><title>Joe's</title></head>
<body><p>Welcome to our site.</p><p>© 2017 Joe's Plumbing</p></body></html>"""


class FakeResponse:
    def __init__(self, url, text, status_code=200):
        self.url, self.text, self.status_code = url, text, status_code
        self.headers = {"Content-Type": "text/html; charset=utf-8"}


@pytest.fixture
def offline(monkeypatch):
    """Serve pages from a dict instead of the network; robots.txt allows all."""
    pages = {}

    def fake_fetch(url, timeout, verify=True):
        if url in pages:
            return FakeResponse(url, pages[url]), None
        return None, requests.exceptions.ConnectionError("not in the test fixtures")

    monkeypatch.setattr(sa, "_fetch", fake_fetch)
    monkeypatch.setattr(sa, "_allowed_by_robots", lambda url: True)
    return pages


def soup(html):
    return BeautifulSoup(html, "html.parser")


def cloudflare_encode(email, key=0x42):
    """Cloudflare's email obfuscation: a key byte, then every character XOR the key."""
    return f"{key:02x}" + "".join(f"{ord(c) ^ key:02x}" for c in email)


# ---- The score ----

def test_score_is_ten_checks_weighted_to_100():
    assert len(SCORE_WEIGHTS) == 10
    assert sum(SCORE_WEIGHTS.values()) == 100


def test_healthy_site_passes_every_check(offline):
    offline["https://acmeroofing.example"] = GOOD_PAGE
    r = sa.audit_website("acmeroofing.example")
    assert r.content_checked and r.is_https and r.has_viewport_meta
    assert r.has_cta and r.has_contact_form and r.has_structured_data
    assert not r.is_thin_content
    assert r.copyright_year == 2026 and not r.is_outdated_copyright
    assert sa.site_score(r) == 100


def test_weak_site_fails_the_basics(offline):
    offline["http://joes.example"] = WEAK_PAGE
    r = sa.audit_website("http://joes.example")
    rows = {check: state for state, check, _ in cli.report_rows(r)}
    assert rows["HTTPS"] == "FAIL"
    assert rows["Mobile viewport"] == "FAIL"
    assert rows["Call to action"] == "WARN"
    assert rows["Content"] == "WARN"
    assert rows["Copyright year"] == "WARN"
    # Only speed (10) and "no builder badge" (5) pass.
    assert sa.site_score(r) == 15


def test_unreadable_page_is_not_scored_and_dead_site_scores_zero():
    blocked = sa.AuditResult(reachable=True, is_https=True, status_code=403, likely_blocked=True)
    assert cli.report_rows(blocked)[-1][:2] == ("WARN", "Readable")
    assert sa.site_score(blocked) is None
    assert sa.site_score(sa.AuditResult(fetch_error="failed to resolve", is_site_down=True)) == 0


# ---- The command line ----

def test_cli_prints_the_report_and_score(offline, capsys):
    offline["https://acmeroofing.example"] = GOOD_PAGE
    cli.main(["acmeroofing.example"])
    out = capsys.readouterr().out
    assert "PASS  HTTPS" in out
    assert "Site score: 100/100" in out


def test_cli_json_carries_the_score_but_not_the_page_text(offline, capsys):
    offline["https://acmeroofing.example"] = GOOD_PAGE
    cli.main(["acmeroofing.example", "--json"])
    data = json.loads(capsys.readouterr().out)["acmeroofing.example"]
    assert data["site_score"] == 100
    assert "site_text" not in data


# ---- Page checks ----

@pytest.mark.parametrize("text, year", [
    ("© 2015–2026 Acme Roofing", 2026),          # a range counts as its latest year
    ("Copyright © 2010 - 2026 Acme", 2026),
    ("Copyright 2019. All rights reserved.", 2019),
    ("No footer here", None),
])
def test_copyright_year(text, year):
    assert sa._extract_copyright_year(text) == year


def test_call_to_action_and_structured_data():
    assert sa._has_contact_cta(soup('<a href="tel:+13055550100">Call us</a>'), "Call us")
    assert sa._has_contact_cta(soup("<p>Call (305) 555-0100</p>"), "Call (305) 555-0100")
    assert not sa._has_contact_cta(soup("<p>Welcome</p>"), "Welcome")
    assert sa._has_structured_data(soup('<script type="application/ld+json">{}</script>'))
    assert not sa._has_structured_data(soup("<p>Welcome</p>"))


# ---- Emails, Instagram and names ----

def test_decode_cloudflare_email():
    assert sa._decode_cfemail(cloudflare_encode("info@acmeroofing.com")) == "info@acmeroofing.com"
    assert sa._decode_cfemail("not-hex") is None


@pytest.mark.parametrize("raw, email", [
    ("Info@www.AcmeRoofing.com.", "info@acmeroofing.com"),   # "www." typo and trailing dot fixed
    ("user@example.com", None),                              # template placeholder
    ("logo@2x.png", None),                                   # an image file name
])
def test_clean_email(raw, email):
    assert sa._clean_email(raw) == email


def test_extract_emails_in_page_order_without_duplicates():
    page = soup(f"""
        <a href="mailto:maria@acmeroofing.com?subject=Quote">Email Maria</a>
        <span data-cfemail="{cloudflare_encode('office@acmeroofing.com')}">[email protected]</span>
        <p>Write to maria@acmeroofing.com or your@email.com</p>""")
    assert sa._extract_emails(page) == ["maria@acmeroofing.com", "office@acmeroofing.com"]


def test_pick_business_email_prefers_a_person_at_the_business_domain():
    emails = ["careers@acmeroofing.com", "jane.wixpartner@gmail.com",
              "info@acmeroofing.com", "maria@acmeroofing.com"]
    site = "https://www.acmeroofing.com"
    assert sa.pick_business_email(emails, site, "Acme Roofing") == "maria@acmeroofing.com"
    ranked = [e for e, _ in sa.rank_business_emails(emails, site, "Acme Roofing")]
    assert ranked == ["maria@acmeroofing.com", "info@acmeroofing.com"]  # no jobs inbox, no web designer


@pytest.mark.parametrize("url, handle", [
    ("https://www.instagram.com/acmeroofingmiami/", "acmeroofingmiami"),
    ("https://instagram.com/p/C1234abcd/", None),    # a post, not a profile
    ("https://instagram.com/squarespace", None),     # the builder's unfilled template link
    ("https://facebook.com/acmeroofing", None),
])
def test_extract_instagram_handle(url, handle):
    assert sa.extract_instagram_handle(url) == handle


@pytest.mark.parametrize("name, person", [
    ("Jane Doe MD", True),
    ("Ana Rivera", True),
    ("Acme Roofing Services", False),
])
def test_is_person_name(name, person):
    assert is_person_name(name) is person
