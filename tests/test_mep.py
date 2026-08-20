import unittest
from datetime import date

from wlca_engine.epd_repository import SelectionResult
from wlca_engine.mep import (
    MEPEvidenceTier,
    calculate_mep_a1_a3,
    classify_evidence,
    mep_data_requests_needed,
    mep_service_life,
)
from wlca_engine.models import DataField, DataState, EPDRecord, LifecycleModule, MaterialInput


def chiller(**fields):
    m = MaterialInput(
        id="mep-1", name="Chiller", category="mep",
        quantity=DataField("quantity", 4, "item", DataState.VERIFIED),
    )
    for k, v in fields.items():
        m.set(DataField(k, v, None, DataState.VERIFIED, source="client"))
    return m


def mep_epd(**overrides):
    defaults = dict(
        dataset_id="EPD-CHILLER-X", source="EPD International", publisher="EPD International",
        manufacturer="CoolCo", product_name="CoolCo chiller", product_family="mep",
        country="India", technology="chiller", declared_unit="kgCO2e/kg", factor_value=6.0,
        reference_year=2025, publication_date=date(2025, 1, 1), valid_until=None,
        verification="third-party verified", epd_version="1.0",
        lifecycle_modules=[LifecycleModule.A1_A3], approved=True, is_generic=False,
    )
    defaults.update(overrides)
    return EPDRecord(**defaults)


class EvidenceHierarchyTests(unittest.TestCase):
    def test_no_mass_no_epd_is_unusable(self):
        evidence = classify_evidence(chiller(), None)
        self.assertIs(evidence.tier, MEPEvidenceTier.NONE)
        self.assertIsNone(evidence.factor_kg_per_kg)

    def test_mass_only_falls_to_proxy(self):
        evidence = classify_evidence(chiller(equipment_mass_kg=1800, mep_subsystem="chiller"), None)
        self.assertIs(evidence.tier, MEPEvidenceTier.MASS_PROXY)

    def test_mass_plus_composition_reaches_tm65(self):
        evidence = classify_evidence(
            chiller(equipment_mass_kg=1800, material_composition="mixed"), None,
        )
        self.assertIs(evidence.tier, MEPEvidenceTier.TM65)
        # 4.2 base x 1.30 manufacturing uplift
        self.assertAlmostEqual(evidence.factor_kg_per_kg, 4.2 * 1.30)

    def test_product_epd_beats_tm65(self):
        selection = SelectionResult("mep-1", mep_epd(), None, needs_human_approval=False)
        evidence = classify_evidence(
            chiller(equipment_mass_kg=1800, material_composition="mixed"), selection,
        )
        self.assertIs(evidence.tier, MEPEvidenceTier.PRODUCT_EPD)

    def test_generic_epd_does_not_count_as_product_evidence(self):
        selection = SelectionResult(
            "mep-1", mep_epd(is_generic=True), None, needs_human_approval=False,
        )
        evidence = classify_evidence(chiller(equipment_mass_kg=1800), selection)
        self.assertIs(evidence.tier, MEPEvidenceTier.MASS_PROXY)


class MEPCalculationTests(unittest.TestCase):
    def test_tm65_arithmetic(self):
        material = chiller(equipment_mass_kg=1800, material_composition="mixed")
        result, evidence = calculate_mep_a1_a3(material, None)
        # 1800 kg x 4 units x (4.2 x 1.3)
        self.assertAlmostEqual(result.co2e_kg, 1800 * 4 * 4.2 * 1.30)
        self.assertEqual(result.data_state, DataState.ESTIMATED)

    def test_unusable_evidence_blocks_rather_than_guesses(self):
        result, evidence = calculate_mep_a1_a3(chiller(), None)
        self.assertEqual(result.co2e_kg, 0.0)
        self.assertEqual(result.data_state, DataState.MISSING_CRITICAL)

    def test_mass_declared_epd_without_mass_blocks(self):
        selection = SelectionResult("mep-1", mep_epd(), None, needs_human_approval=False)
        result, _ = calculate_mep_a1_a3(chiller(), selection)
        self.assertEqual(result.data_state, DataState.MISSING_CRITICAL)
        self.assertIn("equipment mass", " ".join(result.notes))

    def test_per_item_epd_uses_count_not_mass(self):
        selection = SelectionResult(
            "mep-1", mep_epd(declared_unit="kgCO2e/item", factor_value=9000.0),
            None, needs_human_approval=False,
        )
        result, _ = calculate_mep_a1_a3(chiller(manufacturer_epd="CoolCo"), selection)
        self.assertAlmostEqual(result.co2e_kg, 4 * 9000.0)


class MEPServiceLifeTests(unittest.TestCase):
    def test_subsystem_specific_default(self):
        years, state, _ = mep_service_life(chiller(mep_subsystem="cabling"))
        self.assertEqual(years, 40.0)
        self.assertEqual(state, DataState.ESTIMATED)

    def test_client_value_wins(self):
        years, state, _ = mep_service_life(chiller(mep_subsystem="cabling", service_life_years=25))
        self.assertEqual(years, 25)
        self.assertEqual(state, DataState.VERIFIED)


class MEPRequestTests(unittest.TestCase):
    def test_requests_target_the_next_evidence_tier(self):
        material = chiller(equipment_mass_kg=1800, mep_subsystem="chiller")
        evidence = classify_evidence(material, None)
        needed = mep_data_requests_needed(material, evidence)
        # Already has mass, so it should ask for what lifts it to TM65 and EPD.
        self.assertNotIn("equipment_mass_kg", needed)
        self.assertIn("material_composition", needed)
        self.assertIn("manufacturer_epd", needed)

    def test_unusable_item_asks_for_mass_first(self):
        material = chiller()
        needed = mep_data_requests_needed(material, classify_evidence(material, None))
        self.assertIn("equipment_mass_kg", needed)


if __name__ == "__main__":
    unittest.main()
