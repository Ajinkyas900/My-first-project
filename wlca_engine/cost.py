"""Cost / carbon trade-off (spec sections 28-29).

The point of this module is the sentence a director actually acts on:

    "Option B provides 72% of the carbon reduction of Option C at 18% of the
     incremental cost."

Cost is expressed as a percentage delta against the affected element's
baseline cost rather than an absolute figure, because a WLCA engine has no
business inventing rates. Where the assessor supplies a baseline element
cost, absolute figures and a cost-per-tonne-abated are derived from it; where
they don't, the curve still ranks options by carbon and relative cost and
simply reports cost-per-tonne as unavailable.
"""
from __future__ import annotations

from dataclasses import dataclass

from .decarbonisation import Recommendation


@dataclass
class CurvePoint:
    id: str
    name: str
    carbon_saving_tco2e: float
    cost_delta_pct: float
    baseline_cost: float | None
    cost_delta_absolute: float | None
    cost_per_tonne: float | None
    currency: str

    @property
    def is_win_win(self) -> bool:
        """Cheaper *and* lower carbon -- the options to do first."""
        return self.cost_delta_pct <= 0 and self.carbon_saving_tco2e > 0


def cost_carbon_curve(
    recommendations: list[Recommendation],
    currency: str = "INR",
    baseline_costs: dict[str, float] | None = None,
) -> list[CurvePoint]:
    """Build the trade-off curve, ordered by carbon saving.

    `baseline_costs` maps material_id -> baseline cost of that element. When
    supplied, absolute cost deltas and cost-per-tonne-abated are computed;
    when absent those fields stay None rather than being estimated.
    """
    baseline_costs = baseline_costs or {}
    points: list[CurvePoint] = []
    for rec in recommendations:
        if rec.excluded_reason is not None:
            continue
        baseline = baseline_costs.get(rec.hotspot.material_id)
        cost_delta = baseline * rec.cost_delta_pct if baseline is not None else None
        cost_per_tonne = (
            cost_delta / rec.carbon_saving_tco2e
            if cost_delta is not None and rec.carbon_saving_tco2e > 0
            else None
        )
        points.append(CurvePoint(
            id=rec.intervention.id,
            name=rec.intervention.name,
            carbon_saving_tco2e=rec.carbon_saving_tco2e,
            cost_delta_pct=rec.cost_delta_pct,
            baseline_cost=baseline,
            cost_delta_absolute=cost_delta,
            cost_per_tonne=cost_per_tonne,
            currency=currency,
        ))
    points.sort(key=lambda p: p.carbon_saving_tco2e, reverse=True)
    return points


def curve_narrative(points: list[CurvePoint]) -> str | None:
    """The decision-intelligence sentence from spec section 29.

    Compares the best value-for-money option against the highest-carbon-saving
    one, which is the comparison a director is actually choosing between.
    """
    if len(points) < 2:
        return None

    biggest = points[0]
    # Best value = most carbon saved per unit of incremental cost. Options
    # that are cheaper AND lower carbon win outright.
    def value_rank(p: CurvePoint) -> tuple[int, float]:
        if p.is_win_win:
            return (0, -p.carbon_saving_tco2e)
        if p.cost_delta_pct <= 0:
            return (1, -p.carbon_saving_tco2e)
        return (2, p.cost_delta_pct / max(p.carbon_saving_tco2e, 1e-9))

    best_value = min(points, key=value_rank)
    if best_value.id == biggest.id:
        if biggest.is_win_win:
            return (f"**{biggest.name}** is both the largest reduction "
                    f"({biggest.carbon_saving_tco2e:,.0f} tCO2e) and cost-neutral or better "
                    "-- there is no trade-off to make here, it should simply be adopted.")
        return (f"**{biggest.name}** delivers the largest reduction "
                f"({biggest.carbon_saving_tco2e:,.0f} tCO2e) and is also the best value "
                "per unit of incremental cost.")

    if biggest.carbon_saving_tco2e <= 0:
        return None
    carbon_ratio = best_value.carbon_saving_tco2e / biggest.carbon_saving_tco2e * 100

    if best_value.is_win_win:
        return (f"**{best_value.name}** provides {carbon_ratio:.0f}% of the carbon reduction "
                f"of {biggest.name} at no additional cost "
                f"({best_value.cost_delta_pct:+.0%} vs {biggest.cost_delta_pct:+.0%}).")

    if biggest.cost_delta_pct > 0:
        cost_ratio = best_value.cost_delta_pct / biggest.cost_delta_pct * 100
        return (f"**{best_value.name}** provides {carbon_ratio:.0f}% of the carbon reduction "
                f"of {biggest.name} at {cost_ratio:.0f}% of the incremental cost.")

    return (f"**{best_value.name}** provides {carbon_ratio:.0f}% of the carbon reduction "
            f"of {biggest.name} at a lower cost impact.")
