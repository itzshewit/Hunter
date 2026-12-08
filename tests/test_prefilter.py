"""Tests for deterministic pre-filter rules."""

from src.models import RawOpportunity
from src.prefilter import filter_items, passes_prefilter


def _opp(title, desc="", org=""):
    return RawOpportunity(title=title, organization=org, url="https://x.com/1",
                          description=desc)


class TestHardReject:
    def test_us_citizen_only_rejected(self):
        ok, reason = passes_prefilter(_opp(
            "Software Intern", "This role is for US citizens only."))
        assert not ok and "us citizens" in reason

    def test_security_clearance_rejected(self):
        ok, _ = passes_prefilter(_opp("Junior Developer", "Requires TS/SCI clearance"))
        assert not ok

    def test_unpaid_rejected(self):
        ok, _ = passes_prefilter(_opp("ML Internship", "Unpaid volunteer position"))
        assert not ok

    def test_senior_role_rejected(self):
        ok, _ = passes_prefilter(_opp("Staff Engineer", "10+ years experience required"))
        assert not ok

    def test_nursing_rejected(self):
        ok, _ = passes_prefilter(_opp("Registered Nurse", "Bachelor of Nursing degree"))
        assert not ok


class TestDomainMatch:
    def test_scholarship_passes(self):
        ok, reason = passes_prefilter(_opp(
            "Fully Funded MSc Scholarship in Computer Science",
            "100% tuition plus monthly stipend for international students"))
        assert ok

    def test_android_intern_passes(self):
        ok, _ = passes_prefilter(_opp(
            "Paid Android Developer Internship",
            "Kotlin, remote, $30/hr"))
        assert ok

    def test_irrelevant_marketing_rejected(self):
        ok, reason = passes_prefilter(_opp(
            "Summer Cook position at beach resort",
            "Apply now for seasonal hospitality work"))
        assert not ok
        assert "domain" in reason

    def test_filter_items_counts(self):
        items = [
            _opp("MSc Scholarship CS", "fully funded stipend"),
            _opp("Nurse wanted", "unpaid volunteer"),
            _opp("Random blog post", "cooking recipes"),
        ]
        # fix URLs for uniqueness isn't needed for prefilter
        passed, rejected = filter_items(items)
        assert len(passed) == 1
        assert rejected == 2
