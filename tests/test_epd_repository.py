import unittest
from datetime import date

from wlca_engine.epd_repository import EPDRepository, assess_dataset_update
from wlca_engine.models import DataField, DataState, EPDRecord, LifecycleModule, MaterialInput
from wlca_engine.seed_data import build_seed_repository


def make_epd(**overrides) -> EPDRecord:
    defaults = dict(
        dataset_id="X", source="EPD International", publisher="EPD International",
        manufacturer="ACME", product_name="ACME product", product_family="insulation",
        country="India", technology="mineral wool", declared_unit="kgCO2e/kg",
        factor_value=1.0, reference_year=2025, publication_date=date(2025, 1, 1),
        valid_until=None, verification="third-party verified", epd_version="1.0",
        lifecycle_modules=[LifecycleModule.A1_A3], approved=True,
    )
    defaults.update(overrides)
    return EPDRecord(**defaults)


class NoSourceNoFactorTests(unittest.TestCase):
    def test_no_candidates_returns_none_not_a_guess(self):
        repo = EPDRepository([])
        material = MaterialInput(id="m1", name="Mystery material", category="unobtainium",
                                  quantity=DataField("quantity", 1, "kg", DataState.VERIFIED))
        result = repo.select_factor(material, required_product_family="unobtainium", required_country="India")
        self.assertIsNone(result.selected)
        self.assertFalse(result.needs_human_approval)  # nothing to approve, hard stop

    def test_unapproved_candidate_is_not_auto_used(self):
        repo = EPDRepository([make_epd(approved=False)])
        material = MaterialInput(id="m1", name="Insulation", category="insulation",
                                  quantity=DataField("quantity", 100, "kg", DataState.VERIFIED))
        result = repo.select_factor(material, required_product_family="insulation", required_country="India")
        self.assertIsNone(result.selected)
        self.assertTrue(result.needs_human_approval)


class RepresentativenessTests(unittest.TestCase):
    def test_geographic_mismatch_flagged_not_auto_approved(self):
        """Failure #3: an EU EPD found for an Indian material must not be
        silently used just because it 'looks legitimate'."""
        repo = build_seed_repository()
        material = MaterialInput(id="m1", name="Mineral wool insulation", category="insulation",
                                  quantity=DataField("quantity", 500, "kg", DataState.VERIFIED))
        result = repo.select_factor(
            material, required_product_family="insulation", required_country="India",
            required_manufacturer="EuroInsulate GmbH",
        )
        self.assertIsNotNone(result.selected)
        self.assertTrue(result.needs_human_approval)
        self.assertIn("representativeness", result.rationale.lower())

    def test_product_match_beats_manufacturer_only_match(self):
        """Failure #4: same manufacturer, wrong product family, must not
        score as a good match."""
        repo = EPDRepository([
            make_epd(dataset_id="right-family", manufacturer="ACME", product_family="insulation", factor_value=1.0),
            make_epd(dataset_id="wrong-family", manufacturer="ACME", product_family="glazing", factor_value=0.5),
        ])
        material = MaterialInput(id="m1", name="Insulation", category="insulation",
                                  quantity=DataField("quantity", 100, "kg", DataState.VERIFIED))
        result = repo.select_factor(
            material, required_product_family="insulation", required_country="India",
            required_manufacturer="ACME",
        )
        self.assertEqual(result.selected.dataset_id, "right-family")

    def test_unspecified_manufacturer_prefers_generic_over_guessing_a_product(self):
        repo = build_seed_repository()
        material = MaterialInput(id="m1", name="Concrete", category="concrete",
                                  quantity=DataField("quantity", 5000, "m3", DataState.VERIFIED))
        result = repo.select_factor(material, required_product_family="concrete", required_country="India")
        self.assertTrue(result.selected.is_generic)

    def test_does_not_optimise_for_lowest_factor_value(self):
        """Failure #13: a lower-representativeness/lower-value candidate
        must not be preferred over a higher-representativeness one just
        because its factor is smaller."""
        repo = EPDRepository([
            make_epd(dataset_id="best-match", manufacturer="ACME", factor_value=5.0),
            make_epd(dataset_id="worse-match-cheaper", manufacturer="OtherCo", factor_value=0.1),
        ])
        material = MaterialInput(id="m1", name="Insulation", category="insulation",
                                  quantity=DataField("quantity", 100, "kg", DataState.VERIFIED))
        result = repo.select_factor(
            material, required_product_family="insulation", required_country="India",
            required_manufacturer="ACME",
        )
        self.assertEqual(result.selected.dataset_id, "best-match")


class DatasetUpdateTests(unittest.TestCase):
    def test_small_change_does_not_require_review(self):
        old = make_epd(dataset_id="d1", factor_value=220.0)
        new = make_epd(dataset_id="d1", factor_value=218.0)
        impact = assess_dataset_update(old, new)
        self.assertFalse(impact.review_required)

    def test_large_change_requires_review(self):
        old = make_epd(dataset_id="d1", factor_value=220.0)
        new = make_epd(dataset_id="d1", factor_value=140.0)
        impact = assess_dataset_update(old, new)
        self.assertTrue(impact.review_required)
        self.assertLess(impact.pct_change, -30)


if __name__ == "__main__":
    unittest.main()
