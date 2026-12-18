"""
SiteAudit settings: request limits, slow/thin/outdated thresholds, and
the text patterns used to recognise parked domains, free-builder badges,
franchises, lead-referral networks and nonprofits.
"""


GENERIC_NAME_SERVICE_WORDS = set("""
electric electrical electrician electricians electricity contractor contractors contracting wiring
lighting generator generators plumbing plumber plumbers drain drains rooter sewer leak handyman
handymen home homes house repair repairs services service maintenance improvement improvements
renovation renovations remodeling hvac air conditioning ac heating cooling locksmith locksmiths lock
locks lockout key keys roofing roofer roofers roof painting painters painter cleaning cleaners maid
maids junk removal hauling haulers moving movers pool pools landscaping lawn garage door doors
appliance appliances emergency 24 7 24/7 hour hours local best top pro pros professional
professionals expert experts specialist specialists solutions company co inc llc corp corporation
group team of in the and near me my your residential commercial licensed insured affordable cheap
fast quick same day master full all area city metro greater certified reliable trusted
dermatology dermatologist dermatologists skin clinic associates center medical
modern kitchen kitchens bath baths bathroom bathrooms remodel remodels remodelers remodeling cabinets
cabinetry countertops design build builders building construction renovate
pest exterminator exterminators exterminating termite termites bug bugs mosquito control custom
law lawyer lawyers attorney attorneys injury legal firm
""".split())

GENERIC_NAME_PLACE_WORDS = set("""
bay west east north south central county fort ft beach beaches palm jax st petersburg clearwater
brandon wellington boca raton florida fl california ca texas tx georgia ga carolina nc tennessee
tn arizona az colorado nevada nv idaho id usa
""".split())

PRACTITIONER_CREDENTIAL_RE = (
    r"\b(m\.?\s?d|d\.?\s?o|arnp|aprn|np|pa-?c|dnp|ph\.?\s?d|faad|dvm|d\.c|dds|dmd|fnp|fnp-c)\b|^dr\.?\s"
)

# Words that mark a name as a business rather than a person (a name with
# none of these and 2-4 words, like "Ana Rivera", reads as a person).
PRACTICE_NAME_WORDS = set("""
dermatology dermatologic dermatologist derm skin clinic clinics center centre institute care health
medical medicine associates group surgery surgical aesthetics aesthetic spa wellness practice
specialists mohs cosmetic laser beauty facial fitness med studio family urgent primary
chiropractic chiropractor spine physical therapy rehab animal pet vet veterinary hospital
dental dentistry dentist dentists orthodontics orthodontic smile smiles implant implants teeth
tooth oral endodontics periodontics prosthodontics medspa botox plastic surgeon surgeons
law legal attorney attorneys lawyer lawyers firm offices
""".split())

SLOW_LOAD_THRESHOLD_SECONDS = 3.0

OUTDATED_YEAR_THRESHOLD = 2019

THIN_CONTENT_WORD_THRESHOLD = 150

# The 0-100 site score: ten checks, weighted by what a failure costs a small
# business. A phone visitor who can't read the page or find a way to call is
# a lost customer; a stale copyright line is cosmetic. The weights add up to
# 100. A check that couldn't run (no copyright line on the page) is left out
# and the others are rescaled.
SCORE_WEIGHTS = {
    "https": 15,
    "certificate": 10,
    "mobile_viewport": 15,
    "call_to_action": 15,
    "speed": 10,
    "contact_form": 10,
    "content": 10,
    "structured_data": 5,
    "copyright_year": 5,
    "no_builder_badge": 5,
}

# Free-tier site builder signatures to look for in page HTML/text.
BUILDER_BADGE_SIGNATURES = [
    "wix.com",
    "wixsite.com",
    "editorx.com",
    "weebly.com",
    "godaddysites.com",
    "godaddy website builder",
    "sites.google.com",
    "square online",
    "squarespace" ,  # not penalized alone unless paired with other free-tier signals; see site_auditor
    "linktr.ee",
    "linktree",
    "carrd.co",
    "facebook.com/pages",
    "business.site",  # Google Sites "business.site" free pages
]

