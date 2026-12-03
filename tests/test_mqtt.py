import json
from datetime import datetime, timezone

import pytest

from conic.mock import generate
from conic.mqtt_service import decode, encode, topic_for, mock_event


@pytest.fixture
def payload():
    return json.loads(encode(next(generate(1, start=datetime.now(timezone.utc)))))


def test_roundtrip(payload):
    measurement = decode(json.dumps(payload), "test")
    assert measurement.source == "mock"
    assert measurement.event_label == 0
    assert topic_for("test") != topic_for("production")


@pytest.mark.parametrize("change", [
    {"temperature_c": "24"}, {"temperature_c": float("nan")},
    {"pressure_hpa": -1}, {"sequence": True}, {"sequence": -1},
    {"collected_at": "2026-01-01T00:00:00"}, {"source": "sensor"},
    {"event_label": 8}, {"collected_at": "2099-01-01T00:00:00Z"},
])
def test_invalid_messages(payload, change):
    with pytest.raises(ValueError):
        decode(json.dumps(payload | change), "test")


def test_production_rejects_mock(payload):
    with pytest.raises(ValueError):
        decode(json.dumps(payload), "production")
    assert decode(json.dumps(payload | {"source":"sensor"}), "production").source == "sensor"


def test_mock_events_have_time_based_duration_and_recovery():
    assert not mock_event(359, "mixed")
    assert mock_event(360, "mixed")
    assert mock_event(449, "mixed")
    assert not mock_event(450, "mixed")
    assert not mock_event(900, "mixed")
    assert mock_event(1260, "mixed")
    assert not mock_event(360, "normal")
    assert mock_event(0, "anomaly")
    with pytest.raises(ValueError):
        mock_event(0, "unknown")
