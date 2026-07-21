import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from utils import classify_link, extract_phones, normalize_url, same_domain  # noqa: E402


def test_extract_phones_finds_moroccan_mobile():
    text = "Appelez-nous au +212 6 12 34 56 78 ou 0522 12 34 56."
    phones = extract_phones(text)
    assert len(phones) >= 1


def test_normalize_url_resolves_relative_path():
    result = normalize_url("/contact", base="https://acme.ma/home")
    assert result == "https://acme.ma/contact"


def test_same_domain_true_for_matching_hosts():
    assert same_domain("https://acme.ma/contact", "https://acme.ma/careers")


def test_same_domain_false_for_different_hosts():
    assert not same_domain("https://acme.ma/contact", "https://other.ma/")


def test_classify_link_detects_careers_page():
    assert classify_link("https://acme.ma/recrutement", "Recrutement") == "careers"


def test_classify_link_detects_internship_page():
    assert classify_link("https://acme.ma/stage-pfe", "Stage PFE") == "internship"
