"""Tests for the anti-bias discovery matrix and DDG fetcher parsing."""

from src.discovery import DiscoveryEngine, build_query_pool
from src.fetchers.ddg_fetcher import _decode_ddg_url, parse_ddg_results


def test_query_pool_covers_all_mechanisms():
    pool = build_query_pool()
    mechanisms = {q["mechanism"].split()[0] for q in pool}
    assert {"M1", "M2", "M3", "M4", "M5", "M6"} <= mechanisms
    assert len(pool) > 100
    # every query carries a cycle marker
    assert all("2027" in q["query"] or "2028" in q["query"] for q in pool)


def test_discovery_engine_rotates_and_wraps(tmp_path):
    state = tmp_path / "state.json"
    engine = DiscoveryEngine(state_path=state, per_run=6)
    b1 = engine.next_batch()
    assert len(b1) == 6
    assert (tmp_path / "state.json").exists()
    # a second engine resumes from persisted offset -> different queries
    engine2 = DiscoveryEngine(state_path=state, per_run=6)
    b2 = engine2.next_batch()
    assert b1 != b2
    # after enough runs it wraps around the pool without repeating in-batch
    pool = build_query_pool()
    seen_queries = set()
    e = DiscoveryEngine(state_path=tmp_path / "s2.json", per_run=len(pool))
    batch = e.next_batch()
    assert len(batch) == len(pool)
    assert len({q["query"] for q in batch}) == len(pool)


def test_decode_ddg_redirect():
    assert _decode_ddg_url(
        "//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.edu%2Faid&rut=x"
    ) == "https://example.edu/aid"
    assert _decode_ddg_url("https://example.org/x") == "https://example.org/x"


SAMPLE_DDG = """
<html><body>
<div class="result results_links results_links_deep web-result">
  <a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.berea.edu%2Ffullyfunded&rut=1">
    Berea College Fully Funded</a>
  <a class="result__snippet">100% tuition covered for admitted students.</a>
</div>
<div class="result">
  <a class="result__a" href="https://direct.example.org/scholarship">Direct Link</a>
  <a class="result__snippet">Some snippet</a>
</div>
</body></html>
"""


def test_parse_ddg_results():
    items = parse_ddg_results(SAMPLE_DDG, mechanism="M1 TLD Dork")
    assert len(items) == 2
    assert items[0].url == "https://www.berea.edu/fullyfunded"
    assert items[0].mechanism == "M1 TLD Dork"
    assert items[0].source == "duckduckgo"
    assert "tuition" in items[0].description
    assert items[1].url == "https://direct.example.org/scholarship"
