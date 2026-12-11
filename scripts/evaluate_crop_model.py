"""Compare multiclass baselines on the same stratified holdout as the app."""

from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, balanced_accuracy_score, f1_score
from sklearn.model_selection import RepeatedStratifiedKFold, cross_validate, train_test_split
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / "data" / "Crop_recommendation.csv"
FEATURES = ["N", "P", "K", "ph", "temperature", "humidity", "rainfall"]


def main():
    raw = pd.read_csv(CSV)
    frame = raw[FEATURES + ["label"]].copy()
    frame[FEATURES] = frame[FEATURES].apply(pd.to_numeric, errors="coerce")
    frame["label"] = frame["label"].astype("string").str.strip()
    frame = frame.dropna().drop_duplicates()
    X_train, X_test, y_train, y_test = train_test_split(
        frame[FEATURES], frame["label"], test_size=0.2, random_state=42,
        stratify=frame["label"],
    )
    candidates = [
        ("Most-frequent baseline", DummyClassifier(strategy="most_frequent")),
        ("Decision tree", DecisionTreeClassifier(random_state=42, class_weight="balanced")),
        ("KNN, k=5", make_pipeline(StandardScaler(), KNeighborsClassifier(n_neighbors=5))),
        ("SVM, RBF", make_pipeline(StandardScaler(), SVC(kernel="rbf", C=1.0))),
        ("Random Forest, 300 trees", RandomForestClassifier(
        n_estimators=300, random_state=42, class_weight="balanced", n_jobs=1
        )),
    ]
    print("model,accuracy,balanced_accuracy,macro_f1")
    for name, model in candidates:
        model.fit(X_train, y_train)
        predicted = model.predict(X_test)
        print(f"{name},{accuracy_score(y_test, predicted):.4f},"
              f"{balanced_accuracy_score(y_test, predicted):.4f},"
              f"{f1_score(y_test, predicted, average='macro'):.4f}")

    # Repeated CV measures variability across several random row splits. It is
    # still a benchmark-only estimate because the source has no farm/site IDs.
    forest = RandomForestClassifier(
        n_estimators=200, random_state=42, class_weight="balanced", n_jobs=1
    )
    cv = RepeatedStratifiedKFold(n_splits=5, n_repeats=3, random_state=42)
    scores = cross_validate(
        forest, frame[FEATURES], frame["label"], cv=cv,
        scoring={"accuracy": "accuracy", "balanced_accuracy": "balanced_accuracy", "macro_f1": "f1_macro"},
        n_jobs=1,
    )
    print("\nRepeated stratified 5-fold CV (3 repeats; benchmark only)")
    for metric in ("accuracy", "balanced_accuracy", "macro_f1"):
        values = scores[f"test_{metric}"]
        print(f"{metric}: {values.mean():.4f} ± {values.std():.4f}; "
              f"range {values.min():.4f}–{values.max():.4f}")

    # Small synthetic perturbations are a sensitivity check, not a field-noise
    # study; the scale is expressed as a fraction of each training feature SD.
    forest.fit(X_train, y_train)
    rng = np.random.default_rng(42)
    scales = X_train.std().to_numpy()
    print("\nArtificial Gaussian feature-noise sensitivity (fixed holdout)")
    for fraction in (0.02, 0.05, 0.10):
        perturbed = X_test.to_numpy() + rng.normal(
            0, fraction * scales, size=(len(X_test), len(FEATURES))
        )
        predicted = forest.predict(pd.DataFrame(perturbed, columns=FEATURES))
        print(f"{fraction:.0%} of feature SD: "
              f"accuracy {accuracy_score(y_test, predicted):.4f}")
    print(f"\nRows: {len(frame)}; classes: {frame['label'].nunique()}; "
          f"train: {len(X_train)}; test: {len(X_test)}")
    print(f"Raw missing cells: {int(raw.isna().sum().sum())}; "
          f"raw duplicate rows: {int(raw.duplicated().sum())}")


if __name__ == "__main__":
    main()
