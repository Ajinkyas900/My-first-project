import unittest

from wlca_engine.models import DataField, DataState, MaterialInput, Priority
from wlca_engine.request_engine import FieldOutcome, decide_field


def make_material():
    return MaterialInput(
        id="m1", name="Concrete", category="concrete",
        quantity=DataField("quantity", 5000, "m3", DataState.VERIFIED),
    )


class RequestEngineTests(unittest.TestCase):
    def test_available_field_validates_without_asking(self):
        material = make_material()
        field = DataField("grade", "C40/50", None, DataState.VERIFIED)
        decision = decide_field(material, field, material_share_of_total_pct=100.0, proxy_available=True)
        self.assertEqual(decision.outcome, FieldOutcome.VALIDATE)
        self.assertFalse(decision.ask)

    def test_low_materiality_falls_back_silently(self):
        material = make_material()
        field = DataField("wastage_rate")
        decision = decide_field(material, field, material_share_of_total_pct=0.5, proxy_available=True)
        self.assertEqual(decision.outcome, FieldOutcome.FALLBACK)
        self.assertFalse(decision.ask)
        self.assertEqual(decision.resulting_state, DataState.ESTIMATED)

    def test_high_materiality_asks_even_when_proxy_available(self):
        """This is the spec's core differentiator: a generic proxy existing
        does not stop the system from asking when the field is material."""
        material = make_material()
        field = DataField("manufacturer_epd")
        decision = decide_field(material, field, material_share_of_total_pct=24.0, proxy_available=True)
        self.assertEqual(decision.outcome, FieldOutcome.PROXY)
        self.assertTrue(decision.ask)
        self.assertEqual(decision.priority, Priority.CRITICAL)
        self.assertEqual(decision.resulting_state, DataState.PROXY)

    def test_high_materiality_no_proxy_blocks(self):
        material = MaterialInput(
            id="m2", name="Insulation board", category="insulation",
            quantity=DataField("quantity", 800, "m2", DataState.VERIFIED),
        )
        field = DataField("density_kg_m3")
        decision = decide_field(material, field, material_share_of_total_pct=20.0, proxy_available=False)
        self.assertEqual(decision.outcome, FieldOutcome.BLOCKED)
        self.assertTrue(decision.ask)
        self.assertEqual(decision.resulting_state, DataState.MISSING_CRITICAL)

    def test_missing_quantity_always_blocks_and_asks(self):
        material = MaterialInput(id="m3", name="Steel", category="steel", quantity=DataField("quantity"))
        decision = decide_field(material, material.quantity, material_share_of_total_pct=0.0, proxy_available=True)
        self.assertEqual(decision.outcome, FieldOutcome.BLOCKED)
        self.assertTrue(decision.ask)
        self.assertEqual(decision.priority, Priority.CRITICAL)

    def test_question_text_is_specific_not_generic(self):
        material = make_material()
        field = DataField("manufacturer_epd")
        decision = decide_field(material, field, material_share_of_total_pct=24.0, proxy_available=True)
        from wlca_engine.request_engine import build_data_request
        request = build_data_request(material, decision)
        self.assertNotEqual(request.question.strip(), "Please provide more information.")
        self.assertIn("concrete grade", request.question.lower())


if __name__ == "__main__":
    unittest.main()
