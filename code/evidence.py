"""Evidence normalization helpers with explicit semantic precedence and contract-valid statuses."""
from __future__ import annotations

from typing import Any
import pandas as pd

VALID_STATUSES = frozenset({"confirmed", "pending", "unavailable", "partial_window", "projected"})

_PARTIAL_WINDOW_TERMS = (
    "final day is incomplete",
    "incomplete window",
    "is incomplete",
    "partial export",
    "partial window",
    "first six hours",
    "partial_window",
)
_PROJECTED_TERMS = ("projected", "forecast")
_NON_AUTHORITATIVE_TERMS = (
    "operational dashboard export",
    "rolling 14-day",
    "repeated household submissions",
    "pending model checks",
    "dashboard placeholder",
    "provisional",
    "planning attribution",
    *_PARTIAL_WINDOW_TERMS,
)
_PENDING_TERMS = (
    "still open",
    "pending",
    "provisional",
    "rolling",
    "operational dashboard export",
)
_AUTHORITATIVE_TERMS = (
    "signed seven-day reconciliation",
    "signed review",
    "signed return reconciliation",
    "final unique qualifying",
    "final attributed outcome",
    "reconciled unique",
)


def _snapshot_authority_tier(row: pd.Series) -> int:
    """Rank snapshot authority so signed reconciliations beat rolling/operational exports."""
    event = str(row.get("event") or "").lower()
    definition = str(row.get("measurement_definition") or "").lower()

    if event == "dashboard_display_count" or any(term in definition for term in _NON_AUTHORITATIVE_TERMS):
        return 0

    has_def = bool(definition.strip())
    value = row.get("numerator") if "numerator" in row.index else row.get("count")
    if has_def and (pd.isna(value) or "still open" in definition or "migration reconciliation pending" in definition):
        return 1

    if any(term in definition for term in _AUTHORITATIVE_TERMS):
        return 3

    return 2


def latest_reported_snapshot(
    frame: pd.DataFrame,
    keys: list[str],
    request_as_of: pd.Timestamp,
    reported_column: str = "reported_on",
    prefer_authoritative: bool = True,
) -> pd.DataFrame:
    """Choose the latest authoritative reported row per key after applying the cutoff.

    Non-authoritative rows (e.g., operational rolling exports, dashboard placeholders,
    partial exports, provisional counts) never override signed/reconciled snapshots.
    """
    if frame.empty:
        return frame.copy()

    eligible = frame.loc[
        frame[reported_column].notna() & (frame[reported_column] <= request_as_of)
    ].copy()
    if eligible.empty:
        return eligible

    if prefer_authoritative and ("measurement_definition" in eligible.columns or "event" in eligible.columns):
        eligible["_authority_tier"] = eligible.apply(_snapshot_authority_tier, axis=1)
        ordered = eligible.sort_values([*keys, "_authority_tier", reported_column])
        result = ordered.drop_duplicates(keys, keep="last").drop(columns=["_authority_tier"])
    else:
        ordered = eligible.sort_values([*keys, reported_column])
        result = ordered.drop_duplicates(keys, keep="last")

    return result.reset_index(drop=True)


def authoritative_outcome_snapshots(
    frame: pd.DataFrame,
    request_as_of: pd.Timestamp,
    keys: list[str] | None = None,
) -> pd.DataFrame:
    """Resolve outcome_reports snapshots per delivery/event/stage with semantic precedence."""
    resolved_keys = keys or ["delivery_id", "event", "stage"]
    return latest_reported_snapshot(
        frame,
        keys=resolved_keys,
        request_as_of=request_as_of,
        reported_column="reported_on",
        prefer_authoritative=True,
    )


def _normalize_ts(value: Any) -> pd.Timestamp | None:
    if value is None or pd.isna(value):
        return None
    return pd.Timestamp(value).normalize()


def settlement_status(row: dict[str, Any], request_as_of: pd.Timestamp) -> str:
    """Classify an outcome or secondary report row into one of the five output-contract statuses."""
    cutoff = pd.Timestamp(request_as_of).normalize()
    settles_on = _normalize_ts(row.get("settles_on"))
    definition = str(row.get("measurement_definition") or "").lower()

    is_secondary = "numerator" in row or "denominator" in row
    if is_secondary:
        denominator = row.get("denominator")
        if pd.isna(denominator) or float(denominator) <= 0:
            return "unavailable"
        value = row.get("numerator")
    else:
        value = row.get("count")

    # Negative/partial/projected checks must run before any positive keywords (e.g. "final day is incomplete").
    if any(term in definition for term in _PARTIAL_WINDOW_TERMS):
        return "partial_window"
    if any(term in definition for term in _PROJECTED_TERMS):
        return "projected"
    if str(row.get("event") or "").lower() == "dashboard_display_count" or "dashboard placeholder" in definition:
        return "unavailable"

    if pd.isna(value):
        if settles_on is None or settles_on > cutoff or "still open" in definition or "pending" in definition:
            return "pending"
        return "unavailable"

    if settles_on is not None and settles_on > cutoff:
        return "pending"

    if any(term in definition for term in _PENDING_TERMS):
        return "pending"

    return "confirmed"


def ratio_metric(
    numerator: Any,
    denominator: Any,
    *,
    settles_on: Any = None,
    request_as_of: pd.Timestamp | None = None,
    measurement_definition: str | None = None,
) -> dict[str, Any]:
    """Return a percentage and contract-valid status without conflating pending/unavailable with 0%."""
    if pd.isna(denominator) or float(denominator) <= 0:
        return {"value": None, "status": "unavailable"}

    has_settlement_meta = (
        settles_on is not None or request_as_of is not None or measurement_definition is not None
    )
    if has_settlement_meta:
        cutoff = pd.Timestamp(request_as_of).normalize() if request_as_of is not None else pd.Timestamp.max.normalize()
        status = settlement_status(
            {
                "numerator": numerator,
                "denominator": denominator,
                "settles_on": settles_on,
                "measurement_definition": measurement_definition,
            },
            cutoff,
        )
        if pd.isna(numerator) or status != "confirmed":
            val = None if pd.isna(numerator) else 100.0 * float(numerator) / float(denominator)
            return {"value": val, "status": status}

    if pd.isna(numerator):
        return {"value": None, "status": "unavailable"}

    return {"value": 100.0 * float(numerator) / float(denominator), "status": "confirmed"}


def meets_limit(value: float | None, operator: str, limit: float) -> bool | None:
    if value is None or pd.isna(value):
        return None
    if operator == "<=":
        return float(value) <= float(limit)
    if operator == ">=":
        return float(value) >= float(limit)
    raise ValueError(f"Unsupported secondary operator: {operator}")


def secondary_metric_result(
    row: dict[str, Any],
    request_as_of: pd.Timestamp,
    operator: str,
    limit_pct: float,
) -> dict[str, Any]:
    """Compute secondary ratio, contract status, and limit pass/fail for a secondary_reports row."""
    ratio = ratio_metric(
        row.get("numerator"),
        row.get("denominator"),
        settles_on=row.get("settles_on"),
        request_as_of=request_as_of,
        measurement_definition=row.get("measurement_definition"),
    )
    check_value = ratio["value"] if ratio["status"] == "confirmed" else None
    return {
        "value": ratio["value"],
        "status": ratio["status"],
        "operator": operator,
        "limit": float(limit_pct),
        "meets_limit": meets_limit(check_value, operator, limit_pct),
    }
