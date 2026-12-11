# Retired crop-label benchmark

The former `Crop_recommendation.csv` Kaggle file has been removed from the serving project. The owner reported Kaggle as its source, but the exact download/version was not recorded. The old local copy had 2,200 rows, eight columns (N, P, K, temperature, humidity, pH, rainfall and crop label), and 22 balanced labels.

It had no location, crop season, water access, farm outcome or yield target. Its random-split classification accuracy only measured agreement with that CSV and could not establish field-level Indian crop suitability. The app no longer uses the file, its model code, or its accuracy score. It was replaced by the APY historical yield reference and transparent agronomy screen described in [`docs/CROP_MODEL_ROADMAP.md`](../docs/CROP_MODEL_ROADMAP.md).
