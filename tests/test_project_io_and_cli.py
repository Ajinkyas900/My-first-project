import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from wlca_engine.cli import main
from wlca_engine.models import DataState
from wlca_engine.project_io import (
    BLANK_PROJECT_TEMPLATE,
    ProjectFileError,
    apply_answers,
    dump_json,
    load_project,
)


class ProjectFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, obj, name="project.json"):
        path = self.dir / name
        path.write_text(json.dumps(obj))
        return path

    def test_bare_value_is_treated_as_client_verified(self):
        path = self._write({
            "id": "p", "name": "P", "location": "India", "gia_m2": 100,
            "phase": "3", "reference_study_period_years": 60, "scope": "A-D",
            "materials": [{"id": "m", "name": "M", "category": "concrete",
                            "quantity": 10, "unit": "m3"}],
        })
        project = load_project(path)
        self.assertEqual(project.materials[0].quantity.state, DataState.VERIFIED)

    def test_explicit_estimated_state_is_preserved(self):
        path = self._write({
            "id": "p", "name": "P", "materials": [
                {"id": "m", "name": "M", "category": "concrete", "quantity": 10, "unit": "m3",
                 "fields": {"wastage_rate": {"value": 0.07, "state": "estimated",
                                              "source": "QS allowance"}}},
            ],
        })
        project = load_project(path)
        field = project.materials[0].get("wastage_rate")
        self.assertEqual(field.state, DataState.ESTIMATED)
        self.assertEqual(field.source, "QS allowance")

    def test_quantity_without_unit_is_rejected(self):
        path = self._write({
            "id": "p", "name": "P",
            "materials": [{"id": "m", "name": "M", "category": "concrete", "quantity": 10}],
        })
        with self.assertRaises(ProjectFileError) as ctx:
            load_project(path)
        self.assertIn("unit", str(ctx.exception))

    def test_null_quantity_is_allowed_and_blocks(self):
        path = self._write({
            "id": "p", "name": "P",
            "materials": [{"id": "m", "name": "M", "category": "concrete",
                            "quantity": None, "unit": "m3"}],
        })
        project = load_project(path)
        self.assertFalse(project.materials[0].quantity.is_available)

    def test_duplicate_material_ids_rejected(self):
        path = self._write({
            "id": "p", "name": "P", "materials": [
                {"id": "dup", "name": "A", "category": "concrete", "quantity": 1, "unit": "m3"},
                {"id": "dup", "name": "B", "category": "steel", "quantity": 1, "unit": "kg"},
            ],
        })
        with self.assertRaises(ProjectFileError) as ctx:
            load_project(path)
        self.assertIn("duplicate", str(ctx.exception).lower())

    def test_unknown_state_gives_helpful_error(self):
        path = self._write({
            "id": "p", "name": "P", "materials": [
                {"id": "m", "name": "M", "category": "concrete", "quantity": 1, "unit": "m3",
                 "fields": {"grade": {"value": "C40", "state": "probably"}}},
            ],
        })
        with self.assertRaises(ProjectFileError) as ctx:
            load_project(path)
        self.assertIn("verified", str(ctx.exception))

    def test_blank_template_round_trips(self):
        path = self.dir / "template.json"
        dump_json(BLANK_PROJECT_TEMPLATE, path)
        project = load_project(path)
        self.assertEqual(len(project.materials), 2)


class AnswerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.project_path = self.dir / "project.json"
        self.project_path.write_text(json.dumps({
            "id": "p", "name": "P", "location": "India", "gia_m2": 100,
            "phase": "3", "reference_study_period_years": 60, "scope": "A-D",
            "materials": [{"id": "mat-1", "name": "Concrete", "category": "concrete",
                            "quantity": 10, "unit": "m3"}],
        }))

    def tearDown(self):
        self.tmp.cleanup()

    def _answers(self, obj):
        path = self.dir / "answers.json"
        path.write_text(json.dumps(obj))
        return path

    def test_material_and_project_answers_apply(self):
        project = load_project(self.project_path)
        applied = apply_answers(project, self._answers({
            "mat-1": {"grade": "C40/50"},
            "*project*": {"annual_energy_kwh": 5000},
        }))
        self.assertEqual(len(applied), 2)
        self.assertEqual(project.materials[0].get("grade").value, "C40/50")
        self.assertEqual(project.annual_energy_kwh.value, 5000)

    def test_unknown_material_id_is_rejected_with_known_ids(self):
        project = load_project(self.project_path)
        with self.assertRaises(ProjectFileError) as ctx:
            apply_answers(project, self._answers({"nope": {"grade": "C40"}}))
        self.assertIn("mat-1", str(ctx.exception))

    def test_unknown_project_field_is_rejected(self):
        project = load_project(self.project_path)
        with self.assertRaises(ProjectFileError):
            apply_answers(project, self._answers({"*project*": {"not_a_field": 1}}))


class CLIEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def run_cli(argv) -> int:
        """Run a CLI command with its console output captured, so the test
        suite stays readable."""
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return main(argv)

    def test_template_assess_answer_cycle(self):
        project = self.dir / "project.json"
        outdir = self.dir / "out"

        self.assertEqual(self.run_cli(["template", str(project)]), 0)
        self.assertEqual(self.run_cli(["validate", str(project)]), 0)
        self.assertEqual(self.run_cli(["assess", str(project), "-o", str(outdir)]), 0)

        for name in ("technical_wlca.md", "executive_brief.md", "action_register.md",
                     "decarbonisation_roadmap.md", "results.json", "data_requests.json",
                     "assessment_history.json"):
            self.assertTrue((outdir / name).exists(), f"{name} was not written")

        v1 = json.loads((outdir / "results.json").read_text())
        self.assertEqual(v1["assessment"]["version"], 1)

        answers = self.dir / "answers.json"
        answers.write_text(json.dumps({
            "mat-concrete-01": {"manufacturer_epd": "Supplier X", "grade": "C40/50"},
        }))
        self.assertEqual(self.run_cli(["answer", str(project), str(answers), "-o", str(outdir)]), 0)

        v2 = json.loads((outdir / "results.json").read_text())
        self.assertEqual(v2["assessment"]["version"], 2)
        self.assertEqual(v2["assessment"]["parent_version"], 1)
        # Supplying the manufacturer EPD must reduce the product stage.
        self.assertLess(v2["totals"]["by_module_tco2e"]["A1-A3"],
                        v1["totals"]["by_module_tco2e"]["A1-A3"])
        self.assertIsNotNone(v2["change_summary"])

    def test_answer_before_assess_is_refused(self):
        project = self.dir / "project.json"
        self.run_cli(["template", str(project)])
        answers = self.dir / "answers.json"
        answers.write_text(json.dumps({"mat-concrete-01": {"grade": "C40"}}))
        self.assertEqual(self.run_cli(["answer", str(project), str(answers), "-o", str(self.dir / "out")]), 1)

    def test_template_refuses_to_clobber_without_force(self):
        project = self.dir / "project.json"
        self.run_cli(["template", str(project)])
        self.assertEqual(self.run_cli(["template", str(project)]), 1)
        self.assertEqual(self.run_cli(["template", str(project), "--force"]), 0)


if __name__ == "__main__":
    unittest.main()
