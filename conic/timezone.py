"""Brasília presentation; persistence and model calculations remain in UTC."""
from datetime import datetime
from zoneinfo import ZoneInfo
import pandas as pd

BRASILIA = ZoneInfo("America/Sao_Paulo")
DATE_FIELDS = {"created_at", "received_at", "collected_at", "updated_at", "observed_at",
               "train_end", "calibration_end", "test_start", "data_end", "training_data_end",
               "training_created_at", "monitoring_start", "first_collection", "last_collection"}


def local_iso(value):
    if value is None or pd.isna(value):
        return None
    timestamp = pd.Timestamp(value)
    if timestamp.tzinfo is None:
        timestamp = timestamp.tz_localize("UTC")
    return timestamp.tz_convert(BRASILIA).isoformat()


def local_frame(frame):
    result = frame.copy()
    for name in result.columns:
        if name in DATE_FIELDS:
            result[name] = result[name].map(local_iso)
    return result


def local_report(report):
    return {key: local_iso(value) if key in DATE_FIELDS else value
            for key, value in report.items()} | {"display_timezone": "America/Sao_Paulo"}


def plot_times(values):
    return pd.to_datetime(values, utc=True, format="mixed").dt.tz_convert(BRASILIA).dt.tz_localize(None)


def parse_local(value):
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=BRASILIA)
