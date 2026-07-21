import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from email_validator import (  # noqa: E402
    clean_email_set,
    extract_emails,
    is_valid_business_email,
)


def test_extract_emails_finds_basic_address():
    text = "Contactez-nous: contact@example-company.ma pour plus d'informations."
    emails = extract_emails(text)
    assert "contact@example-company.ma" in emails


def test_is_valid_business_email_rejects_fake_domains():
    assert not is_valid_business_email("hr@example.com")
    assert not is_valid_business_email("info@test.com")


def test_is_valid_business_email_accepts_real_looking_address():
    assert is_valid_business_email("jobs@techcorp.ma")
    assert is_valid_business_email("recrutement@techmaroc.co.ma")


def test_is_valid_business_email_rejects_image_filenames():
    assert not is_valid_business_email("logo@2x.png")


def test_clean_email_set_deduplicates_and_normalizes():
    raw = {"HR@TechCorp.ma", "hr@techcorp.ma", "info@example.com"}
    cleaned = clean_email_set(raw)
    assert cleaned == {"hr@techcorp.ma"}


def test_clean_email_set_strips_js_unicode_escape_artifact():
    # "u003e" is a leftover "\u003e" (i.e. '>') from inline JS/JSON text
    # that lost its backslash during plain-text extraction. The real
    # email after the artifact should still be recovered.
    raw = {"u003einfo@mordorintelligence.com"}
    cleaned = clean_email_set(raw)
    assert cleaned == {"info@mordorintelligence.com"}


def test_clean_email_set_discards_email_that_is_entirely_artifact():
    raw = {"u003e@somedomain.com"}
    cleaned = clean_email_set(raw)
    assert cleaned == set()


def test_clean_email_set_rejects_placeholder_emails():
    raw = {"john@company.com", "jane@acme.com", "real.contact@techcorp.ma"}
    cleaned = clean_email_set(raw)
    assert cleaned == {"real.contact@techcorp.ma"}


def test_clean_email_set_rejects_generic_placeholder_domain_regardless_of_tld():
    # "entreprise"/"company"/"societe" as the domain's first label is
    # placeholder contact-form text (e.g. placeholder="you@entreprise.ma")
    # regardless of which TLD it happens to be paired with.
    raw = {
        "vous@entreprise.ma", "you@company.ma", "info@societe.fr",
        "info@crystalit.ma",
    }
    cleaned = clean_email_set(raw)
    assert cleaned == {"info@crystalit.ma"}
