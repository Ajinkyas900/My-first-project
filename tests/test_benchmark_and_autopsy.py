import unittest
from pathlib import Path

from wlca_engine.autopsy import PortfolioAutopsy, run_autopsy
from wlca_engine.benchmark import (
    BenchmarkReport,
    CaseResult,
    evaluate_release,
    load_cases,
    run_benchmark,
)
from wlca_engine.models import DataField, DataState, FailureCategory, MaterialInput, Project
from wlca_engine.pipeline import run
from wlca_engine.seed_data import build_seed_repository
from wlca_engine.versioning import AssessmentStore

LIBRARY = Path(__file__).resolve().parent.parent / "golden_cases" / "library.json"


class GoldenTestSetTests(unittest.TestCase):
    def test_every_golden_case_passes(self):
        """The library's expected values were derived by hand; this asserts
        the engine still reproduces them."""
        report = run_benchmark(load_cases(LIBRARY))
        self.assertTrue(report.passed_count == report.total, report.summary())
        self.assertLessEqual(report.worst_relative_error, 0.001)

    def test_library_is_not_empty(self):
        self.assertGreaterEqual(len(load_cases(LIBRARY)), 4)


class ReleaseGateTests(unittest.TestCase):
    def _report(self, *pairs):
        return BenchmarkReport([CaseResult(cid, ok) for cid, ok in pairs])

    def test_all_passing_first_release_is_approved(self):
        decision = evaluate_release(self._report(("a", True), ("b", True)))
        self.assertTrue(decision.approved)

    def test_any_failing_case_blocks_release(self):
        decision = evaluate_release(self._report(("a", True), ("b", False)))
        self.assertFalse(decision.approved)
        self.assertIn("b", " ".join(decision.notes))

    def test_regression_blocks_even_when_others_pass(self):
        previous = self._report(("a", True), ("b", True))
        current = self._report(("a", True), ("b", False))
        decision = evaluate_release(current, previous)
        self.assertFalse(decision.approved)
        self.assertFalse(decision.criteria["No critical regression against previous release"])

    def test_tolerance_breach_blocks_release(self):
        report = BenchmarkReport([CaseResult("a", True, [], max_relative_error=0.05)])
        decision = evaluate_release(report)
        self.assertFalse(decision.approved)


def _project_with(materials, **project_fields):
    def v(name, value, unit=None):
        return DataField(name, value, unit, DataState.VERIFIED, source="client")

    project = Project(
        id="p1", name="Autopsy Test",
        location=v("location", "India"), gia_m2=v("gia_m2", 1000),
        phase=v("phase", "3"), reference_study_period_years=v("reference_study_period_years", 60),
        scope=v("scope", "A-D"), materials=materials,
    )
    for key, value in project_fields.items():
        setattr(project, key, v(key, value))
    return project


class AutopsyTests(unittest.TestCase):
    def _run(self, project):
        return run_autopsy(run(project, build_seed_repository(), AssessmentStore()))

    def test_missing_energy_model_is_a_blocking_client_input_failure(self):
        project = _project_with([
            MaterialInput(id="m1", name="Concrete", category="concrete",
                           quantity=DataField("quantity", 100, "m3", DataState.VERIFIED)),
        ])
        report = self._run(project)
        self.assertGreaterEqual(report.blocking_count, 1)
        self.assertIn(FailureCategory.CLIENT_INPUT, report.by_category())

    def test_default_scenarios_are_recorded_as_methodology_findings(self):
        project = _project_with([
            MaterialInput(id="m1", name="Concrete", category="concrete",
                           quantity=DataField("quantity", 100, "m3", DataState.VERIFIED)),
        ])
        report = self._run(project)
        self.assertIn(FailureCategory.METHODOLOGY, report.by_category())

    def test_unknown_product_family_is_a_retrieval_failure(self):
        project = _project_with([
            MaterialInput(id="m1", name="Unobtainium cladding", category="unobtainium",
                           quantity=DataField("quantity", 10, "kg", DataState.VERIFIED)),
        ])
        report = self._run(project)
        self.assertIn(FailureCategory.RETRIEVAL, report.by_category())

    def test_summary_is_readable_when_there_are_findings(self):
        project = _project_with([
            MaterialInput(id="m1", name="Concrete", category="concrete",
                           quantity=DataField("quantity", 100, "m3", DataState.VERIFIED)),
        ])
        summary = self._run(project).summary()
        self.assertIn("finding", summary)


class PortfolioAutopsyTests(unittest.TestCase):
    def test_aggregates_and_ranks_weak_areas(self):
        portfolio = PortfolioAutopsy()
        for _ in range(3):
            project = _project_with([
                MaterialInput(id="m1", name="Concrete", category="concrete",
                               quantity=DataField("quantity", 100, "m3", DataState.VERIFIED)),
            ])
            portfolio.add(run_autopsy(run(project, build_seed_repository(), AssessmentStore())))

        counts = portfolio.category_counts()
        self.assertTrue(counts)
        weakest = portfolio.weakest_areas(top_n=1)
        self.assertEqual(len(weakest), 1)
        brief = portfolio.improvement_brief()
        self.assertIn("3 assessment(s)", brief)
        # Every ranked area must name a concrete remedy for a human to action.
        self.assertIn("->", brief)

    def test_empty_portfolio_is_handled(self):
        self.assertIn("No assessments", PortfolioAutopsy().improvement_brief())


if __name__ == "__main__":
    unittest.main()
