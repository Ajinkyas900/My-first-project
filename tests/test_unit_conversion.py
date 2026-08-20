import unittest

from wlca_engine.unit_conversion import MissingConversionData, NoConversionPath, convert_quantity


class UnitConversionTests(unittest.TestCase):
    def test_same_unit_passthrough(self):
        self.assertEqual(convert_quantity(10, "m3", "m3"), 10)

    def test_kg_to_m3_with_density(self):
        # 1000 kg at density 500 kg/m3 -> 2 m3
        self.assertAlmostEqual(convert_quantity(1000, "kg", "m3", density_kg_m3=500), 2.0)

    def test_kg_to_m3_without_density_blocks(self):
        with self.assertRaises(MissingConversionData) as ctx:
            convert_quantity(1000, "kg", "m3")
        self.assertIn("density_kg_m3", ctx.exception.needed)

    def test_m2_to_kg_needs_density_and_thickness(self):
        # 100 m2 * 0.05 m thickness * 30 kg/m3 = 150 kg
        self.assertAlmostEqual(convert_quantity(100, "m2", "kg", density_kg_m3=30, thickness_mm=50), 150.0)

    def test_m2_to_kg_missing_thickness_blocks(self):
        with self.assertRaises(MissingConversionData) as ctx:
            convert_quantity(100, "m2", "kg", density_kg_m3=30)
        self.assertIn("thickness_mm", ctx.exception.needed)

    def test_no_conversion_path_raises(self):
        with self.assertRaises(NoConversionPath):
            convert_quantity(1, "count", "kgCO2e")


if __name__ == "__main__":
    unittest.main()
