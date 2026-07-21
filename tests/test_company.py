import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from company import Company, InternshipScore  # noqa: E402


def test_internship_score_high_with_actual_internship_listings():
    # Real internship postings are the strongest signal and should push
    # the score to the top even without every other signal present.
    score = InternshipScore.compute(
        internship_keyword_hits={"stage", "pfe"},
        has_careers_page=True,
        has_hr_email=True,
        industry_match=True,
        internship_listing_count=3,
    )
    assert score.stars == 5
    assert "internship-specific posting" in score.reason


def test_internship_score_moderate_with_only_generic_keywords():
    # Bare keyword presence (no structured listings found) should no
    # longer be enough on its own to reach the top score.
    score = InternshipScore.compute(
        internship_keyword_hits={"stage", "pfe"},
        has_careers_page=True,
        has_hr_email=True,
        industry_match=True,
    )
    assert score.stars == 4
    assert "internship-related terms" in score.reason


def test_internship_score_low_when_no_signals():
    score = InternshipScore.compute(
        internship_keyword_hits=set(),
        has_careers_page=False,
        has_hr_email=False,
        industry_match=False,
    )
    assert score.stars == 1


def test_internship_score_notes_generic_job_listings_without_internship_match():
    score = InternshipScore.compute(
        internship_keyword_hits=set(),
        has_careers_page=True,
        has_hr_email=False,
        industry_match=False,
        internship_listing_count=0,
        job_listing_count=4,
    )
    assert "open position" in score.reason
    assert "internship-specific posting" not in score.reason


def test_company_merge_combines_sets():
    a = Company(name="Acme", website="https://acme.ma")
    a.emails = {"info@acme.ma"}
    b = Company(name="Acme", website="https://acme.ma")
    b.emails = {"hr@acme.ma"}
    b.technologies = {"python"}

    a.merge(b)

    assert a.emails == {"info@acme.ma", "hr@acme.ma"}
    assert a.technologies == {"python"}


def test_company_merge_dedupes_job_listings_case_insensitively():
    a = Company(name="Acme", website="https://acme.ma")
    a.job_listings = ["Stage PFE - Backend"]
    a.internship_listings = ["Stage PFE - Backend"]
    b = Company(name="Acme", website="https://acme.ma")
    b.job_listings = ["stage pfe - backend", "Stage PFA - Frontend"]
    b.internship_listings = ["stage pfe - backend", "Stage PFA - Frontend"]

    a.merge(b)

    assert a.job_listings == ["Stage PFE - Backend", "Stage PFA - Frontend"]
    assert a.internship_listings == ["Stage PFE - Backend", "Stage PFA - Frontend"]


def test_company_merge_refreshes_stale_name_with_new_crawls_name():
    # Regression: a company already in the master list used to keep its
    # ORIGINAL name forever, even after a name-extraction improvement -
    # merge() never touched .name. A fresh crawl's cleaned name should
    # replace whatever was stored, so improvements actually reach
    # companies already in output/master_list.json.
    stale = Company(name="HCLTech Morocco: Supercharging Progress | AI, Engineering and Cloud",
                     website="https://www.hcltech.com/geo-presence/morocco")
    fresh = Company(name="HCLTech Morocco", website="https://www.hcltech.com/geo-presence/morocco")

    stale.merge(fresh)

    assert stale.name == "HCLTech Morocco"


def test_company_merge_keeps_old_name_if_new_crawl_has_none():
    existing = Company(name="Acme", website="https://acme.ma")
    empty_result = Company(name="", website="https://acme.ma")

    existing.merge(empty_result)

    assert existing.name == "Acme"


def test_best_email_prefers_role_prefix_on_same_domain():
    c = Company(name="Acme", website="https://acme.ma")
    c.emails = {"info@acme.ma", "hr@acme.ma", "random@other.com"}
    assert c.best_email() == "hr@acme.ma"


def test_best_email_prefers_same_domain_over_role_prefix_elsewhere():
    c = Company(name="Acme", website="https://acme.ma")
    c.emails = {"contact@acme.ma", "hr@totallydifferent.com"}
    assert c.best_email() == "contact@acme.ma"


def test_best_email_falls_back_to_any_email_when_no_domain_match():
    c = Company(name="Acme", website="https://acme.ma")
    c.emails = {"random@other.com"}
    assert c.best_email() == "random@other.com"


def test_best_email_empty_when_no_emails():
    c = Company(name="Acme", website="https://acme.ma")
    assert c.best_email() == ""


def test_company_to_row_contains_all_columns():
    c = Company(name="Acme", website="https://acme.ma", city="Rabat")
    c.finalize_score()
    row = c.to_row()
    expected_keys = {
        "Company", "Website", "City", "Industry", "Email", "All Emails Found", "Phone",
        "LinkedIn", "Careers", "Internship Probability", "Open Positions",
        "Internship Listings", "Technologies", "Notes", "Date Crawled",
    }
    assert expected_keys.issubset(row.keys())


def test_company_to_row_reflects_internship_listings():
    c = Company(name="Acme", website="https://acme.ma")
    c.job_listings = ["Stage PFE - Backend", "Comptable Senior"]
    c.internship_listings = ["Stage PFE - Backend"]
    c.finalize_score()
    row = c.to_row()
    assert row["Open Positions"] == 2
    assert "Stage PFE - Backend" in row["Internship Listings"]
