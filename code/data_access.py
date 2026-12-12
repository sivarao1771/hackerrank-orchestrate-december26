"""Typed, request-scoped access to the challenge's CSV and SQLite evidence.

This module deliberately preserves all candidate snapshots. Snapshot selection is
request-specific and never happens before the as_of cutoff is applied.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

DB_TABLES = {
    "ab_tests": ("ab_tests.sqlite", "ab_tests"),
    "ad_limits": ("ad_limits.sqlite", "ad_limits"),
    "ads": ("ads.sqlite", "ads"),
    "case_scopes": ("case_scopes.sqlite", "case_scopes"),
    "delivery_report": ("delivery_report.sqlite", "delivery_report"),
    "outcome_reports": ("outcome_reports.sqlite", "outcome_reports"),
    "secondary_reports": ("secondary_reports.sqlite", "secondary_reports"),
    "video_segment_metrics": ("video_segment_metrics.sqlite", "video_segment_metrics"),
}

@dataclass(frozen=True)
class RequestContext:
    case_id: str
    campaign_id: str
    as_of: pd.Timestamp
    budget_usd: float
    objective: str
    success_event: str
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "RequestContext":
        return cls(
            case_id=str(row["case_id"]),
            campaign_id=str(row["campaign_id"]),
            as_of=pd.Timestamp(row["as_of"]).normalize(),
            budget_usd=float(row["budget_usd"]),
            objective=str(row["objective"]),
            success_event=str(row["success_event"]),
            secondary_metric=str(row["secondary_metric"]),
            secondary_operator=str(row["secondary_operator"]),
            secondary_limit_pct=float(row["secondary_limit_pct"]),
        )

class ChallengeData:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.dataset = self.root / "dataset"
        self.requests = pd.read_csv(self.dataset / "marketing_requests.csv")
        self.sample_requests = pd.read_csv(self.dataset / "sample_marketing_requests.csv")
        self.briefs_dir = self.dataset / "campaign_briefs"
        self.tables: dict[str, pd.DataFrame] = {}
        for logical_name, (filename, table_name) in DB_TABLES.items():
            db_path = self.dataset / filename
            if not db_path.is_file():
                raise FileNotFoundError(f"Required evidence database not found: {db_path}")
            with sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True) as conn:
                self.tables[logical_name] = pd.read_sql_query(
                    f'SELECT * FROM "{table_name}"', conn
                )
        self._normalize_dates()

    def _normalize_dates(self) -> None:
        date_columns = {
            "ad_limits": ["effective_on", "reported_on"],
            "delivery_report": ["delivery_date"],
            "outcome_reports": ["reported_on", "settles_on"],
            "secondary_reports": ["reported_on", "settles_on"],
            "ab_tests": ["reported_on"],
            "video_segment_metrics": ["reported_on"],
        }
        for table, columns in date_columns.items():
            frame = self.tables[table]
            for column in columns:
                frame[column] = pd.to_datetime(frame[column], errors="coerce").dt.normalize()
        self.requests["as_of"] = pd.to_datetime(self.requests["as_of"]).dt.normalize()
        self.sample_requests["as_of"] = pd.to_datetime(self.sample_requests["as_of"]).dt.normalize()

    def request_context(self, row: dict[str, Any]) -> RequestContext:
        return RequestContext.from_row(row)

    def campaign_brief(self, campaign_id: str) -> str:
        for path in self.briefs_dir.glob("*.md"):
            content = path.read_text(encoding="utf-8")
            if f"\`{campaign_id}\`" in content:
                return content
        raise KeyError(f"No campaign brief found for {campaign_id}")

    def scopes_for(self, request: RequestContext) -> pd.DataFrame:
        scopes = self.tables["case_scopes"]
        return scopes.loc[scopes["case_id"].astype(str) == request.case_id].copy()

    def deliveries_for(self, request: RequestContext, scope_ids: list[str] | None = None) -> pd.DataFrame:
        deliveries = self.tables["delivery_report"]
        scopes = self.scopes_for(request)
        allowed = set(scopes["scope_id"].astype(str))
        if scope_ids is not None:
            allowed &= set(map(str, scope_ids))
        result = deliveries.loc[
            deliveries["scope_id"].astype(str).isin(allowed)
            & (deliveries["delivery_date"] <= request.as_of)
        ].copy()
        return result

    def limits_for(self, request: RequestContext, scope_ids: list[str] | None = None) -> pd.DataFrame:
        """Return only limits both effective and reported by this request's cutoff."""
        limits = self.tables["ad_limits"]
        allowed = set(self.scopes_for(request)["scope_id"].astype(str))
        if scope_ids is not None:
            allowed &= set(map(str, scope_ids))
        result = limits.loc[
            limits["scope_id"].astype(str).isin(allowed)
            & (limits["effective_on"] <= request.as_of)
            & (limits["reported_on"] <= request.as_of)
        ].copy()
        return result.sort_values(["scope_id", "ad_id", "effective_on", "reported_on"])

    def outcomes_for(self, request: RequestContext, delivery_ids: list[str] | None = None) -> pd.DataFrame:
        deliveries = self.deliveries_for(request)
        allowed = set(deliveries["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["outcome_reports"]
        return reports.loc[
            reports["delivery_id"].astype(str).isin(allowed)
            & (reports["reported_on"] <= request.as_of)
        ].copy()

    def secondary_for(self, request: RequestContext, delivery_ids: list[str] | None = None) -> pd.DataFrame:
        deliveries = self.deliveries_for(request)
        allowed = set(deliveries["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["secondary_reports"]
        return reports.loc[
            reports["delivery_id"].astype(str).isin(allowed)
            & (reports["reported_on"] <= request.as_of)
        ].copy()

    def ab_tests_for(self, request: RequestContext, delivery_ids: list[str] | None = None) -> pd.DataFrame:
        deliveries = self.deliveries_for(request)
        allowed = set(deliveries["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["ab_tests"]
        return reports.loc[
            reports["delivery_id"].astype(str).isin(allowed)
            & (reports["reported_on"] <= request.as_of)
        ].copy()

    def video_segments_for(self, request: RequestContext, delivery_ids: list[str] | None = None) -> pd.DataFrame:
        deliveries = self.deliveries_for(request)
        allowed = set(deliveries["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["video_segment_metrics"]
        return reports.loc[
            reports["delivery_id"].astype(str).isin(allowed)
            & (reports["reported_on"] <= request.as_of)
        ].copy()
