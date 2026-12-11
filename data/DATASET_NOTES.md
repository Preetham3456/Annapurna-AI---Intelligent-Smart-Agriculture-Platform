# Crop recommendation dataset

- File: `Crop_recommendation.csv`
- Source reported by the project owner: Kaggle, Atharva Ingle's “Crop Recommendation Dataset” / “What crop to grow?”
- Kaggle source page: https://www.kaggle.com/atharvaingle/crop-recommendation-dataset
- The exact download/version was not recorded when the CSV was obtained; this is the most likely matching source, not a verified download receipt.
- Observed shape: 2,200 rows and 8 columns: N, P, K, temperature, humidity, pH, rainfall and label.
- Observed labels: 22 crop classes, 100 rows per class.
- Feature ranges and units follow the dataset schema: soil N/P/K in kg/ha, temperature in °C, humidity in %, pH, rainfall in mm; label is a crop name.
- Audit of this local copy: no missing cells and no exact duplicate rows. Training still coerces numeric columns, drops rows with missing/invalid required values and removes duplicate records so later dataset versions are handled safely.
- The dataset is a balanced recommendation benchmark. It does not include source location, date, farm outcomes or field trials, and should not be presented as representative of all Indian farms.
