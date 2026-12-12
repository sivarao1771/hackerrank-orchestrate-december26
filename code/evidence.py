"""Evidence normalization helpers with explicit pending/confirmed semantics."""
from __future__ import annotations

from typing import Any
import pandas as pd

def latest_reported_snapshot(
    frame: pd.DataFrame,
    keys: list[str],
    request_as_of: pd.Timestamp,
    reported_column: str = "reported_on",
) -> pd.DataFrame:
    """Choose the latest reported row per key only after applying the cutoff.

    This does not decide whether a snapshot is semantically final. Callers must
    inspect measurement_definition and settlement state before treating a value
    as confirmed.
    """
    if frame.empty:
        return frame.copy()
    eligible = frame.loc[frame[reported_column].notna() & (frame[reported_column] <= request_as_of)].copy()
    if eligible.empty:
        return eligible
    return (
        eligible.sort_values([*keys, reported_column])
        .drop_duplicates(keys, keep="last")
        .reset_index(drop=True)
    )

def settlement_status(row: dict[str, Any], request_as_of: pd.Timestamp) -> str:
    count = row.get("count")
    settles_on = row.get("settles_on")
    definition = str(row.get("measurement_definition") or "").lower()
    if pd.isna(count):
        return "pending" if pd.isna(settles_on) or settles_on > request_as_of else "unavailable"
    if not pd.isna(settles_on) and settles_on > request_as_of:
        return "pending"
    if "still open" in definition or "pending" in definition or "provisional" in definition:
        return "pending"
    if any(term in definition for term in ("final", "signed review", "reconciled", "settled")):
        return "confirmed"
    return "available"

def ratio_metric(numerator: Any, denominator: Any) -> dict[str, Any]:
    """Return a percentage without conflating missing/zero denominators with 0%."""
    if pd.isna(numerator) or pd.isna(denominator):
        return {"value": None, "status": "unavailable"}
    n, d = float(numerator), float(denominator)
    if d <= 0:
        return {"value": None, "status": "unavailable"}
    return {"value": 100.0 * n / d, "status": "available"}

def meets_limit(value: float | None, operator: str, limit: float) -> bool | None:
    if value is None:
        return None
    if operator == "<=":
        return value <= limit
    if operator == ">=":
        return value >= limit
    raise ValueError(f"Unsupported secondary operator: {operator}")
