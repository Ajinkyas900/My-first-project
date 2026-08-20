"""A small seed EPD/factor library used by the examples and tests.

Illustrative only -- values are plausible orders of magnitude for demo
purposes, not sourced from a real EPD programme. A production deployment
would load this from the governed dataset described in spec section 34
(publisher, verification, version, freshness checks, impact-based update
review) instead of a static module.
"""
from __future__ import annotations

from datetime import date

from .epd_repository import EPDRepository
from .models import EPDRecord, LifecycleModule


def build_seed_repository() -> EPDRepository:
    records = [
        EPDRecord(
            dataset_id="GEN-CONC-C4050-IN",
            source="regional-generic",
            publisher="National Generic Database",
            manufacturer=None,
            product_name="Generic ready-mix concrete, C40/50 equivalent",
            product_family="concrete",
            country="India",
            technology="OPC-based, regional grid mix",
            declared_unit="kgCO2e/m3",
            factor_value=250.0,
            reference_year=2023,
            publication_date=date(2023, 6, 1),
            valid_until=date(2027, 6, 1),
            verification="database-average, not third-party verified",
            epd_version="n/a",
            lifecycle_modules=[LifecycleModule.A1_A3],
            is_generic=True,
            approved=True,
            last_checked=date(2026, 1, 1),
        ),
        EPDRecord(
            dataset_id="EPD-CONC-SUPPLIERX-C4050",
            source="EPD International",
            publisher="EPD International",
            manufacturer="Supplier X",
            product_name="Supplier X ready-mix concrete C40/50",
            product_family="concrete",
            country="India",
            technology="OPC + 30% GGBS blend",
            declared_unit="kgCO2e/m3",
            factor_value=202.0,
            reference_year=2025,
            publication_date=date(2025, 3, 1),
            valid_until=date(2030, 3, 1),
            verification="third-party verified",
            epd_version="1.0",
            lifecycle_modules=[LifecycleModule.A1_A3],
            is_generic=False,
            approved=True,
            last_checked=date(2026, 1, 1),
        ),
        EPDRecord(
            dataset_id="GEN-STEEL-REBAR-IN",
            source="regional-generic",
            publisher="National Generic Database",
            manufacturer=None,
            product_name="Generic reinforcement steel, regional average",
            product_family="steel",
            country="India",
            technology="BF-BOF/EAF mixed grid average",
            declared_unit="kgCO2e/kg",
            factor_value=2.1,
            reference_year=2022,
            publication_date=date(2022, 5, 1),
            valid_until=date(2027, 5, 1),
            verification="database-average, not third-party verified",
            epd_version="n/a",
            lifecycle_modules=[LifecycleModule.A1_A3],
            is_generic=True,
            approved=True,
            last_checked=date(2026, 1, 1),
        ),
        EPDRecord(
            dataset_id="GEN-INSUL-MINWOOL-IN",
            source="regional-generic",
            publisher="National Generic Database",
            manufacturer=None,
            product_name="Generic mineral wool insulation, regional average",
            product_family="insulation",
            country="India",
            technology="rock/mineral wool, standard density",
            declared_unit="kgCO2e/kg",
            factor_value=1.45,
            reference_year=2021,
            publication_date=date(2021, 4, 1),
            valid_until=date(2026, 4, 1),
            verification="database-average, not third-party verified",
            epd_version="n/a",
            lifecycle_modules=[LifecycleModule.A1_A3],
            is_generic=True,
            approved=True,
            last_checked=date(2026, 1, 1),
        ),
        EPDRecord(
            dataset_id="EPD-INSUL-EU-MINWOOL",
            source="EPD International",
            publisher="EPD International",
            manufacturer="EuroInsulate GmbH",
            product_name="EuroInsulate mineral wool, Density 45",
            product_family="insulation",
            country="Germany",
            technology="rock/mineral wool, EU grid",
            declared_unit="kgCO2e/kg",
            factor_value=1.05,
            reference_year=2025,
            publication_date=date(2025, 1, 1),
            valid_until=date(2030, 1, 1),
            verification="third-party verified",
            epd_version="2.0",
            lifecycle_modules=[LifecycleModule.A1_A3],
            is_generic=False,
            approved=True,
            last_checked=date(2026, 1, 1),
        ),
    ]
    return EPDRepository(records)
