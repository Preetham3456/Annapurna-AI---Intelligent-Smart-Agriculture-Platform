import unittest

import pandas as pd

from scripts.train_crop_recommender import _time_split_metrics


class CropModelEvaluationTests(unittest.TestCase):
    def test_holdout_uses_chronological_split_closest_to_seventy_percent_rows(self):
        rows = []
        for year in range(2010, 2020):
            rows.append({
                "crop_year": f"{year}-{year + 1}",
                "state_code": 28,
                "district_code": 501,
                "crop_code": "101",
                "season": "Kharif",
                "yield_kg_per_ha": 1000 + year - 2010,
            })

        metrics = _time_split_metrics(pd.DataFrame(rows))
        self.assertEqual(len(metrics["train_years"]), 7)
        self.assertEqual(metrics["test_years"], ["2017-2018", "2018-2019", "2019-2020"])
        self.assertEqual(metrics["train_rows"], 7)
        self.assertEqual(metrics["test_rows"], 3)
        self.assertEqual(metrics["district"]["coverage_rows"], 3)
        self.assertIn("chronological 70/30", metrics["method"])


if __name__ == "__main__":
    unittest.main()
