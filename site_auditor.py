"""
Fetches a business's website (homepage, plus its about/team page and, when
needed, its contact page) and collects what a site audit needs: whether
it's a real working site, ad tags already on it (Google Ads / Meta Pixel),
online booking, a contact form, a team page, years in business, the owner's
or doctor's name, published emails, and the page text (for high-ticket
services). Also the older checks (HTTPS, viewport, builder badges, parked
pages, ...) that decide whether a site counts at all.

Returns an AuditResult; siteaudit.py turns it into a readable report.
"""
import json
import re
import time
import warnings
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from urllib.parse import unquote, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from names import is_person_name
from config import (
    AUDIT_MAX_WORKERS,
    BUILDER_BADGE_SIGNATURES,
    FRANCHISE_SITE_PATTERNS,
    NONPROFIT_SITE_PATTERNS,
    NONPROFIT_STRONG_PATTERNS,
    OUTDATED_YEAR_THRESHOLD,
    PARKED_DOMAIN_SIGNATURES,
    REFERRAL_NETWORK_PATTERNS,
    REQUEST_TIMEOUT_SECONDS,
    SCORE_WEIGHTS,
    SLOW_LOAD_THRESHOLD_SECONDS,
    THIN_CONTENT_WORD_THRESHOLD,
    USER_AGENT,
)

REFERRAL_NETWORK_RE = re.compile("|".join(REFERRAL_NETWORK_PATTERNS))
FRANCHISE_SITE_RE = re.compile("|".join(FRANCHISE_SITE_PATTERNS))
NONPROFIT_STRONG_RE = re.compile("|".join(NONPROFIT_STRONG_PATTERNS), re.IGNORECASE)
NONPROFIT_WEAK_RES = [re.compile(p, re.IGNORECASE) for p in NONPROFIT_SITE_PATTERNS]


def looks_nonprofit(text):
    """A strong sign (free clinic, FQHC) or 2+ different weak ones."""
    if NONPROFIT_STRONG_RE.search(text):
        return True
    return sum(1 for r in NONPROFIT_WEAK_RES if r.search(text)) >= 2

# The year after the copyright sign, plus the end of a range ("© 2010-2026").
COPYRIGHT_YEAR_RE = re.compile(
    r"(?:©|\(c\)|copyright)\s*\D{0,15}?(20\d{2}|19\d{2})(?:\s*[-–—]\s*(20\d{2}|19\d{2}))?", re.IGNORECASE
)
PHONE_RE = re.compile(r"(\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4})")
INSTAGRAM_URL_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/([a-zA-Z0-9_.]+)", re.IGNORECASE
)
# Instagram's own reserved path segments — never real handles, so a link to
# one of these doesn't count as "found this business's Instagram."
INSTAGRAM_NON_HANDLE_PATHS = {
    "p", "reel", "reels", "tv", "explore", "accounts", "stories", "direct", "about",
    "invites", "invite", "legal", "developer", "developers", "business", "creators",
    "web", "lite", "directory", "api",
}

# Website builders/e-commerce platforms often leave an unfilled "social icon"
# template link pointing at the PLATFORM's own Instagram (e.g. a Squarespace
# site's footer icon literally links to instagram.com/squarespace until the
# owner customizes it). A link to one of these is the platform's account,
# never the business's — always reject it.
INSTAGRAM_PLATFORM_HANDLES = {
    "wix", "squarespace", "shopify", "godaddy", "weebly", "wordpress",
    "facebook", "instagram", "google", "yelp", "doordash", "ubereats",
    "grubhub", "toasttab", "clover", "hubspot", "mailchimp", "canva",
    "elementor", "webflow", "bigcommerce", "wixstudio",
}


def extract_instagram_handle(url):
    """Pull an @handle out of an instagram.com URL, or None if it's not a
    real business profile link (a /p/... post link, the bare homepage, a
    website-builder's own unfilled template link, etc.)."""
    if not url:
        return None
    match = INSTAGRAM_URL_RE.search(url)
    if not match:
        return None
    handle = match.group(1).strip("/").split("/")[0]
    if not handle:
        return None
    handle_lower = handle.lower()
    if handle_lower in INSTAGRAM_NON_HANDLE_PATHS or handle_lower in INSTAGRAM_PLATFORM_HANDLES:
        return None
    return handle


def _find_instagram_link(soup):
    for a in soup.find_all("a", href=True):
        handle = extract_instagram_handle(a["href"])
        if handle:
            return f"https://instagram.com/{handle}"
    return None


# ---- Contact email (the business's own published address) ----
EMAIL_RE = re.compile(r"[a-z0-9][a-z0-9._%+-]{0,63}@[a-z0-9][a-z0-9.-]{0,252}\.[a-z]{2,24}", re.IGNORECASE)
# Addresses that appear on small-business sites but aren't the business's
# inbox: builder/error-tracking addresses and unfilled template placeholders.
JUNK_EMAIL_DOMAINS = {
    "sentry.io", "wixpress.com", "sentry.wixpress.com", "sentry-next.wixpress.com",
    "example.com", "example.org", "domain.com", "yourdomain.com", "yoursite.com",
    "website.com", "mysite.com", "email.com", "company.com", "test.com",
    "godaddy.com", "squarespace.com", "wix.com", "wordpress.com", "sentry.wixpress",
}
JUNK_EMAIL_LOCALS = {
    "user", "name", "email", "your", "youremail", "yourname", "you", "johndoe",
    "john.doe", "jane.doe", "example", "test", "noreply", "no-reply", "donotreply",
    "do-not-reply", "username",
}
# Inboxes that exist but are the wrong place for a sales pitch.
WRONG_INBOX_LOCALS = {
    "hr", "careers", "career", "jobs", "job", "recruiting", "recruitment", "employment",
    "hiring", "privacy", "legal", "accessibility", "ada", "abuse", "unsubscribe", "billing",
    "accounting", "accountspayable", "ap", "ar", "payroll", "finance", "compliance", "it",
    "webmaster", "web", "media", "press", "vendors", "credentialing", "records",
}
# The site's web designer / SEO agency leaving their own address on it
# (e.g. "jane.wixpartner@gmail.com", "seo@agency.example").
DESIGNER_LOCAL_HINTS = ("wixpartner", "webdesign", "websitedesign")
FILE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".css", ".js")
# Personal mailboxes — owner-run shops often use one instead of a domain email.
FREE_MAIL_DOMAINS = {
    "gmail.com", "googlemail.com", "yahoo.com", "ymail.com", "outlook.com", "hotmail.com",
    "live.com", "msn.com", "icloud.com", "me.com", "mac.com", "aol.com", "att.net",
    "sbcglobal.net", "bellsouth.net", "comcast.net", "verizon.net", "cox.net",
    "charter.net", "earthlink.net", "protonmail.com", "proton.me",
}
# Words too common to prove an email domain belongs to this business.
GENERIC_NAME_TOKENS = {
    "the", "and", "center", "centre", "studio", "studios", "fitness", "yoga", "spa", "skin",
    "care", "health", "medical", "clinic", "services", "service", "group", "inc", "llc",
    "company", "florida", "texas", "dermatology", "aesthetics", "electric", "electrical",
}