# Wording (regex, matched on lowercased page title + text) that marks a
# lead-referral network rather than a contractor: they take the call and pass
# it to "independent technicians", so there's no owner to sell a site to.
# Found on the board 2026-10-02: two "different" electricians (Tampa, Fresno)
# with the same template site — "we work with a network of independent
# technicians" — and a placeholder "(888) 123-4567" in the page title.
REFERRAL_NETWORK_PATTERNS = [
    r"network of (local |licensed |independent |trusted |qualified |vetted |pre-screened )*"
    r"(contractors|pros|professionals|electricians|plumbers|handym[ae]n|technicians|service providers)",
    r"free service (to|that) (assist|help)s? (homeowners|consumers)",
    r"connect(s|ing)? (you |homeowners |customers )?(with|to) (local|qualified|licensed|top|trusted|independent|pre-screened|vetted) "
    r"(contractors|pros|professionals|electricians|plumbers|handym[ae]n|technicians|service providers|companies)",
    r"not a licensed contractor",
    r"does not (warrant|guarantee) (any|the) work",
    r"all (contractors|providers|service providers)( and providers)? are independent",
    r"\(\d{3}\) 123-4567",  # template site never filled in
]

NONPROFIT_STRONG_PATTERNS = [
    r"\bfree clinic\b",
    r"federally qualified health center",
    r"\bfqhc\b",
]

NONPROFIT_SITE_PATTERNS = [
    r"501\s*[.(]?\s*c\s*\)?\s*\(?\s*3\s*\)?",
    r"\bnon-?\s?profit\b",
    r"tax[- ]deductible",
    r"\buninsured\b",
    r"\bdonat(e|es|ed|ion|ions)\b",
    r"\bcharit(y|able)\b",
]

FRANCHISE_SITE_PATTERNS = [
    r"each (franchise|location|office|business) is (independently|locally) owned",
    r"franchise opportunit",
    r"own a franchise",
    r"become a franchisee",
    r"a neighborly company",
]

# Phrases that indicate a parked/expired/for-sale domain page.
PARKED_DOMAIN_SIGNATURES = [
    "domain is for sale",
    "this domain may be for sale",
    "buy this domain",
    "future home of something quite cool",
    "this account has been suspended",
    "website coming soon",
    "default web page",
    "parked domain",
    "godaddy.com/domains",
]

# ---------------------------------------------------------------------------
# HTTP behavior
# ---------------------------------------------------------------------------
REQUEST_TIMEOUT_SECONDS = 8

USER_AGENT = "Mozilla/5.0 (compatible; SiteAuditBot/1.0)"

# Website audits are dominated by network wait, not CPU, so running several
# in parallel (site_auditor.audit_websites_concurrently) meaningfully speeds
# up a run without touching Places API cost — audits are direct HTTP fetches
# to each business's own site, not billed Google API calls. Keep this modest
# so we're not hammering many small-business sites (behind shared hosting,
# often rate-limited) with a burst of concurrent requests.
AUDIT_MAX_WORKERS = 10

# ---------------------------------------------------------------------------
# Optional PageSpeed Insights integration (toggle via --pagespeed, needs
# PAGESPEED_API_KEY in .env). Never required to run the tool.
# ---------------------------------------------------------------------------
PAGESPEED_API_URL = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"

PAGESPEED_SLOW_THRESHOLD = 50

# City names: their words count as place words, not people's names
# ("Miami Dental" is a business, not a person).
CITY_NAMES = (
    'Miami, FL',
    'Tampa, FL',
    'Fort Lauderdale, FL',
    'New York, NY',
    'Jersey City, NJ',
    'Chicago, IL',
    'Atlanta, GA',
    'Charlotte, NC',
    'Dallas, TX',
    'Austin, TX',
    'San Francisco, CA',
    'Fresno, CA',
    'Orlando, FL',
    'Jacksonville, FL',
    'Sarasota, FL',
    'West Palm Beach, FL',
    'Nashville, TN',
    'Raleigh, NC',
    'Phoenix, AZ',
    'San Antonio, TX',
    'Denver, CO',
    'Las Vegas, NV',
    'Boise, ID',
)
