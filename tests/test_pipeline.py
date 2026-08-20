import unittest

from wlca_engine.models import DataField, DataState, LifecycleModule, MaterialInput, Project
from wlca_engine.pipeline import run
from wlca_engine.seed_data import build_seed_repository
from wlca_engine.versioning import AssessmentStore


def verified(name, value, unit=None):
    return DataField(name, value, unit, DataState.VERIFIED, source="client")


def build_project():
    return Project(
        id="p1", name="Test Project",
        location=verified("location", "India"),
        gia_m2=verified("gia_m2", 10000),
        phase=verified("phase", "Stage 3"),
        reference_study_period_years=verified("reference_study_period_years", 60),
        scope=verified("scope", "A1-A5"),
        materials=[
            MaterialInput(id="mat-1", name="Concrete", category="concrete",
                          quantity=verified("quantity", 5000, "m3")),
        ],
    )


class PipelineReproducibilityTests(unittest.TestCase):
    def test_same_inputs_give_identical_totals(self):
        repo = build_seed_repository()
        project_a = build_project()
        project_b = build_project()
        result_a = run(project_a, repo, AssessmentStore())
        result_b = run(project_b, repo, AssessmentStore())
        self.assertEqual(result_a.assessment.total_co2e_kg, result_b.assessment.total_co2e_kg)

    def test_matches_spec_worked_example_baseline(self):
        """The spec's 1,250 tCO2e figure is the A1-A3 product-stage number,
        not the whole life total, so it is asserted at module level."""
        repo = build_seed_repository()
        project = build_project()
        result = run(project, repo, AssessmentStore())
        a1a3 = result.assessment.module_totals_kg()[LifecycleModule.A1_A3]
        self.assertAlmostEqual(a1a3 / 1000, 1250.0, delta=0.5)

    def test_matches_spec_worked_example_after_epd_supplied(self):
        repo = build_seed_repository()
        project = build_project()
        store = AssessmentStore()
        run(project, repo, store, change_reason="baseline")
        project.materials[0].set(DataField("grade", "C40/50", None, DataState.VERIFIED))
        project.materials[0].set(DataField("manufacturer_epd", "Supplier X", None, DataState.VERIFIED))
        result_v2 = run(project, repo, store, change_reason="EPD supplied")
        a1a3 = result_v2.assessment.module_totals_kg()[LifecycleModule.A1_A3]
        self.assertAlmostEqual(a1a3 / 1000, 1010.0, delta=0.5)
        self.assertEqual(result_v2.assessment.version, 2)
        # The whole life total drops by more than A1-A3 alone, because A5
        # wastage and B4 replacement are both derived from A1-A3.
        self.assertLess(result_v2.change_summary.delta_tco2e, -240.0)

    def test_module_d_is_never_netted_into_the_total(self):
        repo = build_seed_repository()
        project = build_project()
        result = run(project, repo, AssessmentStore())
        d = result.assessment.module_d_co2e_kg
        self.assertLess(d, 0)  # concrete recycles -> a credit exists
        recomputed = sum(
            r.co2e_kg for m in result.assessment.material_results
            for r in m.module_results if r.module is not LifecycleModule.D
        )
        self.assertAlmostEqual(result.assessment.total_co2e_kg, recomputed)

    def test_all_stages_present(self):
        repo = build_seed_repository()
        project = build_project()
        result = run(project, repo, AssessmentStore())
        stages = result.assessment.stage_totals_kg()
        for stage in ("A", "B", "C", "D"):
            self.assertIn(stage, stages, f"stage {stage} missing from results")


class ProjectCompletenessTests(unittest.TestCase):
    def test_missing_project_field_generates_critical_request(self):
        repo = build_seed_repository()
        project = build_project()
        project.gia_m2 = DataField("gia_m2")  # blank it out
        result = run(project, repo, AssessmentStore())
        field_names = [r.field_name for r in result.project_level_requests]
        self.assertIn("gia_m2", field_names)

    def test_missing_material_quantity_blocks_that_material_only(self):
        repo = build_seed_repository()
        project = build_project()
        project.materials.append(MaterialInput(id="mat-2", name="Steel beams", category="steel",
                                                 quantity=DataField("quantity")))
        result = run(project, repo, AssessmentStore())
        steel_result = next(m for m in result.assessment.material_results if m.material_id == "mat-2")
        self.assertEqual(steel_result.total_co2e_kg, 0.0)
        self.assertEqual(steel_result.worst_data_state, DataState.MISSING_CRITICAL)
        concrete_result = next(m for m in result.assessment.material_results if m.material_id == "mat-1")
        self.assertGreater(concrete_result.total_co2e_kg, 0.0)


class QAAndConfidenceIntegrationTests(unittest.TestCase):
    def test_pipeline_output_passes_qa(self):
        repo = build_seed_repository()
        project = build_project()
        result = run(project, repo, AssessmentStore())
        self.assertTrue(result.qa_report.passed)

    def test_low_confidence_before_evidence_high_after(self):
        repo = build_seed_repository()
        project = build_project()
        store = AssessmentStore()
        result_v1 = run(project, repo, store)
        project.materials[0].set(DataField("grade", "C40/50", None, DataState.VERIFIED))
        project.materials[0].set(DataField("manufacturer_epd", "Supplier X", None, DataState.VERIFIED))
        result_v2 = run(project, repo, store)
        self.assertLess(result_v1.defensibility.score, result_v2.defensibility.score)


if __name__ == "__main__":
    unittest.main()
