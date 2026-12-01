"""
email_validator.py
===================
Syntax validation, normalization, and de-duplication of extracted emails.
Filters out obviously fake / placeholder addresses (e.g. example.com,
sentry.io tracking pixels, image filenames misparsed as emails, etc).
"""

from __future__ import annotations

import re
from typing import Iterable, Set

EMAIL_REGEX = re.compile(
    r"[a-zA-Z0-9][a-zA-Z0-9._%+\-]{0,63}@[a-zA-Z0-9][a-zA-Z0-9.\-]{1,253}\.[a-zA-Z]{2,24}"
)

FAKE_DOMAINS = {
    "example.com", "example.org", "test.com", "domain.com", "yourdomain.com",
    "sentry.io", "wixpress.com", "godaddy.com", "schema.org", "w3.org",
    "email.com", "yourcompany.com", "company.com", "acme.com",
    "wordpress.org", "gravatar.com", "cloudflare.com", "googleapis.com",
    # French/generic template placeholder domains commonly left in contact
    # form HTML (e.g. a form field's placeholder="you@entreprise.ma" that
    # gets swept up by a plain-text/regex email scan).
    "entreprise.ma", "entreprise.com", "societe.ma", "societe.com",
    "company.ma", "yourwebsite.com", "votresite.com", "monsite.com",
    "domaine.ma", "site.ma",
}

FAKE_DOMAIN_SUFFIXES = (
    ".sentry.io", ".wixpress.com", ".wordpress.org", ".cloudflare.com",
)

# Generic single-word "placeholder domain" patterns: a domain whose only
# label (before the TLD) is a bare generic noun like "company"/"entreprise"
# is essentially always template/placeholder text, never a real business,
# regardless of which TLD it's paired with. This catches variants not
# worth enumerating individually above (company.fr, entreprise.org, etc.).
_PLACEHOLDER_DOMAIN_LABELS = {
    "entreprise", "societe", "company", "yourcompany", "votreentreprise",
    "domaine", "domain", "site", "website", "votresite", "monsite",
}

FAKE_LOCAL_PARTS = {
    "no-reply", "noreply", "donotreply", "postmaster", "abuse", "webmaster",
    "john", "jane", "johndoe", "janedoe", "yourname", "firstname", "lastname",
    "example", "sample", "test", "testuser", "placeholder", "vous", "votre.nom",
}

ASSET_EXTENSIONS = (
    ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
    ".js", ".mjs", ".css", ".map", ".woff", ".woff2", ".ttf", ".eot",
)

BUSINESS_PREFIXES = (
    "contact", "info", "hr", "jobs", "careers", "internship", "recrutement",
    "recruitment", "support", "admin", "rh", "stage", "stages", "emploi",
)

# Leftover JS/JSON unicode-escape sequences (e.g. "\u003e" for '>') that
# survive as literal "u003e" text when embedded inline script/JSON gets
# swept up by a plain-text regex scan instead of being executed/decoded.
# These commonly prefix an otherwise-real email inside such blobs -
# e.g. raw text "...\u003einfo@company.com..." becomes "u003einfo@company.com"
# once the backslash is lost. Strip the artifact rather than discarding
# the whole email, since the address itself is usually legitimate.
_JS_UNICODE_ESCAPE_ARTIFACT = re.compile(r"^(?:u[0-9a-fA-F]{4})+")


def extract_emails(text: str) -> Set[str]:
    """Find all email-looking substrings within a block of text."""
    return {m.group(0) for m in EMAIL_REGEX.finditer(text)}


def normalize_email(email: str) -> str:
    return email.strip().lower()


def is_valid_business_email(email: str) -> bool:
    """Return True if the email passes syntax + heuristic sanity checks."""
    email = normalize_email(email)

    if email.endswith(ASSET_EXTENSIONS):
        return False
    if not EMAIL_REGEX.fullmatch(email):
        return False

    local, _, domain = email.partition("@")
    if domain in FAKE_DOMAINS or domain.endswith(FAKE_DOMAIN_SUFFIXES):
        return False
    # Reject npm/CDN package specifier strings like "pkg@1.2.3" misparsed as emails
    if re.fullmatch(r"\d+(?:\.\d+)+", domain):
        return False
    # Domain's first label is a bare generic noun like "entreprise" or
    # "company" - a placeholder regardless of which TLD it's paired with.
    domain_first_label = domain.split(".")[0]
    if domain_first_label in _PLACEHOLDER_DOMAIN_LABELS:
        return False
    if local in FAKE_LOCAL_PARTS:
        return False
    if len(local) < 2 or len(domain) < 4:
        return False
    # Reject obvious hash-like / minified-asset false positives
    if re.match(r"^[0-9a-f]{16,}$", local):
        return False

    return True


def clean_email_set(emails: Iterable[str]) -> Set[str]:
    """Normalize, validate, de-artifact, and de-duplicate a collection of emails."""
    cleaned: Set[str] = set()
    for raw in emails:
        norm = normalize_email(raw)
        local, sep, domain = norm.partition("@")
        if sep:
            de_artifacted_local = _JS_UNICODE_ESCAPE_ARTIFACT.sub("", local)
            if de_artifacted_local != local:
                if not de_artifacted_local:
                    continue  # the whole local part was artifact junk - discard
                norm = f"{de_artifacted_local}@{domain}"
        if is_valid_business_email(norm):
            cleaned.add(norm)
    return cleaned


def is_priority_business_email(email: str) -> bool:
    """True if the email uses one of the common business prefixes (hr@, jobs@, etc)."""
    local = email.split("@", 1)[0].lower()
    return any(local == p or local.startswith(p) for p in BUSINESS_PREFIXES)
