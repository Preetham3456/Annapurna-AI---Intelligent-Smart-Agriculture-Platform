# Crop model method

## Problem type

Multiclass classification: the target is one of 22 crop labels. A regression target such as yield is not supplied in the dataset, so the crop recommendation is not a regression task.

## Inputs

N, P, K, soil pH, temperature, humidity and planned-season rainfall. The deployed page requires measured NPK/pH and rainfall for the planned crop season. Temperature and humidity are calculated from the selected location's 10-year climate normals for the chosen planting months.

## Preparation and evaluation

1. Read the local Kaggle CSV and validate the required columns.
2. Coerce the seven predictors to numeric values; trim labels; drop incomplete/invalid rows and duplicate records. The current file has 2,200 rows, zero missing cells and zero duplicates, so no imputation is needed.
3. Split once with a stratified 80/20 holdout (`random_state=42`): 1,760 training rows and 440 test rows, preserving all 22 classes.
4. Fit a 300-tree Random Forest on the training partition; evaluate predictions on the untouched test partition.
5. Report accuracy, balanced accuracy, macro F1, per-class support and a 22 × 22 confusion matrix.
6. Refit the same Random Forest configuration on all clean rows for serving after holdout evaluation is complete.

## Benchmark results and limitations

On the fixed stratified holdout: accuracy 99.55%, balanced accuracy 99.55%, macro F1 99.55% (438/440 correct). Repeated stratified 5-fold cross-validation, three repeats, averages about 99.53% with 0.28 percentage-point standard deviation. This repeatability applies only to random partitions of this same file; the CSV has no farm, region, year, or source-group identifiers, so no independent-location or future-season split is possible.

The 300-tree Random Forest's vote share is shown as a **model score**, not a calibrated probability. On the fixed holdout, artificial Gaussian input noise at 2%, 5%, and 10% of each feature's training standard deviation reduced accuracy to approximately 99.3%, 98.9%, and 96.1%. These perturbations are a sensitivity check, not a measured field-device error model.

The serving API also withholds a recommendation if a standardized nearest-neighbor check finds the input combination farther from training examples than the training-set 99th-percentile reference distance. This only detects inputs unlike this benchmark. It cannot make the benchmark representative or certify a crop for a real farm.

**No available evidence confirms field-level crop accuracy.** The dataset has no recorded farm locations, planting outcomes, yields, or independent agronomist labels. Its 99.55% result is benchmark accuracy and must never be presented as real-world accuracy. To validate farm recommendations, collect independent field observations with location, season, measured soil/weather inputs, chosen crop, and outcome; split evaluation by farm/region and season, then compare against local agronomist decisions and simple agronomic baselines. Keep this classifier as experimental decision support until that external validation exists.

Reproduce the fixed-holdout baselines, repeated cross-validation, and artificial-noise sensitivity check with `python scripts/evaluate_crop_model.py`.
