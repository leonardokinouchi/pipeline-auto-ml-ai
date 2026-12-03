"""Temporal anomaly experiments. Test labels never choose the active model."""
import hashlib
import json
import time
import uuid
import shutil
from pathlib import Path
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import IsolationForest
from sklearn.metrics import precision_score, recall_score, f1_score
from sklearn.neighbors import LocalOutlierFactor
from sklearn.preprocessing import RobustScaler

FEATURES = ["temperature_c", "pressure_hpa", "temperature_rate", "pressure_rate",
            "temperature_deviation", "pressure_deviation"]
GENERAL = "__all__"


def minute_windows(group):
    """Aggregate observed stretches without allocating months of empty bins."""
    last_time = group.collected_at.max()
    windows = []
    stretches = group.collected_at.diff().dt.total_seconds().gt(300).cumsum()
    for _, block in group.groupby(stretches, sort=False):
        block = block.assign(observed_at=block.collected_at)
        window = block.set_index("collected_at").resample("60s").agg({
            "id":"last", "device_id":"last", "location_id":"last",
            "temperature_c":"mean", "pressure_hpa":"mean", "source":"last",
            "observed_at":"last",
            "event_label": lambda s: s.max() if s.notna().all() and len(s) else np.nan,
        }).dropna(subset=["id"]).reset_index()
        windows.append(window)
    result = pd.concat(windows, ignore_index=True)
    result = result[result.collected_at + pd.Timedelta(seconds=60) <= last_time].copy()
    result["collected_at"] = result.collected_at + pd.Timedelta(seconds=60)
    return result


def features(frame):
    chunks = []
    if frame.empty:
        return frame.copy()
    for _, group in frame.groupby(["device_id", "location_id"], sort=False):
        group = group.sort_values(["collected_at", "id"]).copy()
        # Same one-minute cadence for historical training and live MQTT (which can
        # arrive every two/ten seconds). Never score an unfinished minute.
        group = minute_windows(group)
        if group.empty:
            continue
        elapsed = group.collected_at.diff().dt.total_seconds()
        segment = ((elapsed > 300) | (elapsed <= 0)).cumsum()
        for _, part in group.groupby(segment, sort=False):
            part = part.copy()
            minutes = part.collected_at.diff().dt.total_seconds() / 60
            for name, short in [("temperature_c", "temperature"), ("pressure_hpa", "pressure")]:
                part[f"{short}_rate"] = part[name].diff() / minutes
                part[f"{short}_deviation"] = part[name] - part[name].shift(1).rolling(5, min_periods=5).mean()
            chunks.append(part)
    if not chunks:
        return pd.DataFrame(columns=list(frame.columns) + [n for n in FEATURES if n not in frame.columns])
    result = pd.concat(chunks).replace([np.inf, -np.inf], np.nan)
    return result.dropna(subset=FEATURES).sort_values(["collected_at", "id"]).reset_index(drop=True)


def scores(model, values):
    scaled = model["scaler"].transform(values)
    if model["name"] == "Robust baseline":
        return np.abs(scaled).max(axis=1)
    return -model["estimator"].score_samples(scaled)


def evaluate(frame, predicted):
    known = frame.event_label.notna().to_numpy()
    labelled = frame.loc[known]
    metrics = {"labelled_samples": int(known.sum()), "alert_rate": float(np.mean(predicted))}
    if not known.any() or labelled.event_label.nunique() < 2:
        return metrics | {"precision": None, "recall": None, "f1": None,
                          "false_alarms_per_hour": None, "mean_detection_seconds": None,
                          "detected_events": None, "total_events": None}
    y = labelled.event_label.astype(int).to_numpy()
    p = predicted[known]
    duration = 0.0
    delays = []
    total_events = 0
    annotated = frame.copy()
    annotated["prediction"] = predicted
    for _, group in annotated.groupby(["device_id", "location_id"]):
        group = group.sort_values("collected_at")
        gaps = group.collected_at.diff().dt.total_seconds()
        # Count only observed normal intervals, never disconnected periods.
        normal = group.event_label.eq(0) & group.event_label.shift(1).eq(0)
        duration += float(gaps.where(normal & gaps.between(0, 300), 0).sum()) / 3600
        event = group.event_label.eq(1)
        blocks = (event.ne(event.shift(1)) | gaps.gt(300)).cumsum()
        for _, block in group[event].groupby(blocks[event]):
            total_events += 1
            detected = block[block.prediction]
            if not detected.empty:
                delays.append((detected.iloc[0].collected_at - block.iloc[0].collected_at).total_seconds())
    return metrics | {"precision": float(precision_score(y, p, zero_division=0)),
                      "recall": float(recall_score(y, p, zero_division=0)),
                      "f1": float(f1_score(y, p, zero_division=0)),
                      "false_alarms_per_hour": float(((y == 0) & p).sum()) / duration if duration else None,
                      "mean_detection_seconds": float(np.mean(delays)) if delays else None,
                      "detected_events": len(delays), "total_events": total_events}


