"""Generate Kaggle `dataset-metadata.json` with per-file and per-column documentation.

Stages the 38 parquet files of the Kaggle dataset
(prasadgade/india-upi-ecosystem-2018-2025) plus full metadata into build/kaggle_upload/.

Usage:
    python scripts/generate_kaggle_metadata.py

Output:
    build/kaggle_upload/dataset-metadata.json  (publishable via `kaggle datasets version`)
    build/kaggle_upload/*.parquet              (byte-identical copies of the published files)

The generated metadata fails loudly (exit 1) if any file or column lacks a
description, so documentation can never silently drift out of date.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[1]
STAGING_DIR = REPO_ROOT / "build" / "kaggle_upload"
ABOUT_FILE = REPO_ROOT / "docs" / "kaggle_about.md"

DATASET_ID = "prasadgade/india-upi-ecosystem-2018-2025"
DATASET_ID_NO = 9726567
TITLE = "India UPI Ecosystem 2018-2025"
SUBTITLE = "India's UPI: district transactions, market share, forecasts & cash (2018-2025)"
KEYWORDS = [
    "finance",
    "economics",
    "india",
]
USER_SPECIFIED_SOURCES = (
    "This dataset combines three public, authoritative sources:\n\n"
    "1. **PhonePe Pulse** (https://github.com/PhonePe/pulse) — district-level UPI "
    "transactions, user registrations, device brands, and insurance data. Governed by "
    "CDLA-Permissive-2.0.\n"
    "2. **NPCI UPI Ecosystem Statistics** (https://www.npci.org.in/what-we-do/upi/upi-ecosystem-statistics) "
    "— official monthly UPI volumes and per-app market share, published by the body that operates UPI.\n"
    "3. **RBI DBIE** (https://dbie.rbi.org.in) — Reserve Bank of India's currency-in-circulation "
    "and ATM transaction statistics.\n\n"
    "All three are official/public sources; no proprietary data is included."
)

# Kaggle filename -> local repo path (relative to repo root)
FILES: dict[str, str] = {
    # Bronze layer (raw, with source/ingested_at traceability)
    "agg_transactions_country.parquet": "data/bronze/phonepe_pulse/agg_transactions_country.parquet",
    "agg_users_country.parquet": "data/bronze/phonepe_pulse/agg_users_country.parquet",
    "aggregated_insurance.parquet": "data/bronze/phonepe_pulse/aggregated_insurance.parquet",
    "map_transactions_district.parquet": "data/bronze/phonepe_pulse/map_transactions_district.parquet",
    "top_transactions.parquet": "data/bronze/phonepe_pulse/top_transactions.parquet",
    "monthly_upi_volumes.parquet": "data/bronze/npci/monthly_upi_volumes.parquet",
    "yearly_upi_volumes.parquet": "data/bronze/npci/yearly_upi_volumes.parquet",
    "atm_transactions.parquet": "data/bronze/rbi/atm_transactions.parquet",
    "currency_in_circulation.parquet": "data/bronze/rbi/currency_in_circulation.parquet",
    # Silver layer (cleaned)
    "app_market_share.parquet": "data/silver/market_share/app_market_share.parquet",
    "npci_monthly_volumes.parquet": "data/silver/transactions/npci_monthly_volumes.parquet",
    "phonepe_agg_transactions.parquet": "data/silver/transactions/phonepe_agg_transactions.parquet",
    "phonepe_insurance.parquet": "data/silver/transactions/phonepe_insurance.parquet",
    "phonepe_top_transactions.parquet": "data/silver/transactions/phonepe_top_transactions.parquet",
    "rbi_atm_transactions.parquet": "data/silver/transactions/rbi_atm_transactions.parquet",
    "rbi_currency_circulation.parquet": "data/silver/transactions/rbi_currency_circulation.parquet",
    "district_transactions.parquet": "data/silver/geographic/district_transactions.parquet",
    "state_transactions.parquet": "data/silver/geographic/state_transactions.parquet",
    "phonepe_device_brands.parquet": "data/silver/users/phonepe_device_brands.parquet",
    "phonepe_user_aggregates.parquet": "data/silver/users/phonepe_user_aggregates.parquet",
    # Gold layer (star schema exports + analytics outputs)
    "arima_forecast.parquet": "data/gold/exports/arima_forecast.parquet",
    "cash_displacement_analysis.parquet": "data/gold/exports/cash_displacement_analysis.parquet",
    "dim_app.parquet": "data/gold/exports/dim_app.parquet",
    "dim_category.parquet": "data/gold/exports/dim_category.parquet",
    "dim_date.parquet": "data/gold/exports/dim_date.parquet",
    "dim_geography.parquet": "data/gold/exports/dim_geography.parquet",
    "district_clusters.parquet": "data/gold/exports/district_clusters.parquet",
    "fact_cash_displacement.parquet": "data/gold/exports/fact_cash_displacement.parquet",
    "fact_digital_divide.parquet": "data/gold/exports/fact_digital_divide.parquet",
    "fact_market_concentration.parquet": "data/gold/exports/fact_market_concentration.parquet",
    "fact_upi_transactions.parquet": "data/gold/exports/fact_upi_transactions.parquet",
    "forecast_combined.parquet": "data/gold/exports/forecast_combined.parquet",
    "hhi_analysis.parquet": "data/gold/exports/hhi_analysis.parquet",
    "seasonal_factors.parquet": "data/gold/exports/seasonal_factors.parquet",
    "state_analysis.parquet": "data/gold/exports/state_analysis.parquet",
    "underserved_districts.parquet": "data/gold/exports/underserved_districts.parquet",
    "v_monthly_summary.parquet": "data/gold/exports/v_monthly_summary.parquet",
    "v_state_rankings.parquet": "data/gold/exports/v_state_rankings.parquet",
}

FILE_DESCRIPTIONS: dict[str, str] = {
    "agg_transactions_country.parquet": (
        "Raw PhonePe Pulse data: quarterly country-level UPI transactions by category "
        "(5 categories, Q1 2018 - Q4 2024, 140 rows). PhonePe-only volumes, not whole-system NPCI figures."
    ),
    "agg_users_country.parquet": (
        "Raw PhonePe Pulse data: two row types in one table — user aggregates "
        "(registered_users, app_opens; 28 rows) and device-brand shares (device_brand, device_count, "
        "device_percentage; 187 rows). Unrelated columns are NaN in each row type."
    ),
    "aggregated_insurance.parquet": (
        "Raw PhonePe Pulse data: insurance policies sold through the platform (2020-2024, 19 rows). "
        "Count of policies and total premium value per quarter."
    ),
    "map_transactions_district.parquet": (
        "Raw PhonePe Pulse data: district-quarter UPI transactions as published "
        "(lowercase hyphenated state/district names, Q1 2018 - Q4 2024, 20,604 rows). "
        "Use district_transactions.parquet for the cleaned version."
    ),
    "top_transactions.parquet": (
        "Raw PhonePe Pulse data: top states, districts, and pincodes by transaction "
        "count and value per quarter (2018-2024, 840 rows)."
    ),
    "monthly_upi_volumes.parquet": (
        "Raw NPCI official monthly UPI statistics: total transaction volume and value "
        "(Jan 2022 - Jun 2025, 42 rows). The ground-truth whole-system figures."
    ),
    "yearly_upi_volumes.parquet": (
        "Raw NPCI official yearly UPI statistics: total transaction volume and value "
        "with YoY growth (2017-2024, 8 rows)."
    ),
    "atm_transactions.parquet": (
        "Raw RBI DBIE data: quarterly ATM withdrawal volumes in millions "
        "(Q1 2019 - Q2 2025, 26 rows). Used to test the cash displacement hypothesis."
    ),
    "currency_in_circulation.parquet": (
        "Raw RBI DBIE data: quarterly currency in circulation in lakh crore and trillion INR "
        "(Q1 2019 - Q2 2025, 26 rows). Physical cash stock in the economy."
    ),
    "app_market_share.parquet": (
        "Cleaned NPCI data: monthly per-app UPI market share with top-2 flag and parent company "
        "mapping (Mar 2023 - Jun 2025, 91 rows). Core table for market concentration analysis."
    ),
    "npci_monthly_volumes.parquet": (
        "Cleaned NPCI monthly volumes: adds Indian fiscal year/quarter, MoM and YoY growth, "
        "and average transaction value (Jan 2022 - Jun 2025, 42 rows)."
    ),
    "phonepe_agg_transactions.parquet": (
        "Cleaned PhonePe country-level transactions: standardized snake_case categories, "
        "P2M flag, average transaction value, quarter labels (2018-2024, 140 rows)."
    ),
    "phonepe_insurance.parquet": (
        "Cleaned PhonePe insurance data: policies and premiums per quarter with standardized "
        "dates (2020-2024, 19 rows)."
    ),
    "phonepe_top_transactions.parquet": (
        "Cleaned PhonePe top-entity data: standardized entity names (title case) "
        "(2018-2024, 840 rows)."
    ),
    "rbi_atm_transactions.parquet": (
        "Cleaned RBI ATM data: quarterly withdrawal volumes with standardized dates "
        "(Q1 2019 - Q2 2025, 26 rows)."
    ),
    "rbi_currency_circulation.parquet": (
        "Cleaned RBI currency data: currency in circulation with quarter-over-quarter growth "
        "(Q1 2019 - Q2 2025, 26 rows)."
    ),
    "district_transactions.parquet": (
        "Cleaned district-quarter transactions: standardized state/district names, region "
        "classification, and derived average transaction value (Q1 2018 - Q4 2024, 20,604 rows). "
        "The most granular table in the dataset."
    ),
    "state_transactions.parquet": (
        "State-quarter aggregates derived from district data: transaction count/value, "
        "number of districts, average transaction value (2018-2024, 1,008 rows)."
    ),
    "phonepe_device_brands.parquet": (
        "Cleaned PhonePe device-brand market share among UPI users (2018-2022, 187 rows). "
        "PhonePe stopped publishing device data after 2022."
    ),
    "phonepe_user_aggregates.parquet": (
        "Cleaned PhonePe user data: cumulative registered users and quarterly app opens "
        "(2018-2024, 28 rows)."
    ),
    "arima_forecast.parquet": (
        "ARIMA(1,1,1) 12-month forecast of monthly UPI volume with 95% confidence bounds "
        "(Jul 2025 - Jun 2026, 12 rows)."
    ),
    "cash_displacement_analysis.parquet": (
        "Analytics output: monthly digital-to-cash ratio, displacement velocity, moving "
        "averages, and trend classification (Mar 2022 - Jun 2025, 34 rows)."
    ),
    "dim_app.parquet": (
        "Star-schema dimension: 7 UPI apps with parent company, launch year, and major-player flag."
    ),
    "dim_category.parquet": (
        "Star-schema dimension: 5 transaction categories with P2P/P2M flags."
    ),
    "dim_date.parquet": (
        "Star-schema dimension: daily date spine 2017-2026 with calendar and Indian fiscal "
        "year/quarter, festival flags, and holiday names (3,652 rows)."
    ),
    "dim_geography.parquet": (
        "Star-schema dimension: state/district mapping with region classification and "
        "metro flag (852 rows)."
    ),
    "district_clusters.parquet": (
        "Analytics output: every district classified into 4 adoption tiers via K-Means on "
        "log-scaled volume, value, and average transaction size (788 rows)."
    ),
    "fact_cash_displacement.parquet": (
        "Star-schema fact: monthly UPI value vs currency in circulation with digital-to-cash "
        "ratio (Mar 2022 - Jun 2025, 34 rows). Quarterly CIC is forward-filled to monthly."
    ),
    "fact_digital_divide.parquet": (
        "Star-schema fact: district-quarter records with national percentile rank and "
        "adoption tier (NTILE classification) (20,604 rows)."
    ),
    "fact_market_concentration.parquet": (
        "Star-schema fact: monthly HHI index, top-2 combined share, number of apps above 1%, "
        "concentration category, and equivalent firms (13 periods, Mar 2023 - Jun 2025)."
    ),
    "fact_upi_transactions.parquet": (
        "Star-schema fact: yearly category-level transaction totals with average transaction "
        "value (5 categories x 7 years x 4 quarters, 140 rows)."
    ),
    "forecast_combined.parquet": (
        "Analytics output: 42 actual monthly volumes plus 12 forecast months "
        "(Prophet + ARIMA ensemble) flagged by is_forecast (Jan 2022 - Jun 2026, 54 rows)."
    ),
    "hhi_analysis.parquet": (
        "Analytics output: monthly Herfindahl-Hirschman Index with interpretation, top-2 "
        "share, and equivalent firms (13 periods, Mar 2023 - Jun 2025)."
    ),
    "seasonal_factors.parquet": (
        "Analytics output: multiplicative monthly seasonality factors (average = 1.0; "
        "October = 1.042 peak, February = 0.930 trough). 12 rows."
    ),
    "state_analysis.parquet": (
        "Analytics output: per-state totals, distribution statistics across districts, "
        "intra-state Gini coefficient, and rank (36 states/UTs)."
    ),
    "underserved_districts.parquet": (
        "Analytics output: the 50 districts with the lowest total UPI transactions "
        "(candidates for financial inclusion programs)."
    ),
    "v_monthly_summary.parquet": (
        "Analytical view: monthly aggregated transaction summary with festival flags "
        "(2018-2024, 28 rows)."
    ),
    "v_state_rankings.parquet": (
        "Analytical view: annual state rankings with underserved-district percentage "
        "(36 states x 7 years, 252 rows)."
    ),
}

COLUMN_DESCRIPTIONS: dict[str, str] = {
    # --- common ---
    "year": "Calendar year.",
    "quarter": "Calendar quarter (1 = Jan-Mar, 2 = Apr-Jun, 3 = Jul-Sep, 4 = Oct-Dec).",
    "month": "Calendar month (1-12).",
    "date": "Reporting date: first day of the month (monthly data) or first day of the quarter (quarterly data).",
    "quarter_start_date": "First day of the calendar quarter.",
    "quarter_label": "Quarter label in the form 'Q1 2018'.",
    "date_key": "Surrogate date key in YYYYMMDD integer format (e.g., 20240101).",
    "full_date": "Full calendar date (daily spine, 2017-01-01 to 2026-12-31).",
    "month_name": "Full month name (e.g., January).",
    "source": "Origin of the data: phonepe_pulse, npci_official, or rbi_dbie.",
    "ingested_at": "Timestamp (UTC) when the pipeline ingested the record (provenance metadata).",
    "region": "Indian geographic region: North, South, East, West, Northeast, Central, or Other.",
    "fiscal_year": "Indian fiscal year (April-March), e.g., FY2024-25.",
    "fiscal_quarter": "Indian fiscal quarter (Q1 = Apr-Jun, Q2 = Jul-Sep, Q3 = Oct-Dec, Q4 = Jan-Mar).",
    "is_festival_month": "True if the month contains a major festival period (Oct, Nov, Dec, Jan, Mar).",
    "festival_name": "Festival/holiday in the month (e.g., Diwali, New Year); None if not a festival month.",
    # --- geography ---
    "state": "State/UT name as reported in the source (lowercase, hyphenated).",
    "state_clean": "Standardized state/UT name (title case, no hyphens).",
    "state_name": "Standardized state/UT name (title case, no hyphens).",
    "district": "District name as reported in the source (lowercase, hyphenated).",
    "district_clean": "Standardized district name (title case, trailing 'district' removed).",
    "district_name": "Standardized district name (title case, trailing 'district' removed).",
    "level": "Aggregation level of the record: states, districts, or pincodes.",
    "entity_name": "Name of the state, district, or pincode at the given level.",
    "entity_name_clean": "Standardized entity name (title case).",
    "geo_key": "Surrogate geography key.",
    "is_metro": "True if the district is a major metro area (Mumbai, Delhi, Bengaluru, etc.).",
    "num_districts": "Number of districts (in the state).",
    # --- transactions ---
    "transaction_count": "Number of UPI transactions.",
    "transaction_amount": "Total value of the transactions in INR.",
    "txn_count": "Number of UPI transactions.",
    "txn_amount_inr": "Total value of the transactions in INR.",
    "count": "Count of the metric (transactions or insurance policies, depending on the file).",
    "amount": "Monetary value in INR (transaction value or insurance premium, depending on the file).",
    "total_transactions": "Total UPI transactions.",
    "total_value": "Total transaction value in INR.",
    "total_txn": "Total UPI transactions.",
    "total_value_inr": "Total transaction value in INR.",
    "total_txn_count": "Total UPI transactions.",
    "total_txn_amount": "Total transaction value in INR.",
    "annual_transactions": "Total UPI transactions in the year.",
    "annual_value": "Total transaction value in INR for the year.",
    "avg_transaction_value": "Average transaction value in INR (transaction_amount / transaction_count).",
    "avg_txn_value": "Average transaction value in INR (total_value / total_txn).",
    "avg_transaction_value_inr": "Average transaction value in INR (value / volume).",
    "avg_txn_per_district": "Average transactions per district in the state.",
    "median_txn_per_district": "Median transactions per district in the state.",
    "min_district_txn": "Lowest district transaction total in the state.",
    "max_district_txn": "Highest district transaction total in the state.",
    "metric_type": "Metric type (TOTAL = all transaction types combined).",
    "category": "Transaction category (Recharge & bill payments, Peer-to-peer payments, Merchant payments, Financial Services, Others) or Insurance, depending on the file.",
    "category_clean": "Standardized snake_case category code (e.g., p2p_payments).",
    "category_code": "Snake_case category code (e.g., p2p_payments).",
    "category_name": "Human-readable transaction category name.",
    "category_key": "Surrogate category key.",
    "is_p2p": "True for peer-to-peer payments (person-to-person).",
    "is_p2m": "True for person-to-merchant payments.",
    "instrument_type": "Instrument type (TOTAL = all instruments combined).",
    "granularity": "Granularity of the record (country).",
    "type": "Record type (TOTAL).",
    "data_type": "Type of the source record (e.g., aggregated_insurance, top_transaction).",
    "pct_underserved_districts": "Percentage of the state's districts classified as underserved.",
    "state_rank": "Rank of the state by annual transactions (1 = highest).",
    # --- NPCI volumes ---
    "transaction_volume_billions": "Total UPI transactions in billions.",
    "transaction_value_lakh_crores": "Total UPI transaction value in lakh crore INR (1 lakh crore = 1 trillion INR).",
    "transaction_value_trillions_inr": "Total UPI transaction value in trillions of INR.",
    "mom_volume_growth": "Month-over-month volume growth (fraction; e.g., 0.05 = +5%; first month is null).",
    "yoy_volume_growth": "Year-over-year volume growth (fraction; first year/month is null).",
    "upi_volume_bn": "Total UPI transactions in billions (monthly).",
    "upi_value_lakh_cr": "Total UPI transaction value in lakh crore INR (monthly).",
    "volume_bn": "Monthly UPI transaction volume in billions.",
    "is_forecast": "True for forecasted months (Prophet + ARIMA ensemble), False for actuals.",
    "arima_forecast_bn": "ARIMA point forecast of monthly UPI volume in billions.",
    "arima_lower_bn": "95% confidence interval lower bound (billions).",
    "arima_upper_bn": "95% confidence interval upper bound (billions).",
    "seasonal_factor": "Multiplicative seasonal factor (average across all months = 1.0; above 1 = above-average month).",
    # --- market share / concentration ---
    "app_name": "UPI app name.",
    "app_name_clean": "Standardized UPI app name.",
    "app_key": "Surrogate app key.",
    "parent_company": "Parent company of the app (e.g., Walmart/PhonePe, Google/Alphabet).",
    "launch_year": "Year the app launched UPI (null for 'Others').",
    "is_major_player": "True for PhonePe, Google Pay, and Paytm.",
    "market_share_pct": "App market share as a percentage (0-100).",
    "market_share_decimal": "App market share as a decimal (0-1).",
    "is_top2": "True if the app is among the top 2 by market share.",
    "hhi": "Herfindahl-Hirschman Index (0 = competitive, 1 = monopoly).",
    "hhi_index": "Herfindahl-Hirschman Index (0 = competitive, 1 = monopoly).",
    "hhi_rounded": "HHI rounded to 4 decimal places.",
    "top2_combined_share": "Combined market share (%) of the top 2 apps.",
    "top2_share": "Combined market share (%) of the top 2 apps.",
    "num_apps_above_1pct": "Number of apps with market share above 1%.",
    "concentration_category": "DOJ-style classification: Competitive, Moderately Concentrated, or Highly Concentrated.",
    "equivalent_firms": "Number of equal-sized firms that would produce the same HHI (1 / HHI).",
    "interpretation": "Text interpretation of the HHI value (e.g., Highly Concentrated).",
    "period": "Reporting period in YYYY-MM format.",
    # --- cash displacement ---
    "cic_lakh_cr": "Currency in circulation in lakh crore INR.",
    "currency_in_circulation_lakh_cr": "Currency in circulation in lakh crore INR.",
    "currency_in_circulation_trillion_inr": "Currency in circulation in trillions of INR.",
    "qoq_growth": "Quarter-over-quarter growth of currency in circulation (fraction; first period is null).",
    "digital_to_cash_ratio": "UPI monthly value divided by currency in circulation.",
    "displacement_index": "Digital-to-cash ratio (same as digital_to_cash_ratio).",
    "displacement_velocity": "Month-over-month change in the digital-to-cash ratio.",
    "velocity_pct": "Month-over-month percentage change in the digital-to-cash ratio.",
    "velocity_3m_avg": "3-month moving average of the displacement velocity.",
    "ratio_3m_avg": "3-month moving average of the digital-to-cash ratio.",
    "upi_volume_growth_pct": "Month-over-month UPI volume growth in percent.",
    "trend": "Trend classification: Stable, Rising, or Declining.",
    "atm_transactions_millions": "ATM withdrawals in millions (quarterly).",
    # --- users / devices ---
    "registered_users": "Cumulative registered UPI users.",
    "app_opens": "Number of times the app was opened in the quarter.",
    "device_brand": "Phone manufacturer (e.g., Xiaomi, Samsung, Vivo).",
    "device_brand_clean": "Standardized phone manufacturer name.",
    "device_count": "Number of devices of this brand using UPI.",
    "device_percentage": "Share of devices of this brand (0-1).",
    # --- clustering / inequality ---
    "cluster": "K-Means cluster label (0-3).",
    "adoption_tier": "Adoption tier: Very Low, Low, Medium, or High Adoption.",
    "national_percentile": "National percentile rank of the district's transaction volume (0-100).",
    "intra_state_gini": "Gini coefficient of UPI adoption across districts within the state (0 = equal, 1 = highly unequal).",
    "rank": "State rank by total transactions (1 = highest).",
}

# parquet logical type -> Kaggle-supported type
DTYPE_TO_KAGGLE = {
    "int8": "integer",
    "int16": "integer",
    "int32": "integer",
    "int64": "integer",
    "uint8": "integer",
    "uint16": "integer",
    "uint32": "integer",
    "uint64": "integer",
    "float32": "decimal",
    "float64": "decimal",
    "bool": "boolean",
    "datetime64": "datetime",
    "object": "string",
    "string": "string",
}


def read_schema(con: duckdb.DuckDBPyConnection, path: Path) -> list[dict]:
    """Return field metadata (name, type, description) in physical column order."""
    fields = []
    df = con.execute(f"SELECT * FROM read_parquet('{path.as_posix()}')").df()
    for name, dtype in df.dtypes.items():
        dtype_str = str(dtype)
        kaggle_type = "string"
        for prefix, mapped in DTYPE_TO_KAGGLE.items():
            if dtype_str.startswith(prefix):
                kaggle_type = mapped
                break
        description = COLUMN_DESCRIPTIONS.get(name)
        if description is None:
            raise SystemExit(f"ERROR: no column description for '{name}' in {path.name}")
        fields.append({"name": name, "description": description, "type": kaggle_type})
    return fields


def load_about_markdown() -> str:
    """Dataset description: docs/kaggle_about.md without the leading H1 title."""
    text = ABOUT_FILE.read_text(encoding="utf-8").strip()
    lines = text.splitlines()
    if lines and lines[0].startswith("# "):
        lines = lines[1:]
    return "\n".join(lines).strip()


def main() -> None:
    if not ABOUT_FILE.exists():
        raise SystemExit(f"ERROR: {ABOUT_FILE} not found. Run the About-section authoring first.")
    if len(SUBTITLE) < 20 or len(SUBTITLE) > 80:
        raise SystemExit(f"ERROR: subtitle must be 20-80 chars, got {len(SUBTITLE)}: {SUBTITLE}")

    missing_files = [f for f in FILES if not (REPO_ROOT / FILES[f]).exists()]
    if missing_files:
        raise SystemExit(f"ERROR: missing local files:\n" + "\n".join(missing_files))

    missing_fdescs = [f for f in FILES if f not in FILE_DESCRIPTIONS]
    if missing_fdescs:
        raise SystemExit(f"ERROR: no file description for:\n" + "\n".join(missing_fdescs))

    resources = []
    con = duckdb.connect()
    for filename, rel_path in FILES.items():
        resources.append(
            {
                "path": filename,
                "description": FILE_DESCRIPTIONS[filename],
                "schema": {"fields": read_schema(con, REPO_ROOT / rel_path)},
            }
        )
    con.close()

    metadata = {
        "id": DATASET_ID,
        "id_no": DATASET_ID_NO,
        "title": TITLE,
        "subtitle": SUBTITLE,
        "description": load_about_markdown(),
        "licenses": [{"name": "other", "description": "CDLA-Permissive-2.0 (https://cdla.dev/permissive-2-0/); see dataset description for attribution."}],
        "keywords": KEYWORDS,
        "expectedUpdateFrequency": "monthly",
        "userSpecifiedSources": USER_SPECIFIED_SOURCES,
        "resources": resources,
    }

    # --- Manual Audit Checkpoint ---
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    for filename, rel_path in FILES.items():
        shutil.copy2(REPO_ROOT / rel_path, STAGING_DIR / filename)
    out_path = STAGING_DIR / "dataset-metadata.json"
    out_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    n_fields = sum(len(r["schema"]["fields"]) for r in resources)
    print(f"Staged {len(resources)} files ({n_fields} documented columns) -> {STAGING_DIR}")
    print(f"Description: {len(metadata['description'])} chars (from {ABOUT_FILE.name})")
    print(f"Subtitle ({len(SUBTITLE)} chars): {SUBTITLE}")
    print()

    sample = resources[0]
    print(f"Sample resource: {sample['path']}")
    print(json.dumps(sample["schema"], indent=2, ensure_ascii=False))
    print()
    print("Next step (after your review):")
    print("  pip install kaggle")
    print("  kaggle datasets version -p build/kaggle_upload -m \"Add per-file and column documentation\"")


if __name__ == "__main__":
    main()
