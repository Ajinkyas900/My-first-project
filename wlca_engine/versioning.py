"""Assessment versioning (spec sections 33-34).

New evidence never overwrites an old result -- it produces a new immutable
Assessment version with a recorded parent and change reason, so the delta
between "generic dataset" and "manufacturer EPD" (or any other update) stays
visible and explainable rather than silently replaced.
"""
from __future__ import annotations

from dataclasses import dataclass

from .models import Assessment


@dataclass
class ChangeSummary:
    project_id: str
    from_version: int
    to_version: int
    from_total_tco2e: float
    to_total_tco2e: float
    delta_tco2e: float
    delta_pct: float
    reason: str
    material_deltas: dict[str, float]

    def narrative(self) -> str:
        direction = "decreased" if self.delta_tco2e < 0 else "increased"
        return (
            f"Result {direction} from {self.from_total_tco2e:.0f} to {self.to_total_tco2e:.0f} tCO2e "
            f"({self.delta_tco2e:+.0f} tCO2e, {self.delta_pct:+.1f}%) between v{self.from_version} and "
            f"v{self.to_version}. Reason: {self.reason}"
        )


class AssessmentStore:
    def __init__(self) -> None:
        self._history: dict[str, list[Assessment]] = {}

    def add(self, assessment: Assessment) -> Assessment:
        self._history.setdefault(assessment.project_id, []).append(assessment)
        return assessment

    def latest(self, project_id: str) -> Assessment | None:
        history = self._history.get(project_id)
        return history[-1] if history else None

    def history(self, project_id: str) -> list[Assessment]:
        return list(self._history.get(project_id, []))

    def next_version(self, project_id: str) -> int:
        latest = self.latest(project_id)
        return (latest.version + 1) if latest else 1

    def diff(self, old: Assessment, new: Assessment, reason: str) -> ChangeSummary:
        old_by_material = {m.material_id: m.total_co2e_kg for m in old.material_results}
        new_by_material = {m.material_id: m.total_co2e_kg for m in new.material_results}
        all_ids = set(old_by_material) | set(new_by_material)
        material_deltas = {
            mid: (new_by_material.get(mid, 0.0) - old_by_material.get(mid, 0.0)) / 1000.0
            for mid in all_ids
        }
        delta_kg = new.total_co2e_kg - old.total_co2e_kg
        delta_pct = (delta_kg / old.total_co2e_kg * 100) if old.total_co2e_kg else 0.0
        return ChangeSummary(
            project_id=old.project_id,
            from_version=old.version,
            to_version=new.version,
            from_total_tco2e=old.total_co2e_tonnes,
            to_total_tco2e=new.total_co2e_tonnes,
            delta_tco2e=delta_kg / 1000.0,
            delta_pct=delta_pct,
            reason=reason,
            material_deltas=material_deltas,
        )
