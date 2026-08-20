import unittest

from wlca_engine.materiality import assess_field_materiality, classify_priority, missing_quantity_is_always_critical
from wlca_engine.models import DataField, DataState, MaterialInput, Priority


def make_material(category="concrete"):
    return MaterialInput(
        id="m1", name="Test material", category=category,
        quantity=DataField("quantity", 5000, "m3", DataState.VERIFIED),
    )


class MaterialityTests(unittest.TestCase):
    def test_high_share_high_sensitivity_is_critical(self):
        material = make_material("concrete")
        result = assess_field_materiality(material, DataField("manufacturer_epd"), material_share_of_total_pct=24.0)
        self.assertEqual(result.priority, Priority.CRITICAL)
        self.assertGreater(result.project_level_swing_pct, 3.0)

    def test_tiny_share_is_nice_to_have(self):
        material = make_material("concrete")
        result = assess_field_materiality(material, DataField("wastage_rate"), material_share_of_total_pct=0.5)
        self.assertEqual(result.priority, Priority.NICE_TO_HAVE)

    def test_classify_priority_thresholds(self):
        self.assertEqual(classify_priority(10.0), Priority.CRITICAL)
        self.assertEqual(classify_priority(2.0), Priority.IMPORTANT)
        self.assertEqual(classify_priority(0.1), Priority.NICE_TO_HAVE)

    def test_missing_quantity_always_critical(self):
        self.assertTrue(missing_quantity_is_always_critical(DataField("quantity")))
        self.assertFalse(missing_quantity_is_always_critical(DataField("quantity", 100, "m3", DataState.VERIFIED)))
        self.assertFalse(missing_quantity_is_always_critical(DataField("grade")))


if __name__ == "__main__":
    unittest.main()