def train(store, location_id, target_false_alarm_rate=0.02, seed=42):
    if not 0 < target_false_alarm_rate < 0.2:
        raise ValueError("Taxa de calibração deve estar entre 0 e 0.2")
    raw = store.measurements(None if location_id == GENERAL else location_id)
    frame = features(raw)
    if len(frame) < 150:
        raise ValueError("São necessárias pelo menos 150 medições válidas após as janelas de histórico")
    # Shared temporal cutoffs avoid equal timestamps crossing a split across devices.
    times = sorted(frame.collected_at.unique())
    if len(times) < 100:
        raise ValueError("São necessários pelo menos 100 instantes distintos de coleta")
    first, second = times[int(len(times) * .6)], times[int(len(times) * .8)]
    fit = frame[frame.collected_at < first]
    calibration = frame[(frame.collected_at >= first) & (frame.collected_at < second)]
    calibration_all = calibration.copy()
    holdout = frame[frame.collected_at >= second]
    fit = fit[fit.event_label.isna() | fit.event_label.eq(0)]
    calibration = calibration[calibration.event_label.isna() | calibration.event_label.eq(0)]
    if len(fit) < 60 or len(calibration) < 30 or len(holdout) < 20:
        raise ValueError("Dados insuficientes nos períodos de treino, calibração ou teste")
    scaler = RobustScaler().fit(fit[FEATURES].to_numpy())
    x = scaler.transform(fit[FEATURES].to_numpy())
    definitions = [
        ("Robust baseline", None),
        ("Isolation Forest", IsolationForest(n_estimators=150, random_state=seed, n_jobs=1)),
        ("Local Outlier Factor", LocalOutlierFactor(n_neighbors=min(20, len(fit)-1), novelty=True)),
    ]
    models, results = {}, []
    for name, estimator in definitions:
        started = time.perf_counter()
        if estimator is not None:
            estimator.fit(x)
        model = {"name": name, "scaler": scaler, "estimator": estimator}
        calibration_scores = scores(model, calibration[FEATURES].to_numpy())
        threshold = float(np.quantile(calibration_scores, 1-target_false_alarm_rate, method="higher"))
        model["threshold"] = threshold
        train_seconds = time.perf_counter() - started
        started = time.perf_counter()
        test_scores = scores(model, holdout[FEATURES].to_numpy())
        prediction_seconds = time.perf_counter() - started
        result = {"model": name, "threshold": threshold, "training_seconds": train_seconds,
                  "inference_ms_per_sample": prediction_seconds * 1000 / len(holdout),
                  "calibration_alert_rate": float((calibration_scores > threshold).mean()),
                  **evaluate(holdout, test_scores > threshold)}
        validation = evaluate(calibration_all, scores(model, calibration_all[FEATURES].to_numpy()) > threshold)
        result["validation_f1"] = validation["f1"]
        models[name] = model
        results.append(result)
    # Choice uses calibration only. Independent holdout is reported, never optimized.
    if all(r["validation_f1"] is not None for r in results):
        selected = max(results, key=lambda r: r["validation_f1"])["model"]
        selection_rule = "Maior F1 nos eventos rotulados da calibração. O teste independente não participa da seleção."
    else:
        selected = "Isolation Forest"
        selection_rule = "Sem eventos e condições habituais rotulados na calibração: Isolation Forest é o padrão, sem comprovação de ser o melhor. O teste não participa da seleção."
    experiment_id = uuid.uuid4().hex
    created = datetime.now(timezone.utc).isoformat()
    report = {"id": experiment_id, "location_id": location_id, "environment": store.settings.environment,
              "created_at": created, "selected_model": selected, "results": results,
              "selection_rule": selection_rule,
              "target_false_alarm_rate": target_false_alarm_rate, "seed": seed, "features": FEATURES,
              "aggregation_seconds": 60, "pipeline_version": "1.0.0",
              "sklearn_version": sklearn.__version__, "train_samples": len(fit),
              "calibration_samples": len(calibration), "test_samples": len(holdout),
              "train_end": str(fit.collected_at.max()), "calibration_end": str(calibration.collected_at.max()),
              "test_start": str(holdout.collected_at.min()), "data_end": str(raw.collected_at.max()),
              "data_sha256": hashlib.sha256(raw.to_csv(index=False).encode()).hexdigest(),
              "sources": sorted(raw.source.unique().tolist()),
              "unlabelled_reference": bool(fit.event_label.isna().any() or calibration.event_label.isna().any())}
    directory = store.settings.database_path.parent / "models"
    directory.mkdir(exist_ok=True)
    path = directory / f"{experiment_id}.joblib"
    bundle = {"report": report, "models": models}
    temporary = path.with_suffix(".tmp")
    joblib.dump(bundle, temporary)
    temporary.replace(path)
    snapshot = path.with_suffix(".csv")
    raw.to_csv(snapshot, index=False)
    path.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    with store.connection() as db:
        db.execute("UPDATE experiments SET active=0 WHERE location_id=?", (location_id,))
        db.execute("INSERT INTO experiments VALUES (?, ?, ?, ?, ?, 1)",
                   (experiment_id, location_id, created, json.dumps(report), str(path)))
    return report


