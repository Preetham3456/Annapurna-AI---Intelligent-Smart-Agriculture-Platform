import unittest

import pandas as pd

from scripts.fetch_crop_yield_data import clean_frame


def row(**overrides):
    value = {
        "state_name": "Karnataka", "state_code": "29",
        "district_name": "Mysuru", "district_code": "527",
        "year": "2018-19", "crop_name": "Rice", "crop_code": "1",
        "crop_type": "Cereal", "season": "Kharif", "area": 10,
        "area_unit": "Hectare", "production": 25,
        "production_unit": "Tonnes", "yield": 2.5, "yield_unit": "Tonnes/Hectare",
    }
    value.update(overrides)
    return value


class CropDataCleaningTests(unittest.TestCase):
    def test_tonnes_to_kg_per_hectare_and_south_india_filter(self):
        panel, counts = clean_frame(pd.DataFrame([row(), row(state_name="Punjab")]))
        self.assertEqual(len(panel), 1)
        self.assertEqual(panel.iloc[0]["yield_kg_per_ha"], 2500)
        self.assertEqual(counts["excluded_outside_south_india"], 1)

    def test_documented_bale_units_are_normalized_and_unknown_units_excluded(self):
        panel, counts = clean_frame(pd.DataFrame([
            row(crop_name="Cotton(lint)", crop_code="2", area=10,
                production=100, production_unit="Bales"),
            row(crop_name="Coconut", crop_code="3", area=10,
                production=100000, production_unit="Nuts"),
        ]))
        self.assertEqual(len(panel), 1)
        self.assertEqual(panel.iloc[0]["yield_kg_per_ha"], 1700)
        self.assertEqual(counts["excluded_unsupported_units"], 1)

    def test_total_season_invalid_rows_and_conflicting_duplicates_are_removed(self):
        panel, counts = clean_frame(pd.DataFrame([
            row(), row(production=30), row(season="Total", crop_code="4"),
            row(area=0, crop_code="5"),
            row(production=0, crop_code="6"),
        ]))
        self.assertTrue(panel.empty)
        self.assertEqual(counts["excluded_conflicting_duplicate_keys"], 2)
        self.assertEqual(counts["excluded_aggregate_season"], 1)
        self.assertEqual(counts["excluded_invalid_or_missing"], 2)

    def test_crop_code_is_part_of_identity_and_missing_codes_are_rejected(self):
        panel, counts = clean_frame(pd.DataFrame([
            row(crop_name="Green gram", crop_code="10"),
            row(crop_name="Greengram", crop_code="11"),
            row(crop_code=""),
        ]))
        self.assertEqual(len(panel), 2)
        self.assertEqual(counts["excluded_invalid_or_missing"], 1)


if __name__ == "__main__":
    unittest.main()