def _decode_cfemail(hex_string):
    """Cloudflare's email obfuscation: first byte is the XOR key."""
    try:
        data = bytes.fromhex(hex_string)
        return "".join(chr(b ^ data[0]) for b in data[1:])
    except (ValueError, IndexError):
        return None


def _clean_email(raw):
    if not raw:
        return None
    email = raw.strip().strip(".,;:'\"<>()[]").lower()
    if not EMAIL_RE.fullmatch(email) or email.endswith(FILE_SUFFIXES):
        return None
    local, domain = email.rsplit("@", 1)
    if domain.startswith("www."):  # "name@www.business.com" typo on the site
        domain = domain[4:]
        email = local + "@" + domain
    if local in JUNK_EMAIL_LOCALS or domain in JUNK_EMAIL_DOMAINS or domain.endswith(".wixpress.com"):
        return None
    if re.fullmatch(r"[0-9a-f]{16,}", local):  # tracking hashes (e.g. Sentry keys)
        return None
    return email


def _extract_emails(soup):
    """Emails the page publishes, in page order: mailto links, Cloudflare-
    protected addresses, JSON-LD "email" fields, then visible text."""
    found = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith("mailto:"):
            found.append(unquote(href[7:].split("?")[0]))
        elif "/cdn-cgi/l/email-protection#" in href:
            found.append(_decode_cfemail(href.split("#", 1)[1]))
    for el in soup.find_all(attrs={"data-cfemail": True}):
        found.append(_decode_cfemail(el["data-cfemail"]))
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        found.extend(EMAIL_RE.findall(script.string or ""))
    found.extend(EMAIL_RE.findall(soup.get_text(separator=" ", strip=True)))
    emails = []
    for raw in found:
        email = _clean_email(raw)
        if email and email not in emails:
            emails.append(email)
    return emails


def _is_free_mail(domain):
    return domain in FREE_MAIL_DOMAINS or domain.endswith(".rr.com")


def _name_tokens(*texts):
    tokens = set()
    for text in texts:
        for t in re.findall(r"[a-z0-9]+", (text or "").lower()):
            if len(t) >= 4 and t not in GENERIC_NAME_TOKENS:
                tokens.add(t)
    return tokens


# Shared inboxes: fine, but a named person's address beats them.
GENERIC_INBOX_LOCALS = {
    "info", "office", "hello", "hi", "contact", "contactus", "contact-us", "admin", "mail",
    "email", "team", "frontdesk", "front.desk", "front-desk", "reception", "inquiries",
    "inquiry", "enquiries", "general", "staff", "welcome", "connect", "help", "questions",
    "patients", "patientcare", "newpatients", "clients", "smile", "smiles", "care",
    "consult", "consults", "consultation", "consultations", "patient", "newpatient",
    "concierge", "coordinator", "manager", "office.manager", "officemanager", "practice",
    "receptionist", "dental", "spa", "clinic", "law", "legal", "pools", "roofing",
    "supervisor", "director", "management", "manager", "operations", "ops",
    "doctor", "doctors", "surgeon", "nurse", "frontoffice",
}
# Inboxes that route to a queue, not a decision maker: last resort.
LOW_PRIORITY_LOCALS = {
    "sales", "support", "appointments", "appointment", "appt", "appts", "booking", "bookings",
    "book", "schedule", "scheduling", "service", "services", "customerservice", "cs",
    "marketing", "newsletter", "orders", "estimates", "estimate", "quotes", "quote",
    "requests", "leads", "intake", "referrals", "records", "insurance", "accounts", "billing",
}


def email_kind(email, business_name="", owner_name=""):
    """'named' for a person's address (jane@, dr.lopez@, jsmith@), else
    'generic' (info@, office@, sales@ ...)."""
    local = email.split("@", 1)[0].lower()
    bare = re.sub(r"[^a-z]", "", local)
    if local in GENERIC_INBOX_LOCALS or local in LOW_PRIORITY_LOCALS or bare in GENERIC_INBOX_LOCALS:
        return "generic"
    owner_tokens = [t for t in re.findall(r"[a-z]+", (owner_name or "").lower()) if len(t) >= 3 and t != "dr"]
    if any(t in bare for t in owner_tokens):
        return "named"
    if re.match(r"dr[a-z]{3,}", bare):  # drlopez@, dr.smith@
        return "named"
    words = re.findall(r"[a-z0-9]+", (business_name or "").lower())
    initials = "".join(w[0] for w in words if w not in ("the", "of", "and"))
    if len(bare) < 3 or (len(initials) >= 2 and bare in (initials, initials[:len(bare)])):
        return "generic"
    if any(t in bare for t in _name_tokens(business_name) if len(t) >= 4):
        return "generic"
    return "named"


