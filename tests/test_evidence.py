import pandas as pd
from code.evidence import latest_reported_snapshot, ratio_metric, meets_limit, settlement_status

def test_snapshot_filters_future_before_selecting_latest():
    frame = pd.DataFrame([
        {"delivery_id":"d1","event":"purchase","reported_on":"2026-01-02","count":4},
        {"delivery_id":"d1","event":"purchase","reported_on":"2026-01-05","count":99},
    ])
    frame["reported_on"] = pd.to_datetime(frame["reported_on"])
    result = latest_reported_snapshot(frame, ["delivery_id","event"], pd.Timestamp("2026-01-03"))
    assert len(result) == 1
    assert result.iloc[0]["count"] == 4

def test_zero_denominator_is_not_zero_percent():
    assert ratio_metric(0, 0) == {"value": None, "status": "unavailable"}

def test_zero_numerator_with_positive_denominator_is_real_zero():
    assert ratio_metric(0, 20) == {"value": 0.0, "status": "available"}

def test_limit_operators():
    assert meets_limit(8, "<=", 8) is True
    assert meets_limit(8, ">=", 8) is True
    assert meets_limit(7, ">=", 8) is False

def test_future_settlement_is_pending():
    row = {"count": 5, "settles_on": pd.Timestamp("2026-01-05"), "measurement_definition":"Final"}
    assert settlement_status(row, pd.Timestamp("2026-01-04")) == "pending"
