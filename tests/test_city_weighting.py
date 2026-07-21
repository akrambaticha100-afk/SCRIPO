"""
Tests for build_queries()'s weighted city coverage (city_weights config) -
primary cities (Casablanca/Rabat by default) get full industry coverage
scaled by weight, other cities get light coverage.
"""
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from config import ScraperConfig  # noqa: E402
from search import build_queries  # noqa: E402


def _cfg(**overrides):
    cfg = ScraperConfig()
    cfg.cities = ["Rabat", "Salé", "Casablanca", "Kénitra"]
    cfg.industries = ["Software Development", "Cybersecurity", "AI"]
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def test_default_weights_give_casablanca_more_queries_than_rabat():
    cfg = _cfg()
    counts = Counter(q.city for q in build_queries(cfg))
    assert counts["Casablanca"] > counts["Rabat"]
    # Roughly a 60:40 ratio between the two primary cities.
    primary_total = counts["Casablanca"] + counts["Rabat"]
    casa_share = counts["Casablanca"] / primary_total
    assert 0.5 < casa_share < 0.7


def test_non_primary_cities_get_light_coverage_only():
    cfg = _cfg()
    counts = Counter(q.city for q in build_queries(cfg))
    # Light cities get 1 template x light_coverage_industries industries
    # + 1 directory query, i.e. far fewer than a primary city.
    assert counts["Salé"] < counts["Rabat"]
    assert counts["Kénitra"] < counts["Rabat"]
    assert counts["Salé"] == counts["Kénitra"]  # same light-coverage formula


def test_light_coverage_industries_config_limits_industry_count():
    cfg = _cfg(light_coverage_industries=1)
    queries = build_queries(cfg)
    sale_industries = {q.industry for q in queries if q.city == "Salé"}
    assert sale_industries == {"Software Development"}  # only the first industry


def test_all_cities_equal_weight_gives_roughly_even_split():
    cfg = _cfg(city_weights={"Rabat": 1.0, "Salé": 1.0, "Casablanca": 1.0, "Kénitra": 1.0})
    counts = Counter(q.city for q in build_queries(cfg))
    values = list(counts.values())
    assert max(values) - min(values) <= 1  # all treated as primary, evenly weighted


def test_queries_are_interleaved_not_grouped_by_city():
    # Regression: cities used to be emitted in cfg.cities order, blocked
    # together - a small --max-queries cap would exhaust Rabat (listed
    # before Casablanca) and never reach Casablanca at all. Every city
    # should show up within the first few queries.
    cfg = _cfg()
    first_ten_cities = {q.city for q in build_queries(cfg)[:10]}
    assert first_ten_cities == set(cfg.cities)


def test_truncated_prefix_still_favors_casablanca_over_rabat():
    cfg = _cfg()
    counts = Counter(q.city for q in build_queries(cfg)[:12])
    assert counts["Casablanca"] >= counts["Rabat"] > 0


def test_every_city_still_appears_at_least_once():
    cfg = _cfg()
    counts = Counter(q.city for q in build_queries(cfg))
    for city in cfg.cities:
        assert counts[city] > 0