def active_experiment(store, location_id):
    def compatible(e):
        return e["active"] and e["report"].get("pipeline_version") == "1.0.0" and e["report"].get("aggregation_seconds") == 60
    local = [e for e in store.experiments(location_id) if compatible(e)]
    general = [e for e in store.experiments(GENERAL) if compatible(e)]
    return (local or general or [None])[0]


def activate_model(store, experiment_id, model_name):
    """Create an immutable manual activation; never rewrite an evaluation."""
    experiments = {e["id"]: e for e in store.experiments()}
    if experiment_id not in experiments:
        raise ValueError("Experimento não encontrado nesta base")
    experiment = experiments[experiment_id]
    original = experiment["report"]
    if original.get("pipeline_version") != "1.0.0" or original.get("aggregation_seconds") != 60:
        raise ValueError("Experimento antigo incompatível; execute um novo treinamento")
    bundle = joblib.load(experiment["artifact_path"])
    if model_name not in bundle["models"]:
        raise ValueError("Modelo não pertence ao experimento escolhido")
    training_id = original.get("training_experiment_id", experiment_id)
    active = active_experiment(store, experiment["location_id"])
    if (active and active["location_id"] == experiment["location_id"]
            and active["report"].get("training_experiment_id", active["id"]) == training_id
            and active["report"]["selected_model"] == model_name):
        return active["report"]
    created = datetime.now(timezone.utc).isoformat()
    activation_id = uuid.uuid4().hex
    training_end = original.get("training_data_end", original["data_end"])
    monitoring_start = max(pd.Timestamp(training_end), pd.Timestamp(created)).isoformat()
    report = original | {
        "id": activation_id, "created_at": created, "selected_model": model_name,
        "activation_type": "manual", "training_experiment_id": training_id,
        "training_created_at": original.get("training_created_at", original["created_at"]),
        "training_data_end": training_end, "monitoring_start": monitoring_start,
        # Keep runtime cutoff compatible with already-running collectors.
        "data_end": monitoring_start,
        "selection_rule": "Escolha manual para monitoramento. As métricas originais foram preservadas; esta escolha não é uma seleção automática por calibração.",
    }
    directory = store.settings.database_path.parent / "models"
    path = directory / f"{activation_id}.joblib"
    temporary = path.with_suffix(".tmp")
    joblib.dump({"report": report, "models": bundle["models"]}, temporary)
    temporary.replace(path)
    source_snapshot = Path(experiment["artifact_path"]).with_suffix(".csv")
    if source_snapshot.exists():
        shutil.copy2(source_snapshot, path.with_suffix(".csv"))
    path.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    with store.connection() as db:
        db.execute("UPDATE experiments SET active=0 WHERE location_id=?", (experiment["location_id"],))
        db.execute("INSERT INTO experiments VALUES (?, ?, ?, ?, ?, 1)",
                   (activation_id, experiment["location_id"], created, json.dumps(report), str(path)))
    return report


def score_pending(store, location_id):
    experiment = active_experiment(store, location_id)
    if experiment is None:
        return 0
    report = experiment["report"]
    with store.connection() as db:
        devices = [r[0] for r in db.execute("SELECT DISTINCT device_id FROM measurements WHERE location_id=?", (location_id,))]
        watermarks = dict(db.execute("""SELECT m.device_id, MAX(m.collected_at) FROM predictions p
            JOIN measurements m ON m.id=p.measurement_id WHERE p.experiment_id=? AND m.location_id=? GROUP BY m.device_id""",
                                    (experiment["id"], location_id)))
    since = min((max(pd.Timestamp(watermarks.get(device, report["data_end"])), pd.Timestamp(report["data_end"]))
                 for device in devices), default=pd.Timestamp(report["data_end"])) - pd.Timedelta(minutes=10)
    frame = features(store.measurements(location_id, since=since.to_pydatetime()))
    if frame.empty:
        return 0
    # Do not call historical training/evaluation data live detections.
    frame = frame[frame.observed_at > pd.Timestamp(report["data_end"])]
    with store.connection() as db:
        existing = {r[0] for r in db.execute("SELECT measurement_id FROM predictions WHERE experiment_id=?", (experiment["id"],))}
    frame = frame[~frame.id.isin(existing)]
    if frame.empty:
        return 0
    bundle = joblib.load(experiment["artifact_path"])
    model = bundle["models"][report["selected_model"]]
    values = scores(model, frame[FEATURES].to_numpy())
    now = datetime.now(timezone.utc).isoformat()
    with store.connection() as db:
        db.executemany("INSERT OR IGNORE INTO predictions VALUES (?, ?, ?, ?, ?, ?)",
                       [(int(mid), experiment["id"], float(value), model["threshold"],
                         int(value > model["threshold"]), now) for mid, value in zip(frame.id, values)])
    return len(frame)
