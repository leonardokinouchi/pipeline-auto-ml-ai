from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
import pandas as pd
import numpy as np

from conic.config import settings_for
from conic.mock import generate
from conic.pipeline import FEATURES, GENERAL, active_experiment, activate_model, features, score_pending, scores, train
from pathlib import Path
import joblib
from conic.storage import Store


@pytest.fixture
def store(tmp_path):
    result = Store(settings_for("test", tmp_path))
    result.initialize()
    result.insert_many(generate(1000, start=datetime(2026, 1, 1, tzinfo=timezone.utc), events=True))
    return result


def test_training_has_temporal_holdout_and_persisted_models(store):
    report = train(store, "sala-teste")
    assert len(report["results"]) == 3
    assert report["train_end"] < report["calibration_end"] < report["test_start"]
    assert report["sources"] == ["mock"]
    assert "event_label" not in FEATURES
    assert all(r["f1"] is not None for r in report["results"])
    assert active_experiment(store, "sala-teste")["id"] == report["id"]
    assert score_pending(store, "sala-teste") == 0


def test_live_scoring_deduplicates_and_versions(store):
    old = train(store, "sala-teste")
    start = store.measurements().collected_at.max().to_pydatetime() + timedelta(minutes=1)
    items = list(generate(10, start=start))
    store.insert_many(items)
    assert score_pending(store, "sala-teste") == 9
    assert score_pending(store, "sala-teste") == 0
    assert len(store.predictions("sala-teste")) == 9
    new = train(store, "sala-teste")
    assert new["id"] != old["id"]
    assert sum(e["active"] for e in store.experiments("sala-teste")) == 1
    assert store.predictions("sala-teste").empty


def test_features_do_not_cross_devices_or_large_gaps(store):
    start = datetime(2026, 1, 4, tzinfo=timezone.utc)
    other = [replace(m, device_id="other") for m in generate(5, start=start)]
    store.insert_many(other)
    frame = features(store.measurements())
    assert "other" not in frame.device_id.values
    gap = list(generate(5, start=start + timedelta(days=2)))
    store.insert_many(gap)
    assert features(store.measurements()).collected_at.max() < start


def test_insufficient_data_does_not_replace_active_model(store):
    report = train(store, "sala-teste")
    with pytest.raises(ValueError):
        train(store, "empty")
    assert active_experiment(store, "sala-teste")["id"] == report["id"]


def test_general_model_fallback_and_local_precedence(store):
    general = train(store, GENERAL)
    assert active_experiment(store, "sala-teste")["id"] == general["id"]
    local = train(store, "sala-teste")
    assert active_experiment(store, "sala-teste")["id"] == local["id"]


def test_without_labels_quality_metrics_remain_unknown(store):
    raw = store.measurements()
    store.label_period("sala-teste", raw.collected_at.min().to_pydatetime(), raw.collected_at.max().to_pydatetime(), None)
    report = train(store, "sala-teste")
    assert report["unlabelled_reference"]
    assert all(r["f1"] is None for r in report["results"])


def test_features_have_same_cadence_for_fast_and_slow_publishers(store):
    raw = store.measurements()
    faster = pd.concat([raw.assign(collected_at=raw.collected_at + pd.Timedelta(seconds=offset))
                        for offset in range(0, 60, 2)], ignore_index=True)
    slow = features(raw)
    fast = features(faster)
    assert slow.collected_at.tolist() == fast.collected_at.tolist()
    np.testing.assert_allclose(slow[FEATURES].to_numpy(), fast[FEATURES].to_numpy(), atol=1e-8)


def test_labelled_calibration_selects_model_without_using_test_labels(store):
    frame = store.measurements()
    with store.connection() as db:
        # Controlled events in the calibration period only.
        ids = frame.iloc[640:655].id.tolist()
        db.executemany("UPDATE measurements SET event_label=1, temperature_c=temperature_c+6, pressure_hpa=pressure_hpa-4 WHERE id=?", [(int(i),) for i in ids])
    first = train(store, "sala-teste")
    assert all(r["validation_f1"] is not None for r in first["results"])
    best = max(first["results"], key=lambda r:r["validation_f1"])
    assert first["selected_model"] == best["model"]
    holdout = frame.iloc[850:]
    store.label_period("sala-teste", holdout.collected_at.min().to_pydatetime(), holdout.collected_at.max().to_pydatetime(), 0)
    second = train(store, "sala-teste")
    assert first["selected_model"] == second["selected_model"]
    assert [r["validation_f1"] for r in first["results"]] == [r["validation_f1"] for r in second["results"]]


def test_manual_activation_preserves_training_and_uses_chosen_model(store):
    report = train(store, "sala-teste")
    original = active_experiment(store, "sala-teste")
    artifact = Path(original["artifact_path"])
    original_bytes = artifact.read_bytes()
    activation = activate_model(store, report["id"], "Robust baseline")
    assert activation["id"] != report["id"]
    assert activation["training_experiment_id"] == report["id"]
    assert activation["results"] == report["results"]
    assert artifact.read_bytes() == original_bytes
    assert active_experiment(store, "sala-teste")["report"]["selected_model"] == "Robust baseline"
    assert score_pending(store, "sala-teste") == 0
    start = pd.Timestamp(activation["data_end"]).to_pydatetime() + timedelta(minutes=1)
    store.insert_many(generate(12, start=start))
    assert score_pending(store, "sala-teste") > 0
    prediction = store.predictions("sala-teste")
    assert prediction.experiment_id.eq(activation["id"]).all()
    calculated = features(store.measurements())
    calculated = calculated[calculated.id.isin(prediction.measurement_id)]
    model = joblib.load(artifact)["models"]["Robust baseline"]
    expected = dict(zip(calculated.id.astype(int), scores(model, calculated[FEATURES].to_numpy())))
    np.testing.assert_allclose(prediction.score, [expected[mid] for mid in prediction.measurement_id])
    assert score_pending(store, "sala-teste") == 0


def test_invalid_manual_choice_keeps_active_model_and_repeated_choice_is_noop(store):
    report = train(store, "sala-teste")
    with pytest.raises(ValueError):
        activate_model(store, report["id"], "unknown")
    with pytest.raises(ValueError):
        activate_model(store, "missing", "Isolation Forest")
    assert active_experiment(store, "sala-teste")["id"] == report["id"]
    same = activate_model(store, report["id"], report["selected_model"])
    assert same["id"] == report["id"]
    assert len(store.experiments()) == 1
