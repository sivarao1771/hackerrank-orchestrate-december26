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

from code.evidence import authoritative_outcome_snapshots, latest_reported_snapshot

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


def _optional_float(value: Any) -> float | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return float(value)


def _required_timestamp(value: Any, field_name: str) -> pd.Timestamp:
    if value is None or pd.isna(value) or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"Missing required date field '{field_name}'")
    try:
        ts = pd.Timestamp(value)
    except Exception as exc:
        raise ValueError(f"Malformed date in '{field_name}': {value!r}") from exc
    if pd.isna(ts):
        raise ValueError(f"Malformed date in '{field_name}': {value!r}")
    return ts.normalize()


@dataclass(frozen=True)
class RequestContext:
    case_id: str
    campaign_id: str
    question: str
    as_of: pd.Timestamp
    decision_deadline: pd.Timestamp
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: float | None
    incentive_cost_usd: float | None
    secondary_metric: str
    secondary_operator: str
    secondary_limit_pct: float

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "RequestContext":
        budget = _optional_float(row.get("budget_usd"))
        limit_pct = _optional_float(row.get("secondary_limit_pct"))
        if budget is None:
            raise ValueError(f"Missing budget_usd for {row.get('case_id')}")
        if limit_pct is None:
            raise ValueError(f"Missing secondary_limit_pct for {row.get('case_id')}")
        return cls(
            case_id=str(row["case_id"]),
            campaign_id=str(row["campaign_id"]),
            question=str(row.get("question") or ""),
            as_of=_required_timestamp(row.get("as_of"), "as_of"),
            decision_deadline=_required_timestamp(row.get("decision_deadline"), "decision_deadline"),
            budget_usd=budget,
            objective=str(row["objective"]),
            success_event=str(row["success_event"]),
            outcome_value_usd=_optional_float(row.get("outcome_value_usd")),
            incentive_cost_usd=_optional_float(row.get("incentive_cost_usd")),
            secondary_metric=str(row["secondary_metric"]),
            secondary_operator=str(row["secondary_operator"]),
            secondary_limit_pct=limit_pct,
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
        self._briefs_by_campaign = self._load_briefs()

    def _parse_date_series(self, series: pd.Series, source: str, column: str) -> pd.Series:
        non_empty = series.notna() & (series.astype(str).str.strip() != "")
        parsed = pd.to_datetime(series, errors="coerce").dt.normalize()
        bad_mask = non_empty & parsed.isna()
        if bad_mask.any():
            bad_values = series.loc[bad_mask].head(5).tolist()
            raise ValueError(f"Malformed non-null date values in {source}.{column}: {bad_values}")
        return parsed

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
                frame[column] = self._parse_date_series(frame[column], table, column)
        for csv_name, frame in (
            ("marketing_requests", self.requests),
            ("sample_marketing_requests", self.sample_requests),
        ):
            for column in ("as_of", "decision_deadline"):
                frame[column] = self._parse_date_series(frame[column], csv_name, column)

    def _load_briefs(self) -> dict[str, str]:
        briefs: dict[str, str] = {}
        for path in sorted(self.briefs_dir.glob("*.md")):
            content = path.read_text(encoding="utf-8")
            for line in content.splitlines():
                if "**Campaign ID**" in line and "`" in line:
                    parts = line.split("`")
                    if len(parts) >= 2 and parts[1]:
                        briefs[parts[1].strip()] = content
                        break
        return briefs

    def request_context(self, row: dict[str, Any]) -> RequestContext:
        return RequestContext.from_row(row)

    def campaign_brief(self, campaign_id: str) -> str:
        if campaign_id in self._briefs_by_campaign:
            return self._briefs_by_campaign[campaign_id]
        for path in sorted(self.briefs_dir.glob("*.md")):
            content = path.read_text(encoding="utf-8")
            if f"`{campaign_id}`" in content:
                self._briefs_by_campaign[campaign_id] = content
                return content
        raise KeyError(f"No campaign brief found for {campaign_id}")

    def ads_for(self, request: RequestContext, include_peer: bool = False) -> pd.DataFrame:
        ads = self.tables["ads"]
        mask = ads["campaign_id"].astype(str) == request.campaign_id
        if not include_peer:
            mask &= ads["ad_source"].astype(str) == "campaign"
        return ads.loc[mask].copy()

    def ad_metadata(self, ad_id: str) -> dict[str, Any]:
        ads = self.tables["ads"]
        match = ads.loc[ads["ad_id"].astype(str) == str(ad_id)]
        if match.empty:
            raise KeyError(f"No ad metadata found for {ad_id}")
        return match.iloc[0].to_dict()

    def scopes_for(self, request: RequestContext, eligible_only: bool = True) -> pd.DataFrame:
        """Return case_scopes for the request; defaults to eligible_only=True for allocation safety."""
        scopes = self.tables["case_scopes"]
        mask = scopes["case_id"].notna() & (scopes["case_id"].astype(str) == request.case_id)
        if eligible_only:
            mask &= scopes["eligible"].fillna(0).astype(int) == 1
        return scopes.loc[mask].copy()

    def deliveries_for(
        self,
        request: RequestContext,
        scope_ids: list[str] | None = None,
        eligible_only: bool = True,
        include_ad_metadata: bool = False,
    ) -> pd.DataFrame:
        deliveries = self.tables["delivery_report"]
        scopes = self.scopes_for(request, eligible_only=eligible_only)
        allowed = set(scopes["scope_id"].astype(str))
        if scope_ids is not None:
            allowed &= set(map(str, scope_ids))
        result = deliveries.loc[
            deliveries["scope_id"].astype(str).isin(allowed)
            & (deliveries["delivery_date"].notna())
            & (deliveries["delivery_date"] <= request.as_of)
        ].copy()
        if include_ad_metadata and not result.empty:
            ads = self.tables["ads"][["ad_id", "campaign_id", "ad_copy", "cta", "media_path", "ad_source", "brand"]]
            result = result.merge(ads, on="ad_id", how="left")
        return result

    def peer_deliveries_for(self, request: RequestContext) -> pd.DataFrame:
        """Return peer deliveries (case_scopes.case_id IS NULL) scoped to request.campaign_id and <= as_of."""
        scopes = self.tables["case_scopes"]
        peer_scopes = scopes.loc[scopes["case_id"].isna()].copy()
        ads = self.tables["ads"]
        peer_ads = ads.loc[
            (ads["campaign_id"].astype(str) == request.campaign_id)
            & (ads["ad_source"].astype(str) == "peer")
        ]
        deliveries = self.tables["delivery_report"]
        filtered = deliveries.loc[
            deliveries["scope_id"].isin(peer_scopes["scope_id"])
            & deliveries["ad_id"].isin(peer_ads["ad_id"])
            & deliveries["delivery_date"].notna()
            & (deliveries["delivery_date"] <= request.as_of)
        ].copy()
        if filtered.empty:
            return filtered
        filtered = filtered.merge(
            peer_ads[["ad_id", "campaign_id", "ad_copy", "cta", "media_path", "ad_source", "brand"]],
            on="ad_id",
            how="left",
        ).merge(
            peer_scopes.drop(columns=["case_id", "eligible", "max_spend_usd"]),
            on="scope_id",
            how="left",
        )
        return filtered

    def peer_outcomes_for(
        self,
        request: RequestContext,
        event: str | None = None,
        stage: str | None = None,
    ) -> pd.DataFrame:
        peer_delivs = self.peer_deliveries_for(request)
        if peer_delivs.empty:
            return self.tables["outcome_reports"].iloc[0:0].copy()
        reports = self.tables["outcome_reports"]
        mask = (
            reports["delivery_id"].isin(peer_delivs["delivery_id"])
            & reports["reported_on"].notna()
            & (reports["reported_on"] <= request.as_of)
        )
        if event is not None:
            mask &= reports["event"].astype(str) == event
        if stage is not None:
            mask &= reports["stage"].astype(str) == stage
        return reports.loc[mask].copy()

    def peer_authoritative_outcomes_for(self, request: RequestContext) -> pd.DataFrame:
        """Resolve authoritative peer outcome snapshots matching request.success_event or peer outcome stage."""
        filtered = self.peer_outcomes_for(request, event=request.success_event, stage="outcome")
        if filtered.empty:
            filtered = self.peer_outcomes_for(request, stage="outcome")
        return authoritative_outcome_snapshots(filtered, request.as_of)

    def peer_secondary_for(
        self,
        request: RequestContext,
        metric: str | None = None,
    ) -> pd.DataFrame:
        peer_delivs = self.peer_deliveries_for(request)
        if peer_delivs.empty:
            return self.tables["secondary_reports"].iloc[0:0].copy()
        reports = self.tables["secondary_reports"]
        mask = (
            reports["delivery_id"].isin(peer_delivs["delivery_id"])
            & reports["reported_on"].notna()
            & (reports["reported_on"] <= request.as_of)
        )
        if metric is not None:
            mask &= reports["metric"].astype(str) == metric
        return reports.loc[mask].copy()

    def peer_latest_secondary_for(self, request: RequestContext) -> pd.DataFrame:
        """Return latest cutoff-safe peer secondary snapshot matching request.secondary_metric or available metric."""
        filtered = self.peer_secondary_for(request, metric=request.secondary_metric)
        if filtered.empty:
            filtered = self.peer_secondary_for(request)
        return latest_reported_snapshot(
            filtered,
            keys=["delivery_id", "metric"],
            request_as_of=request.as_of,
            prefer_authoritative=False,
        )

    def audit_ineligible_deliveries_for(self, request: RequestContext) -> pd.DataFrame:
        """Explicit audit opt-out returning only deliveries in ineligible/null scopes (eligible != 1)."""
        all_delivs = self.deliveries_for(request, eligible_only=False, include_ad_metadata=True)
        if all_delivs.empty:
            return all_delivs
        scopes = self.scopes_for(request, eligible_only=False)[["scope_id", "eligible", "region", "audience"]]
        merged = all_delivs.merge(scopes, on="scope_id", how="left")
        return merged.loc[merged["eligible"].fillna(0).astype(int) != 1].copy()

    def audit_ineligible_outcomes_for(self, request: RequestContext) -> pd.DataFrame:
        """Explicit audit opt-out returning outcome reports for ineligible scopes."""
        inelig = self.audit_ineligible_deliveries_for(request)
        if inelig.empty:
            return self.tables["outcome_reports"].iloc[0:0].copy()
        return self.outcomes_for(
            request,
            delivery_ids=inelig["delivery_id"].astype(str).tolist(),
            eligible_only=False,
        )

    def limits_for(
        self,
        request: RequestContext,
        scope_ids: list[str] | None = None,
        eligible_only: bool = True,
        active_only: bool = False,
    ) -> pd.DataFrame:
        """Return limits both effective and reported by this request's cutoff."""
        limits = self.tables["ad_limits"]
        allowed = set(self.scopes_for(request, eligible_only=eligible_only)["scope_id"].astype(str))
        if scope_ids is not None:
            allowed &= set(map(str, scope_ids))
        result = limits.loc[
            limits["scope_id"].astype(str).isin(allowed)
            & limits["effective_on"].notna()
            & limits["reported_on"].notna()
            & (limits["effective_on"] <= request.as_of)
            & (limits["reported_on"] <= request.as_of)
        ].copy()
        result = result.sort_values(["scope_id", "ad_id", "effective_on", "reported_on"])
        if active_only and not result.empty:
            result = result.drop_duplicates(["scope_id", "ad_id"], keep="last")
        return result.reset_index(drop=True)

    def outcomes_for(
        self,
        request: RequestContext,
        delivery_ids: list[str] | None = None,
        event: str | None = None,
        stage: str | None = None,
        eligible_only: bool = True,
    ) -> pd.DataFrame:
        deliveries = self.deliveries_for(request, eligible_only=eligible_only)
        allowed = set(deliveries["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["outcome_reports"]
        mask = (
            reports["delivery_id"].astype(str).isin(allowed)
            & reports["reported_on"].notna()
            & (reports["reported_on"] <= request.as_of)
        )
        if event is not None:
            mask &= reports["event"].astype(str) == event
        if stage is not None:
            mask &= reports["stage"].astype(str) == stage
        return reports.loc[mask].copy()

    def authoritative_outcomes_for(
        self,
        request: RequestContext,
        delivery_ids: list[str] | None = None,
        eligible_only: bool = True,
    ) -> pd.DataFrame:
        """Return cutoff-safe authoritative outcome snapshots matching request.success_event."""
        filtered = self.outcomes_for(
            request,
            delivery_ids=delivery_ids,
            event=request.success_event,
            stage="outcome",
            eligible_only=eligible_only,
        )
        return authoritative_outcome_snapshots(filtered, request.as_of)

    def secondary_for(
        self,
        request: RequestContext,
        delivery_ids: list[str] | None = None,
        metric: str | None = None,
        eligible_only: bool = True,
    ) -> pd.DataFrame:
        deliveries = self.deliveries_for(request, eligible_only=eligible_only)
        allowed = set(deliveries["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["secondary_reports"]
        mask = (
            reports["delivery_id"].astype(str).isin(allowed)
            & reports["reported_on"].notna()
            & (reports["reported_on"] <= request.as_of)
        )
        if metric is not None:
            mask &= reports["metric"].astype(str) == metric
        return reports.loc[mask].copy()

    def latest_secondary_for(
        self,
        request: RequestContext,
        delivery_ids: list[str] | None = None,
        eligible_only: bool = True,
    ) -> pd.DataFrame:
        """Return latest cutoff-safe secondary snapshot per delivery matching request.secondary_metric."""
        filtered = self.secondary_for(
            request,
            delivery_ids=delivery_ids,
            metric=request.secondary_metric,
            eligible_only=eligible_only,
        )
        return latest_reported_snapshot(
            filtered,
            keys=["delivery_id", "metric"],
            request_as_of=request.as_of,
            prefer_authoritative=False,
        )

    def ab_tests_for(
        self,
        request: RequestContext,
        delivery_ids: list[str] | None = None,
        eligible_only: bool = True,
    ) -> pd.DataFrame:
        deliveries = self.deliveries_for(request, eligible_only=eligible_only)
        scopes = self.scopes_for(request, eligible_only=False)[["scope_id", "eligible", "region", "audience"]]
        deliv_meta = deliveries[["delivery_id", "scope_id", "ad_id", "delivery_date", "spend_usd"]].merge(
            scopes, on="scope_id", how="left"
        )
        allowed = set(deliv_meta["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["ab_tests"]
        filtered = reports.loc[
            reports["delivery_id"].astype(str).isin(allowed)
            & reports["reported_on"].notna()
            & (reports["reported_on"] <= request.as_of)
        ].copy()
        if filtered.empty:
            return filtered
        enriched = filtered.merge(deliv_meta, on="delivery_id", how="left")
        # Flag comparisons that span both eligible and ineligible scopes within the full case data.
        all_delivs = self.deliveries_for(request, eligible_only=False)[["delivery_id", "scope_id"]].merge(
            scopes[["scope_id", "eligible"]], on="scope_id", how="left"
        )
        all_ab = reports.loc[
            reports["delivery_id"].isin(all_delivs["delivery_id"])
            & reports["reported_on"].notna()
            & (reports["reported_on"] <= request.as_of)
        ].merge(all_delivs, on="delivery_id", how="left")
        mixed_comps = set(
            all_ab.groupby("comparison_id")["eligible"]
            .nunique(dropna=False)
            .loc[lambda s: s > 1]
            .index
        )
        enriched["has_ineligible_arm_delivery"] = enriched["comparison_id"].isin(mixed_comps)
        return enriched

    def video_segments_for(
        self,
        request: RequestContext,
        delivery_ids: list[str] | None = None,
        eligible_only: bool = True,
    ) -> pd.DataFrame:
        deliveries = self.deliveries_for(request, eligible_only=eligible_only)
        allowed = set(deliveries["delivery_id"].astype(str))
        if delivery_ids is not None:
            allowed &= set(map(str, delivery_ids))
        reports = self.tables["video_segment_metrics"]
        return reports.loc[
            reports["delivery_id"].astype(str).isin(allowed)
            & reports["reported_on"].notna()
            & (reports["reported_on"] <= request.as_of)
        ].copy()
