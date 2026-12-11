"""Reproducible training and holdout evaluation for the crop classifier."""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, balanced_accuracy_score, confusion_matrix, f1_score
from sklearn.model_selection import train_test_split
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import StandardScaler

FEATURES = ["N", "P", "K", "ph", "temperature", "humidity", "rainfall"]
TARGET = "label"


def train_crop_classifier(dataset_path: str | Path):
    """Clean, stratify, evaluate once, then fit the serving model on all rows."""
    raw = pd.read_csv(dataset_path)
    required = FEATURES + [TARGET]
    missing = sorted(set(required) - set(raw.columns))
    if missing:
        raise ValueError(f"Crop dataset is missing columns: {', '.join(missing)}")

    frame = raw[required].copy()
    for column in FEATURES:
        frame[column] = pd.to_numeric(frame[column], errors="coerce")
    frame[TARGET] = frame[TARGET].astype("string").str.strip()
    frame = frame.dropna(subset=required)
    frame = frame[frame[TARGET] != ""]
    complete_count = len(frame)
    frame = frame.drop_duplicates()
    if frame.empty:
        raise ValueError("Crop dataset has no complete numeric records")
    if frame[TARGET].value_counts().min() < 2:
        raise ValueError("Each crop class needs at least two rows for a stratified holdout")

    X, y = frame[FEATURES], frame[TARGET].astype(str)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )
    evaluator = RandomForestClassifier(
        n_estimators=300, random_state=42, class_weight="balanced", n_jobs=-1
    ).fit(X_train, y_train)
    prediction = evaluator.predict(X_test)
    labels = [str(value) for value in evaluator.classes_]
    matrix = confusion_matrix(y_test, prediction, labels=evaluator.classes_).tolist()

    # A random forest will always return a class, even for a feature combination
    # unlike any example in this benchmark. Calibrate a simple support gate on
    # the training partition only; unsupported live inputs are withheld later.
    support_scaler = StandardScaler().fit(X_train)
    support_train = support_scaler.transform(X_train)
    support_nn = NearestNeighbors(n_neighbors=2).fit(support_train)
    train_neighbor_distances = support_nn.kneighbors(support_train)[0][:, 1]
    support_threshold = float(np.quantile(train_neighbor_distances, 0.99))
    test_neighbor_distances = support_nn.kneighbors(support_scaler.transform(X_test))[0][:, 0]
    supported_test = test_neighbor_distances <= support_threshold
    metrics_support_count = int(supported_test.sum())
    metrics = {
        "accuracy": round(float(accuracy_score(y_test, prediction)), 4),
        "balanced_accuracy": round(float(balanced_accuracy_score(y_test, prediction)), 4),
        "macro_f1": round(float(f1_score(y_test, prediction, average="macro")), 4),
        "test_size": int(len(y_test)),
        "train_size": int(len(y_train)),
        "classes": labels,
        "class_support": [int((y_test == label).sum()) for label in labels],
        "confusion_matrix": matrix,
        "split": "Stratified 80/20 holdout, random_state=42",
        "support_method": "Nearest training example in standardized feature space; 99th percentile leave-one-out training distance",
        "holdout_supported_count": metrics_support_count,
        "holdout_supported_fraction": round(float(supported_test.mean()), 4),
        "holdout_supported_accuracy": round(float(accuracy_score(y_test.to_numpy()[supported_test], prediction[supported_test])), 4) if metrics_support_count else None,
        "data_rows": int(len(frame)),
        "dropped_incomplete_rows": int(len(raw) - complete_count),
        "dropped_duplicate_rows": int(complete_count - len(frame)),
    }

    # Holdout metrics stay based on the untouched test partition. Refit the
    # deployed model on all clean rows only after those metrics are recorded.
    serving_model = RandomForestClassifier(
        n_estimators=300, random_state=42, class_weight="balanced", n_jobs=-1
    ).fit(X, y)
    serving_scaler = StandardScaler().fit(X)
    serving_points = serving_scaler.transform(X)
    serving_nn = NearestNeighbors(n_neighbors=2).fit(serving_points)
    serving_distances = serving_nn.kneighbors(serving_points)[0][:, 1]
    serving_model.annapurna_support_scaler = serving_scaler
    serving_model.annapurna_support_nn = serving_nn
    serving_model.annapurna_support_threshold = float(np.quantile(serving_distances, 0.99))
    return serving_model, metrics
