import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from company import Company  # noqa: E402
from master_list import MasterListStore  # noqa: E402


def _make(website="https://acme.ma", name="Acme"):
    return Company(name=name, website=website)


def test_save_and_load_round_trip(tmp_path):
    store = MasterListStore(tmp_path / "master_list.json")
    c = _make()
    c.emails = {"hr@acme.ma"}
    c.job_listings = ["Stagiaire Dev"]
    c.status = "active"

    store.save({c.website: c})
    loaded = store.load()

    assert c.website in loaded
    assert loaded[c.website].emails == {"hr@acme.ma"}
    assert loaded[c.website].job_listings == ["Stagiaire Dev"]
    assert loaded[c.website].status == "active"


def test_load_missing_file_returns_empty_dict(tmp_path):
    store = MasterListStore(tmp_path / "does_not_exist.json")
    assert store.load() == {}


def test_load_corrupt_file_returns_empty_dict_not_crash(tmp_path):
    path = tmp_path / "master_list.json"
    path.write_text("{not valid json", encoding="utf-8")
    store = MasterListStore(path)
    assert store.load() == {}


def test_merge_run_results_adds_new_company():
    master = {}
    c = _make()
    MasterListStore.merge_run_results(master, [c])
    assert master[c.website] is c


def test_merge_run_results_merges_into_existing_and_bumps_last_seen():
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    existing = _make()
    existing.last_seen = yesterday
    existing.first_seen = yesterday
    existing.status = "stale"
    existing.recheck_failures = 1
    master = {existing.website: existing}

    fresh = _make()
    fresh.emails = {"jobs@acme.ma"}
    MasterListStore.merge_run_results(master, [fresh])

    merged = master[existing.website]
    assert merged.emails == {"jobs@acme.ma"}
    assert merged.last_seen == date.today().isoformat()
    assert merged.first_seen == yesterday  # earliest sighting preserved
    assert merged.status == "active"
    assert merged.recheck_failures == 0  # a successful recrawl clears failures


def test_find_stale_flags_old_last_seen_and_skips_recent():
    old = _make(website="https://old.ma", name="Old Co")
    old.last_seen = (date.today() - timedelta(days=45)).isoformat()
    recent = _make(website="https://new.ma", name="New Co")
    recent.last_seen = date.today().isoformat()

    master = {old.website: old, recent.website: recent}
    stale = MasterListStore.find_stale(master, stale_after_days=30)

    assert [c.website for c in stale] == ["https://old.ma"]
    assert old.status == "stale"
    assert recent.status == "active"


def test_find_stale_skips_already_dead_companies():
    dead = _make(website="https://dead.ma", name="Dead Co")
    dead.last_seen = (date.today() - timedelta(days=90)).isoformat()
    dead.status = "dead"
    master = {dead.website: dead}

    stale = MasterListStore.find_stale(master, stale_after_days=30)

    assert stale == []
    assert dead.status == "dead"  # refresh_status() must not resurrect it


def test_find_stale_respects_limit_and_orders_oldest_first():
    oldest = _make(website="https://a.ma", name="A")
    oldest.last_seen = (date.today() - timedelta(days=90)).isoformat()
    middle = _make(website="https://b.ma", name="B")
    middle.last_seen = (date.today() - timedelta(days=60)).isoformat()
    newest_stale = _make(website="https://c.ma", name="C")
    newest_stale.last_seen = (date.today() - timedelta(days=31)).isoformat()

    master = {c.website: c for c in (newest_stale, oldest, middle)}
    stale = MasterListStore.find_stale(master, stale_after_days=30, limit=2)

    assert [c.website for c in stale] == ["https://a.ma", "https://b.ma"]


def test_mark_recheck_failed_becomes_stale_then_dead():
    c = _make()
    c.status = "active"

    c.mark_recheck_failed(dead_after_failures=2)
    assert c.status == "stale"
    assert c.recheck_failures == 1

    c.mark_recheck_failed(dead_after_failures=2)
    assert c.status == "dead"
    assert c.recheck_failures == 2


def test_successful_merge_resurrects_a_dead_company():
    c = _make()
    c.status = "dead"
    c.recheck_failures = 3

    c.merge(_make())

    assert c.status == "active"
    assert c.recheck_failures == 0
