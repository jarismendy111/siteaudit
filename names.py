"""
Tells a provider's own name ("Jane Doe MD", "Dr. A B. Smith") apart
from a business name. site_auditor.py uses it when picking the owner's or
doctor's name off a site.
"""
import re

from config import (
    CITY_NAMES,
    GENERIC_NAME_PLACE_WORDS,
    GENERIC_NAME_SERVICE_WORDS,
    PRACTICE_NAME_WORDS,
    PRACTITIONER_CREDENTIAL_RE,
)

_GENERIC_WORDS = (
    GENERIC_NAME_SERVICE_WORDS
    | GENERIC_NAME_PLACE_WORDS
    | {w for city in CITY_NAMES for w in re.findall(r"[a-z]+", city.lower())}
)
_CREDENTIAL_RE = re.compile(PRACTITIONER_CREDENTIAL_RE)
_ENTITY_SUFFIXES = {"inc", "llc", "pa", "pllc", "corp", "pc", "md", "do"}


def is_person_name(name):
    """True for a listing named after one provider: credentials ("Jane
    Doe MD", "Maria Lopez, ARNP", "Dr. A B. Smith") or a bare 2-4 word
    name with no practice words ("Ana Rivera", "John Q Smith Inc")."""
    lowered = (name or "").lower().strip()
    if _CREDENTIAL_RE.search(lowered):
        return True
    words = [w for w in re.findall(r"[a-z]+", lowered) if w not in _ENTITY_SUFFIXES]
    return 2 <= len(words) <= 4 and not any(w in PRACTICE_NAME_WORDS or w in _GENERIC_WORDS for w in words)