def rank_business_emails(emails, site_url, business_name="", owner_name=""):
    """Every usable address, best first, as (email, 'named'|'generic').
    Order: a named person at their own domain, a named personal mailbox
    (owner-run shops use Gmail), the own-domain shared inbox (info@,
    office@), a personal mailbox, another domain carrying a word of the
    business name ("Acme Skin" -> acmeskinmiami.com), and queue inboxes
    (sales@, support@, appointments@) last. Vendor, lab, agency and
    web-designer addresses never qualify."""
    host = (urlparse(site_url or "").hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    site_label = host.rsplit(".", 1)[0] if host else ""
    tokens = _name_tokens(business_name, site_label)

    def rank(email):
        local, domain = email.rsplit("@", 1)
        if local in WRONG_INBOX_LOCALS or any(h in local for h in DESIGNER_LOCAL_HINTS):
            return None
        kind = email_kind(email, business_name, owner_name)
        queue = local in LOW_PRIORITY_LOCALS
        own = bool(host) and (domain == host or host.endswith("." + domain) or domain.endswith("." + host))
        if own:
            return (6 if queue else 0 if kind == "named" else 2), kind
        if _is_free_mail(domain):
            return (7 if queue else 1 if kind == "named" else 3), kind
        label = domain.rsplit(".", 1)[0]
        if any(t in label for t in tokens):
            return (8 if queue else 4), kind
        return None

    ranked = []
    for i, e in enumerate(emails or []):
        r = rank(e)
        if r is not None:
            ranked.append((r[0], i, e, r[1]))
    return [(e, kind) for _, _, e, kind in sorted(ranked)]


def pick_business_email(emails, site_url, business_name="", owner_name=""):
    """The address to pitch, or None (see rank_business_emails)."""
    ranked = rank_business_emails(emails, site_url, business_name, owner_name)
    return ranked[0][0] if ranked else None


def _find_contact_page(soup, base_url):
    """Same-site link to a contact page ("Contact", "/contact-us"), or None."""
    base_host = urlparse(base_url).hostname
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        text = a.get_text(" ", strip=True).lower()
        if href.lower().startswith(("mailto:", "tel:", "#", "javascript:")):
            continue
        if "contact" in href.lower() or text.startswith("contact"):
            try:
                url = urljoin(base_url, href)
                same_site = urlparse(url).hostname == base_host
            except ValueError:  # junk hrefs like "https://[facebook]"
                continue
            if same_site:
                return url
    return None


def find_contact_emails(soup, page_url, respect_robots=True):
    """Every email the homepage publishes; plus the contact page's when the
    homepage has none usable (one extra request, only then). The final pick
    happens in main.build_lead, which knows the business name."""
    emails = _extract_emails(soup)
    if pick_business_email(emails, page_url):
        return emails
    contact_url = _find_contact_page(soup, page_url)
    if not contact_url or (respect_robots and not _allowed_by_robots(contact_url)):
        return emails
    resp, _ = _fetch(contact_url, REQUEST_TIMEOUT_SECONDS)
    if resp is None or resp.status_code >= 400 or "html" not in resp.headers.get("Content-Type", "html"):
        return emails
    for email in _extract_emails(BeautifulSoup(resp.text or "", "html.parser")):
        if email not in emails:
            emails.append(email)
    return emails


@dataclass
class AuditResult:
    reachable: bool = False
    fetch_error: str = None
    skipped_by_robots: bool = False

    is_https: bool = False
    ssl_valid: bool = True
    has_viewport_meta: bool = False
    load_time_seconds: float = None
    is_slow: bool = False
    has_builder_badge: bool = False
    builder_badge_matched: str = None
    has_cta: bool = False
    copyright_year: int = None
    is_outdated_copyright: bool = False
    is_site_down: bool = False
    likely_blocked: bool = False  # site responded but with a bot-protection
    # status code (403/429/503/...) — it's up, we just couldn't see the real
    # page, so none of the content-quality fields below are trustworthy.
    content_checked: bool = False  # True only once we've actually parsed a
    # real 2xx HTML response — every has_*/is_thin_content/etc. field is
    # meaningless (and must not be scored) unless this is True.
    has_structured_data: bool = False
    is_thin_content: bool = False
    word_count: int = 0
    final_url: str = None
    status_code: int = None
    pagespeed_score: int = None  # 0-100, only set when --pagespeed is used
    instagram_url: str = None  # found via a link on the business's own site
    emails: list = None  # published on the business's own site / contact page
    # The site belongs to a lead-referral network (passes calls to "independent
    # technicians") or a franchise system — not an owner you can sell to.
    referral_network: bool = False
    franchise: bool = False
    nonprofit: bool = False  # 501(c)(3) / free clinic / tax-deductible donations
    # Expired / wrong-name / self-signed certificate: browsers show visitors a
    # full-page "Your connection is not private" warning instead of the site.
    ssl_warning: bool = False
    # Already paying for marketing (homepage HTML or its Google Tag Manager
    # container): a Google Ads conversion/remarketing tag means they buy
    # leads today; a Meta Pixel means they may already run Meta ads.
    google_ads_tag: bool = False
    meta_pixel: bool = False
    # Site-quality signals.
    has_booking: bool = False        # online booking / scheduling
    has_contact_form: bool = False   # a real form (not just a search box)
    has_team_page: bool = False      # team / providers / meet-the-doctor page
    founded_year: int = None
    years_in_business: int = None
    owner_name: str = None           # owner / founder / lead doctor, from the site
    owner_candidates: dict = None    # {name: [votes, is_doctor]} — resolved with the business name
    site_text: str = None            # lowercased text of the pages read (services)


def score_checks(r):
    """{check: passed} for the scored checks that could run on this result,
    keyed like config.SCORE_WEIGHTS. Empty when the page itself was never
    read (robots.txt, bot protection, site down)."""
    if not r.content_checked:
        return {}
    checks = {
        "https": r.is_https,
        "certificate": r.is_https and r.ssl_valid and not r.ssl_warning,
        "mobile_viewport": r.has_viewport_meta,
        "call_to_action": r.has_cta,
        "contact_form": r.has_contact_form,
        "content": not r.is_thin_content,
        "structured_data": r.has_structured_data,
        "no_builder_badge": not r.has_builder_badge,
    }
    if r.pagespeed_score is not None or r.load_time_seconds is not None:
        checks["speed"] = not r.is_slow
    if r.copyright_year:
        checks["copyright_year"] = not r.is_outdated_copyright
    return checks


def site_score(r):
    """0-100: the weighted share of the ten checks in config.SCORE_WEIGHTS
    that this site passes. A check that couldn't run is left out and the
    rest are rescaled. 0 for a site that is down, parked or behind a
    certificate warning; None when the page couldn't be read at all."""
    if r.is_site_down or r.ssl_warning or (not r.reachable and r.fetch_error):
        return 0
    checks = score_checks(r)
    if not checks:
        return None
    possible = sum(SCORE_WEIGHTS[name] for name in checks)
    earned = sum(SCORE_WEIGHTS[name] for name, passed in checks.items() if passed)
    return round(100 * earned / possible)


# Status codes that overwhelmingly mean "a bot-protection layer (Cloudflare,
# Akamai, PerimeterX, ...) blocked our scraper," not "this site is down" —
# extremely common on perfectly healthy small-business sites. Score these as
# unknown, never as broken.
BOT_BLOCKED_STATUS_CODES = {401, 403, 405, 406, 429, 503}
# Status codes that genuinely indicate a broken/missing page.
BROKEN_STATUS_CODES = {404, 410, 500, 502, 504}

REQUEST_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


def _allowed_by_robots(url):
    # Fetch robots.txt ourselves with our real User-Agent instead of letting
    # RobotFileParser.read() do it: that method calls urlopen() with no
    # User-Agent header at all, and plenty of small-business sites sit
    # behind Cloudflare/WAF protection that 403s bare urllib requests —
    # which cpython's robotparser then (mis)interprets as "disallow
    # everything," even when the actual robots.txt would allow it.
    try:
        parsed = urlparse(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        resp = requests.get(
            robots_url, headers={"User-Agent": USER_AGENT}, timeout=REQUEST_TIMEOUT_SECONDS
        )
        if resp.status_code in (401, 403):
            return False
        if resp.status_code >= 400:
            return True  # no robots.txt (404 etc.) -> allowed by default
        rp = urllib.robotparser.RobotFileParser()
        rp.parse(resp.text.splitlines())
        return rp.can_fetch(USER_AGENT, url)
    except Exception:
        # If robots.txt can't be fetched/parsed, default to allowing the audit.
        return True


def _looks_parked(text_lower):
    return any(sig in text_lower for sig in PARKED_DOMAIN_SIGNATURES)


def _find_builder_badge(html_lower):
    for sig in BUILDER_BADGE_SIGNATURES:
        if sig in html_lower:
            return sig
    return None


def _extract_copyright_year(text):
    # Most recent year mentioned, so "© 2010-2026" counts as 2026, not 2010.
    years = [int(y) for match in COPYRIGHT_YEAR_RE.findall(text) for y in match if y]
    return max(years) if years else None


def _has_contact_cta(soup, text):
    if soup.find("a", href=lambda h: h and h.strip().lower().startswith("tel:")):
        return True
    if soup.find("form"):
        return True
    if PHONE_RE.search(text):
        return True
    return False


def _has_structured_data(soup):
    if soup.find("script", attrs={"type": "application/ld+json"}):
        return True
    if soup.find(attrs={"itemtype": re.compile("schema.org", re.IGNORECASE)}):
        return True
    return False


def _fetch(url, timeout, verify=True):
    """One GET attempt. Returns (response, None) on success or (None, exc)
    on any requests exception (including timeouts)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # InsecureRequestWarning when verify=False
            resp = requests.get(url, headers=REQUEST_HEADERS, timeout=timeout,
                                allow_redirects=True, verify=verify)
        return resp, None
    except requests.exceptions.RequestException as exc:
        return None, exc


# Certificate problems every browser shows visitors as a full-page warning.
VISITOR_FACING_SSL_ERRORS = ("certificate has expired", "hostname mismatch", "self-signed", "self signed")
# Connection errors that mean nothing is there: the domain doesn't resolve,
# or no server is listening. A reset/aborted connection is different — that's
# usually a firewall dropping automated requests from a site that's up.
DEAD_SITE_ERRORS = ("failed to resolve", "getaddrinfo failed", "name or service not known",
                    "nodename nor servname", "connection refused", "[errno 111]", "10061")


# Already paying for ads. Google Ads: a conversion/remarketing tag (an AW-
# account id, googleadservices.com, the doubleclick ads pixel). Meta: the
# Pixel loader (fbevents.js) or an fbq('init') call — the plain Facebook SDK
# (like buttons, chat) is not a pixel.
GOOGLE_ADS_TAG_RE = re.compile(r"googleadservices\.com|googleads\.g\.doubleclick\.net|['\"/=]aw-\d{6,}")
META_PIXEL_RE = re.compile(r"fbevents\.js|fbq\(\s*['\"]init")
# Most ad tags load through Google Tag Manager, invisible in the page itself
# (2026-10-08: a pool builder's Google Ads tag lived only in its container).
# The container is public.
GTM_ID_RE = re.compile(r"gtm-[a-z0-9]{4,9}")
GTM_GOOGLE_ADS_RE = re.compile(r"aw-\d{6,}")
GTM_META_PIXEL_RE = re.compile(r"fbevents\.js|connect\.facebook\.net")


def ad_tags_via_tag_manager(html_lower):
    """(google_ads_tag, meta_pixel) found in the site's GTM container(s)."""
    google = meta = False
    for gtm_id in list(dict.fromkeys(GTM_ID_RE.findall(html_lower)))[:2]:
        resp, _ = _fetch(f"https://www.googletagmanager.com/gtm.js?id={gtm_id.upper()}", REQUEST_TIMEOUT_SECONDS)
        if resp is not None and resp.status_code == 200:
            text = resp.text.lower()
            google = google or bool(GTM_GOOGLE_ADS_RE.search(text))
            meta = meta or bool(GTM_META_PIXEL_RE.search(text))
    return google, meta


# ---- Site-quality signals ----
# Scheduling widgets/portals linked or embedded on the site.
BOOKING_HOSTS = (
    "zocdoc.com", "nexhealth", "localmed", "lighthouse360", "solutionreach", "jane.app",
    "janeapp.com", "acuityscheduling", "calendly.com", "vagaro.com", "joinblvd.com",
    "boulevard.io", "mindbodyonline", "mindbody.io", "glossgenius", "squareup.com/appointments",
    "square.site", "setmore", "schedulicity", "fresha.com", "booksy.com", "patientpop",
    "modento", "flexbook", "yapiapp", "opencare", "zenoti", "aestheticspro", "pabau",
    "moxie.health", "getweave", "weave.com", "housecallpro", "clienthub.getjobber",
    "servicetitan", "dentrix", "practicefront", "phreesia", "intakeq", "simplepractice",
    "nextech", "patientnow", "symplast", "modmed", "doctible", "birdeye.com/booking",
)
BOOKING_TEXT_RE = re.compile(
    r"\b(book (now|online|today|an? (appointment|consultation|consult|visit|treatment))"
    r"|schedule (now|online|today|an? (appointment|consultation|consult|visit))"
    r"|request (an )?(appointment|consultation)|make an appointment|book your)\b")
FORM_PROVIDER_HINTS = ("jotform", "typeform", "hsforms", "hubspot", "gform", "wpforms",
                       "elementor-form", "wpcf7", "formstack", "123formbuilder", "cognitoforms")
TEAM_LINK_RE = re.compile(
    r"\b(our[- ]team|the[- ]team|meet[- ]the|meet[- ]dr|meet[- ]our|our[- ]doctors?|doctors|"
    r"providers|our[- ]staff|staff|attorneys|our[- ]attorneys|lawyers|our[- ]surgeons?|surgeons?|"
    r"about[- ]dr|leadership|our[- ]crew|meet[- ]us|team)\b")
ABOUT_LINK_RE = re.compile(r"\b(about|our[- ]story|who[- ]we[- ]are|our[- ]practice|history)\b")
YEAR_FOUNDED_RES = [
    re.compile(r"\b(?:since|established|est\.?|founded|serving [a-z ,&]{2,40} since|opened (?:our doors )?in)\s*(?:in\s*)?(19[5-9]\d|20[0-2]\d)\b"),
]
# A year about someone else doesn't count: "the American Academy of Implant
# Dentistry (AAID) founded in 1951" (a doctor bio), "ADA member since 1985",
# "Dr. Smith has practiced in Miami since 1973", "a career spanning since
# 1974". Checked on the text between the last sentence break and the match.
OTHER_FOUNDING_RE = re.compile(r"\b(?:academy|association|society|college|federation|council|journal|university|"
                               r"career|practic(?:ed|ing)|lived|living|graduated)\b")
# ... or named right after the year: "Since 1980, QUAD A, a global,
# physician-led nonprofit" (the surgery center's accreditor).
OTHER_FOUNDING_AFTER_RE = re.compile(r"\b(?:accredit\w*|academy|association|society|college|federation|council|"
                                     r"organization|nonprofit)\b")
PERSON_SINCE_RE = re.compile(r"\b(?:member|certified|licensed)\s*$")
# Years the BUSINESS has run ("30 years in business", "serving Miami for 20
# years") — not "75 years of combined experience", which is its doctors'.
YEARS_COUNT_RE = re.compile(r"\b(?:over |more than )?(\d{1,2})\+?\s+years (?:in business|of (?:service|serving)|serving)")
COPYRIGHT_RANGE_RE = re.compile(r"(?:©|\(c\)|copyright)\s*(19[5-9]\d|20[0-2]\d)\s*[-–]\s*20\d\d")


def _site_signals(soup, html_lower, text_lower):
    """booking, contact form, team-page link, founded year, years count."""
    hrefs = [a.get("href", "").strip().lower() for a in soup.find_all("a", href=True)]
    srcs = [t.get("src", "").lower() for t in soup.find_all(["iframe", "script"], src=True)]
    anchor_texts = [a.get_text(" ", strip=True).lower() for a in soup.find_all(["a", "button"])]
    booking = (any(h in u for u in hrefs + srcs for h in BOOKING_HOSTS)
               or any(BOOKING_TEXT_RE.search(t) for t in anchor_texts if len(t) < 60))
    contact_form = False
    for form in soup.find_all("form"):
        if form.get("role") == "search" or "search" in (form.get("class") or []) or "search" in (form.get("id") or ""):
            continue
        fields = form.find_all(["input", "textarea", "select"])
        names = " ".join((f.get("type") or "") + " " + (f.get("name") or "") for f in fields).lower()
        if form.find("textarea") or "email" in names or "phone" in names or "tel" in names:
            contact_form = True
            break
    if not contact_form:
        contact_form = any(h in html_lower for h in FORM_PROVIDER_HINTS)
    team = any(TEAM_LINK_RE.search(h) for h in hrefs) or any(
        TEAM_LINK_RE.search(t) for t in anchor_texts if len(t) < 40)
    years = []
    for rx in YEAR_FOUNDED_RES:
        for m in rx.finditer(text_lower):
            before = re.split(r"[.!?|•]", text_lower[max(0, m.start() - 80):m.start()])[-1]
            after = re.split(r"[.!?|•]", text_lower[m.end():m.end() + 60])[0]
            if not (OTHER_FOUNDING_RE.search(before) or PERSON_SINCE_RE.search(before)
                    or OTHER_FOUNDING_AFTER_RE.search(after)):
                years.append(int(m.group(1)))
    years += [int(y) for y in COPYRIGHT_RANGE_RE.findall(text_lower)]
    founded = min(years) if years else None
    counts = [int(n) for n in YEARS_COUNT_RE.findall(text_lower) if 1 <= int(n) <= 80]
    return booking, contact_form, team, founded, (max(counts) if counts else None)


def _extra_page_url(soup, base_url):
    """Same-site link to the team/meet-the-doctor page, else the about page."""
    base_host = urlparse(base_url).hostname
    team, about = None, None
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith(("mailto:", "tel:", "#", "javascript:")):
            continue
        try:
            url = urljoin(base_url, href)
            parsed = urlparse(url)
        except ValueError:  # junk hrefs like "https://[facebook]"
            continue
        if parsed.hostname != base_host or url.rstrip("/") == base_url.rstrip("/"):
            continue
        hay = (parsed.path + " " + a.get_text(" ", strip=True)).lower()
        if not team and TEAM_LINK_RE.search(hay):
            team = url
        elif not about and ABOUT_LINK_RE.search(hay):
            about = url
    return team or about


# ---- Owner / doctor name ----
_NAME_TOKEN = r"(?:Mc|Mac|O')?[A-Z][a-z]+(?:[-'][A-Z][a-z]+)?"  # McCawley, O'Neil, Garcia-Lopez
_NAME = _NAME_TOKEN + r"(?:\s+[A-Z]\.)?(?:\s+(?:de|del|la|van|von|da|di|le|De|Del|La|Van|Von))?\s+" + _NAME_TOKEN
DR_NAME_RE = re.compile(r"\bDr\.?\s+(" + _NAME + r")")
CREDENTIAL_NAME_RE = re.compile(
    r"\b(" + _NAME + r"),?\s+(D\.?D\.?S|D\.?M\.?D|M\.?D|D\.?O|Esq|J\.?D|FACS|PA-C|APRN|ARNP|NP)\b\.?")
ROLE_BEFORE_RE = re.compile(
    # Owner titles only: a medical director or lead injector is usually staff
    # (KC Medical Aesthetics' medical director outvoted its owner, 2026-10-26).
    r"\b(?:[Oo]wner|[Ff]ounder|[Ff]ounded by|[Oo]wned by|CEO|[Pp]resident|[Mm]anaging [Pp]artner|"
    r"[Pp]rincipal)\s*[:,\-–]?\s+(?:is\s+|and\s+)?(?:Dr\.?\s+)?(" + _NAME + r")")
ROLE_AFTER_RE = re.compile(
    r"\b(" + _NAME + r"),?\s+(?:is\s+)?(?:the\s+|our\s+)?(?:[Oo]wner|[Ff]ounder|[Cc]o-[Ff]ounder|CEO|[Pp]resident|"
    r"[Mm]anaging [Pp]artner)\b")
NOT_NAME_WORDS = set("""
Our The Meet Dental Dentistry Smile Smiles Spa Med Medical Aesthetic Aesthetics Law Group Florida Miami
Beach Center Team Office Book Schedule Contact About Home Free Call Read More Learn Request Board Certified
Plastic Surgery Surgical Cosmetic General Family Pool Pools Roofing Roof Kitchen Bath Design Services Service
Patient Patients New Best South North West East Coral Gables Fort Lauderdale Boca Raton Doral Kendall Hialeah
Hollywood Weston Aventura Brickell Google Facebook Instagram Privacy Policy Terms Laser Hair Skin Botox
Invisalign Implant Implants Orthodontics Orthodontist Dermatology Clinic Institute Associates Partners Firm
Attorney Attorneys Injury Accident Weight Loss Windows Doors Impact Pavers Construction Remodeling Inc Llc
Wellness Health Care Beauty Studio Body Face Facial Lift Tummy Breast Mommy Makeover Get Started Click Here
View Profile Welcome Dear Happy Monday Tuesday Wednesday Thursday Friday Saturday Sunday January February
March April May June July August September October November December Hours Open Closed Location Locations
Gallery Reviews Testimonials Blog Shop Pay Online Insurance Financing Specials Offers Before After Results
Doctor Doctors Surgeon Surgeons Lawyer Lawyers Practice Clinical Director Owner Founder President Chief Lead
Nurse Injector Manager Coordinator Hygienist Assistant Esthetician Estheticians Technician Specialist
Dade Broward County Palm Coconut Grove Lakes Isles Sunny Pembroke Pines Miramar Davie Springs Homestead
Pinecrest Wynwood Edgewater Midtown Downtown Key Biscayne Island United States America Latin Hispanic
Dr Mr Mrs Ms Treatment Treatments Membership Memberships Former Hydrafacial Package Packages Special Consultation
Consult Virtual Procedure Procedures Program Programs Sculpt Coolsculpting Emsculpt Morpheus Juvederm Dysport
Xeomin Kybella Sculptra Restylane Liposuction Lipo Rhinoplasty Facelift Brazilian Butt Contouring Tightening
Microneedling Peel Peels Filler Fillers Injection Injections Hormone Therapy Semaglutide Tirzepatide Vitamin
Package Gift Card Cards Shop Store Buy Now Today Online Virtual Video Photo Photos Images Menu Pricing Price
Service Services Award Awards Winning Top Rated Voted Patients Choice Real Smile Gallery Case Studies
""".split())


def _clean_person(name):
    tokens = name.split()
    words = [t for t in tokens if not re.fullmatch(r"[A-Z]\.", t) and t.lower() not in
             ("de", "del", "la", "van", "von", "da", "di", "le")]
    if not 2 <= len(words) <= 3 or any(w in NOT_NAME_WORDS for w in words):
        return None
    return " ".join(tokens)


def _jsonld_people(soup):
    """Names from schema.org: founder, and Person entries with an owner/
    doctor/attorney job title."""
    out = []

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
            return
        if not isinstance(node, dict):
            return
        founder = node.get("founder")
        for f in (founder if isinstance(founder, list) else [founder]):
            if isinstance(f, dict) and f.get("name"):
                out.append(str(f["name"]))
            elif isinstance(f, str):
                out.append(f)
        types = node.get("@type")
        types = types if isinstance(types, list) else [types]
        if "Person" in types and node.get("name"):
            title = str(node.get("jobTitle") or "").lower()
            if re.search(r"owner|founder|ceo|president|dds|dmd|md|doctor|surgeon|dentist|orthodontist|"
                         r"dermatologist|attorney|partner|director|physician", title):
                out.append(str(node["name"]))
        for v in node.values():
            if isinstance(v, (dict, list)):
                walk(v)

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            walk(json.loads(script.string or ""))
        except (ValueError, TypeError):
            continue
    return out


def owner_candidates(soups):
    """People the site's pages name, as {name: [votes, is_doctor]}: schema.org
    founder / owner-titled Person (5), "Owner Jane Smith" / "Jane Smith,
    founder" (4), "Jane Smith, DDS" (3), each "Dr. Jane Smith" mention (1)."""
    found = {}

    def vote(raw, weight, is_doctor=False):
        name = _clean_person(re.sub(r"^Dr\.?\s+", "", raw.strip()))
        if not name:
            return
        entry = found.setdefault(name, [0, False])
        entry[0] += weight
        entry[1] = entry[1] or is_doctor

    for soup in soups:
        for raw in _jsonld_people(soup):
            vote(raw, 5)
        text = soup.get_text(" ", strip=True)
        for m in ROLE_BEFORE_RE.finditer(text):
            vote(m.group(1), 4, "Dr" in text[max(0, m.start(1) - 4):m.start(1)])
        for m in ROLE_AFTER_RE.finditer(text):
            vote(m.group(1), 4)
        for m in CREDENTIAL_NAME_RE.finditer(text):
            cred = m.group(2).replace(".", "").upper()
            vote(m.group(1), 3, cred in ("DDS", "DMD", "MD", "DO"))
        for m in DR_NAME_RE.finditer(text):
            vote(m.group(1), 1, True)
    return found


_NAME_PARTICLES = ("de", "del", "la", "van", "von", "da", "di", "le")


def find_owner_name(soups=(), business_name="", candidates=None):
    """The owner's / founder's / lead doctor's name, or None when nothing is
    clear enough. Votes come from the site (owner_candidates) and the listing
    name ("Dr. Jane Smith DDS"); a person the business is named after —
    "Rivera Dental" -> Dr. Rivera, "AB Medical Aesthetics" -> Ana Bell —
    gets a strong boost (a practice's medical director can be
    mentioned more often than its owner)."""
    votes = {n: list(v) for n, v in (candidates if candidates is not None else owner_candidates(soups)).items()}

    def vote(raw, weight, is_doctor=False):
        name = _clean_person(re.sub(r"^Dr\.?\s+", "", raw.strip()))
        if name:
            entry = votes.setdefault(name, [0, False])
            entry[0] += weight
            entry[1] = entry[1] or is_doctor

    m = DR_NAME_RE.search(business_name or "")
    if m:
        vote(m.group(1), 6, True)
    elif is_person_name(business_name or ""):
        bare = re.sub(r",?\s+(DDS|DMD|MD|M\.D\.|DO|PA|P\.A\.|PLLC|LLC|Esq\.?)\b.*$", "", business_name.strip())
        vote(bare, 5)

    biz_words = set(re.findall(r"[a-z]+", (business_name or "").lower()))
    for name, entry in votes.items():
        words = [w.lower().strip(".") for w in name.split()
                 if w.lower() not in _NAME_PARTICLES and not re.fullmatch(r"[A-Z]\.", w)]
        if not words:
            continue
        initials = "".join(w[0] for w in words)
        if words[-1] in biz_words or (len(initials) >= 2 and initials in biz_words):
            entry[0] += 10
    if not votes:
        return None
    best = max(votes, key=lambda n: votes[n][0])
    if votes[best][0] < 2:
        return None  # one passing "Dr. X" mention isn't enough
    return ("Dr. " + best) if votes[best][1] else best


def _is_dead_site_error(exc):
    return any(s in str(exc).lower() for s in DEAD_SITE_ERRORS)


def audit_website(url, respect_robots=True):
    result = AuditResult()

    if not url:
        result.fetch_error = "no_url"
        return result

    parsed = urlparse(url)
    if not parsed.scheme:
        url = "https://" + url
        parsed = urlparse(url)

    result.is_https = parsed.scheme == "https"

    if respect_robots:
        allowed = _allowed_by_robots(url)
        if not allowed:
            result.skipped_by_robots = True
            return result

    start = time.monotonic()
    resp, exc = _fetch(url, REQUEST_TIMEOUT_SECONDS)

    if resp is None and isinstance(exc, requests.exceptions.SSLError):
        result.ssl_valid = False
        if any(s in str(exc).lower() for s in VISITOR_FACING_SSL_ERRORS):
            result.reachable = False
            result.ssl_warning = True
            result.fetch_error = "ssl_warning"
            return result
        # Anything else is usually an incomplete certificate chain: browsers
        # fetch the missing piece and load the site fine, Python doesn't.
        # Audit the real page without checking the certificate.
        start = time.monotonic()
        resp, exc = _fetch(url, REQUEST_TIMEOUT_SECONDS, verify=False)
        if resp is not None:
            result.ssl_valid = True

    if resp is None:
        # One retry with a longer timeout — plenty of legitimate small-
        # business sites are just slow, and a single timeout shouldn't be
        # enough to brand a lead's whole website as broken.
        start = time.monotonic()
        resp, exc = _fetch(url, REQUEST_TIMEOUT_SECONDS * 2)

    elapsed = time.monotonic() - start

    if resp is None:
        result.reachable = False
        result.fetch_error = str(exc)
        # A real connection failure (DNS didn't resolve, connection
        # refused/reset) means the site genuinely isn't there. A timeout
        # only means we couldn't confirm either way — don't brand it SITE
        # DOWN on that alone; scorer.py treats this as COULD_NOT_FETCH
        # (a much lighter penalty) instead.
        if isinstance(exc, requests.exceptions.ConnectionError) and _is_dead_site_error(exc):
            result.is_site_down = True
        return result

    result.reachable = True
    result.load_time_seconds = round(elapsed, 2)
    result.is_slow = elapsed > SLOW_LOAD_THRESHOLD_SECONDS
    result.final_url = resp.url
    result.status_code = resp.status_code
    result.is_https = urlparse(resp.url).scheme == "https"

    if resp.status_code in BOT_BLOCKED_STATUS_CODES:
        # The server answered — the site is up — it just won't show an
        # automated client the real page. Never fabricate content-quality
        # flags for a page we never actually saw.
        result.likely_blocked = True
        return result

    if resp.status_code in BROKEN_STATUS_CODES or resp.status_code >= 400:
        result.is_site_down = True
        return result

    html = resp.text or ""
    html_lower = html.lower()
    soup = BeautifulSoup(html, "html.parser")
    visible_text = soup.get_text(separator=" ", strip=True)

    # Checked before the parked-page early return: lead-referral template
    # sites have been found wearing a registrar "Parked domain" banner, and
    # would otherwise be scored SITE_DOWN — i.e. as a top lead.
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    page_text = (title + " " + visible_text).lower()
    result.referral_network = bool(REFERRAL_NETWORK_RE.search(page_text))
    result.franchise = bool(FRANCHISE_SITE_RE.search(page_text))
    result.nonprofit = looks_nonprofit(page_text)

    if _looks_parked(html_lower):
        # A parked/for-sale/suspended page has no real content worth
        # scoring — stop here instead of evaluating registrar filler text.
        result.is_site_down = True
        return result

    result.content_checked = True

    result.has_viewport_meta = soup.find("meta", attrs={"name": "viewport"}) is not None
    result.instagram_url = _find_instagram_link(soup)
    result.google_ads_tag = bool(GOOGLE_ADS_TAG_RE.search(html_lower))
    result.meta_pixel = bool(META_PIXEL_RE.search(html_lower))
    if not (result.google_ads_tag and result.meta_pixel):
        gtm_google, gtm_meta = ad_tags_via_tag_manager(html_lower)
        result.google_ads_tag = result.google_ads_tag or gtm_google
        result.meta_pixel = result.meta_pixel or gtm_meta
    result.emails = find_contact_emails(soup, resp.url, respect_robots)

    # One more page: the team / meet-the-doctor page (else "about") — where
    # owner names, years in business and named emails usually live.
    soups = [soup]
    texts = [page_text]
    extra_url = _extra_page_url(soup, resp.url)
    if extra_url and (not respect_robots or _allowed_by_robots(extra_url)):
        extra, _ = _fetch(extra_url, REQUEST_TIMEOUT_SECONDS)
        if extra is not None and extra.status_code < 400 and "html" in extra.headers.get("Content-Type", "html"):
            extra_soup = BeautifulSoup(extra.text or "", "html.parser")
            soups.append(extra_soup)
            texts.append(extra_soup.get_text(" ", strip=True).lower())
            for email in _extract_emails(extra_soup):
                if email not in result.emails:
                    result.emails.append(email)
            result.has_team_page = bool(TEAM_LINK_RE.search(urlparse(extra_url).path.lower()))
    all_text = " ".join(texts)
    booking, contact_form, team, founded, years_count = _site_signals(soup, html_lower, all_text)
    result.has_booking = booking
    result.has_contact_form = contact_form
    result.has_team_page = result.has_team_page or team
    result.founded_year = founded
    this_year = time.localtime().tm_year
    years = [this_year - founded] if founded else []
    if years_count:
        years.append(years_count)
    result.years_in_business = max(years) if years else None
    result.owner_candidates = owner_candidates(soups)
    result.owner_name = find_owner_name(candidates=result.owner_candidates)
    result.site_text = all_text[:60000]

    badge = _find_builder_badge(html_lower)
    # Squarespace alone isn't a red flag (it's a paid, modern platform) —
    # only flag it if paired with an explicit free-tier/badge signal.
    if badge == "squarespace":
        badge = None
    result.has_builder_badge = badge is not None
    result.builder_badge_matched = badge

    result.word_count = len(visible_text.split())
    result.is_thin_content = result.word_count < THIN_CONTENT_WORD_THRESHOLD

    result.has_cta = _has_contact_cta(soup, visible_text)

    year = _extract_copyright_year(visible_text)
    result.copyright_year = year
    if year is not None:
        result.is_outdated_copyright = year <= OUTDATED_YEAR_THRESHOLD

    result.has_structured_data = _has_structured_data(soup)

    return result



def audit_websites_concurrently(urls, respect_robots=True, max_workers=None, on_progress=None):
    """
    Audits many websites in parallel instead of one at a time — each audit
    is dominated by network wait (HTTP round trips, occasionally a retry at
    2x timeout), not CPU, so a thread pool cuts total wall-clock time
    roughly max_workers-fold on a run with many sites to check.

    Dedupes by URL first (two businesses can share a URL — e.g. a shared
    franchise-owner page, or the same lead found under two categories in one
    run — and auditing it twice would be wasted network time for zero new
    information). Returns {url: AuditResult} covering every unique, truthy
    URL in `urls`. `on_progress(done, total)` is called after each audit
    completes, if given.
    """
    unique_urls = list(dict.fromkeys(u for u in urls if u))
    results = {}
    if not unique_urls:
        return results

    workers = max_workers or AUDIT_MAX_WORKERS
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_to_url = {
            pool.submit(audit_website, url, respect_robots): url for url in unique_urls
        }
        for future in as_completed(future_to_url):
            url = future_to_url[future]
            try:
                results[url] = future.result()
            except Exception as exc:  # one odd page must never stop a whole run
                results[url] = AuditResult(fetch_error=f"audit failed: {exc.__class__.__name__}: {exc}"[:200])
            done += 1
            if on_progress:
                on_progress(done, len(unique_urls))

    return results


def apply_pagespeed_score(result, url, api_key):
    """
    Optional real performance score from PageSpeed Insights, used in place
    of the response-time heuristic when a key is supplied. Never called
    unless the caller opted in via --pagespeed, so a missing/invalid key
    just leaves the heuristic load-time check in place.
    """
    from config import PAGESPEED_API_URL, PAGESPEED_SLOW_THRESHOLD

    try:
        resp = requests.get(
            PAGESPEED_API_URL,
            params={"url": url, "key": api_key, "strategy": "mobile"},
            timeout=REQUEST_TIMEOUT_SECONDS * 2,
        )
        resp.raise_for_status()
        data = resp.json()
        score = data["lighthouseResult"]["categories"]["performance"]["score"]
        result.pagespeed_score = round(score * 100)
        result.is_slow = result.pagespeed_score < PAGESPEED_SLOW_THRESHOLD
    except Exception:
        # PageSpeed is a toggle, not a dependency — silently fall back to
        # whatever the response-time heuristic already determined.
        pass
    return result
