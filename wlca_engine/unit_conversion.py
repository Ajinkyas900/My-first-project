"""Deterministic unit conversion.

Hard rule (spec Failure #2/#5): if a conversion needs a parameter the engine
doesn't have (density, thickness, ...), it must NOT guess a plausible value.
It raises MissingConversionData so the caller can route the field through
the request engine instead.
"""
from __future__ import annotations


class MissingConversionData(Exception):
    def __init__(self, needed: list[str], from_unit: str, to_unit: str):
        self.needed = needed
        self.from_unit = from_unit
        self.to_unit = to_unit
        super().__init__(
            f"cannot convert {from_unit} -> {to_unit} without: {', '.join(needed)}"
        )


class NoConversionPath(Exception):
    pass


def convert_quantity(
    value: float,
    from_unit: str,
    to_unit: str,
    density_kg_m3: float | None = None,
    thickness_mm: float | None = None,
) -> float:
    f = from_unit.strip().lower()
    t = to_unit.strip().lower()

    if f == t:
        return value

    pair = {f, t}

    if pair == {"kg", "m3"}:
        if density_kg_m3 is None:
            raise MissingConversionData(["density_kg_m3"], f, t)
        return value * density_kg_m3 if f == "m3" else value / density_kg_m3

    if pair == {"kg", "m2"}:
        missing = [name for name, v in (("density_kg_m3", density_kg_m3), ("thickness_mm", thickness_mm)) if v is None]
        if missing:
            raise MissingConversionData(missing, f, t)
        thickness_m = thickness_mm / 1000.0
        if f == "m2":
            return value * thickness_m * density_kg_m3
        return value / (thickness_m * density_kg_m3)

    if pair == {"m3", "m2"}:
        if thickness_mm is None:
            raise MissingConversionData(["thickness_mm"], f, t)
        thickness_m = thickness_mm / 1000.0
        return value * thickness_m if f == "m2" else value / thickness_m

    if pair == {"tonnes", "kg"} or pair == {"t", "kg"}:
        return value * 1000.0 if f in ("tonnes", "t") else value / 1000.0

    raise NoConversionPath(f"no defined conversion path between '{from_unit}' and '{to_unit}'")
