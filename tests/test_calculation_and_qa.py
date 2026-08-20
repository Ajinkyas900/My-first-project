import unittest
from datetime import date

from wlca_engine.calculation import (
    MaterialContext,
    build_material_result,
    calculate_a1_a3,
    calculate_b4_replacement,
)
from wlca_engine.models import EndOfLifeRoute
from wlca_engine.epd_repository import EPDRepository, SelectionResult
from wlca_engine.models import (
    Assessment,
    DataField,
    DataState,
    EPDRecord,
    LifecycleModule,
    MaterialInput,
    ModuleResult,
)
from wlca_engine.qa import run_qa
from datetime import datetime, timezone


def make_epd(**overrides):
    defaults = dict(
        dataset_id="D1", source="EPD International", publisher="EPD International",
        manufacturer="ACME", product_name="ACME concrete", product_family="concrete",
        country="India", technology="OPC", declared_unit="kgCO2e/m3", factor_value=200.0,
        reference_year=2025, publication_date=date(2025, 1, 1), valid_until=None,
        verification="third-party verified", epd_version="1.0",
        lifecycle_modules=[LifecycleModule.A1_A3], approved=True,
    )
    defaults.update(overrides)
    return EPDRecord(**defaults)


class CalculationTests(unittest.TestCase):
    def test_a1_a3_multiplies_converted_quantity_by_factor(self):
        material = MaterialInput(id="m1", name="Concrete", category="concrete",
                                  quantity=DataField("quantity", 100, "m3", DataState.VERIFIED))
        epd = make_epd(factor_value=200.0)
        selection = SelectionResult("m1", epd, None, needs_human_approval=False)
        result = calculate_a1_a3(material, selection, DataState.VERIFIED)
        self.assertAlmostEqual(result.co2e_kg, 100 * 200.0)
        self.assertEqual(result.data_state, DataState.VERIFIED)

    def test_a1_a3_no_selection_returns_zero_missing_critical(self):
        material = MaterialInput(id="m1", name="Concrete", category="concrete",
                                  quantity=DataField("quantity", 100, "m3", DataState.VERIFIED))
        selection = SelectionResult("m1", None, None, needs_human_approval=False, rationale="no dataset")
        result = calculate_a1_a3(material, selection, DataState.VERIFIED)
        self.assertEqual(result.co2e_kg, 0.0)
        self.assertEqual(result.data_state, DataState.MISSING_CRITICAL)

    def test_a1_a3_blocked_conversion_does_not_guess(self):
        material = MaterialInput(id="m1", name="Insulation board", category="insulation",
                                  quantity=DataField("quantity", 200, "m2", DataState.VERIFIED))
        epd = make_epd(dataset_id="ins1", product_family="insulation", declared_unit="kgCO2e/kg")
        selection = SelectionResult("m1", epd, None, needs_human_approval=False)
        result = calculate_a1_a3(material, selection, DataState.VERIFIED)
        self.assertEqual(result.co2e_kg, 0.0)
        self.assertEqual(result.data_state, DataState.MISSING_CRITICAL)
        self.assertTrue(any("blocked" in n for n in result.notes))

    def _context(self, service_life_years, rsp_years=60, a1a3_kg=100.0):
        material = MaterialInput(id="m1", name="Item", category="mep",
                                  quantity=DataField("quantity", 1, "kg", DataState.VERIFIED))
        a1a3 = ModuleResult(LifecycleModule.A1_A3, a1a3_kg, DataState.VERIFIED, "D1", notes=["x"])
        return MaterialContext(
            material=material, mass_kg=1.0, mass_state=DataState.VERIFIED, mass_note=None,
            a1a3=a1a3, service_life_years=service_life_years,
            service_life_state=DataState.VERIFIED,
            end_of_life_route=EndOfLifeRoute.LANDFILL, eol_route_state=DataState.PROXY,
            rsp_years=rsp_years,
        )

    def test_replacement_count_follows_rsp_over_service_life(self):
        # RSP 60 years, service life 25 years -> ceil(60/25) - 1 = 2 replacements
        ctx = self._context(service_life_years=25)
        self.assertEqual(ctx.replacements, 2)
        result = calculate_b4_replacement(ctx)
        self.assertAlmostEqual(result.co2e_kg, ctx.a1a3.co2e_kg * 2)

    def test_service_life_beyond_rsp_needs_no_replacement(self):
        ctx = self._context(service_life_years=120)
        self.assertEqual(ctx.replacements, 0)
        self.assertEqual(calculate_b4_replacement(ctx).co2e_kg, 0.0)


class QATests(unittest.TestCase):
    def test_missing_critical_with_nonzero_value_is_an_error(self):
        from wlca_engine.models import MaterialResult, ModuleResult
        bad_result = ModuleResult(LifecycleModule.A1_A3, 500.0, DataState.MISSING_CRITICAL, None)
        material_result = MaterialResult("m1", "Bad material", [bad_result])
        assessment = Assessment("p1", 1, datetime.now(timezone.utc), [material_result], "0.1.0")
        report = run_qa(assessment)
        self.assertFalse(report.passed)

    def test_clean_assessment_passes(self):
        from wlca_engine.models import MaterialResult, ModuleResult
        good = ModuleResult(LifecycleModule.A1_A3, 500.0, DataState.VERIFIED, "D1", notes=["ok"])
        material_result = build_material_result(
            MaterialInput(id="m1", name="Concrete", category="concrete",
                          quantity=DataField("quantity", 1, "m3", DataState.VERIFIED)),
            [good],
        )
        assessment = Assessment("p1", 1, datetime.now(timezone.utc), [material_result], "0.1.0")
        report = run_qa(assessment)
        self.assertTrue(report.passed)


if __name__ == "__main__":
    unittest.main()
