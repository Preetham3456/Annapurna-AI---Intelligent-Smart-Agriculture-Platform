"""Tests for evidence-gated crop screening and comparable-crop ranking."""

import unittest

from backend.crop_suitability import CropEvidenceUnavailable, recommend_crops


class CropSuitabilityTests(unittest.TestCase):
    def setUp(self):
        self.inputs = {
            "N": 80, "P": 25, "K": 40, "ph": 6.5,
            "temperature": 27, "humidity": 75, "rainfall": 500,
            "npk_units_json": '{"K":"kg/ha","N":"kg/ha","P":"kg/ha"}',
            "lat": 17.0, "lon": 82.0,
        }

    def recommend(self, water="canal", rainfall=500, outcomes=None, scans=None):
        return recommend_crops(
            state="Andhra Pradesh", district="East Godavari",
            inputs={**self.inputs, "rainfall": rainfall},
            planting_month=6, harvest_month=11, water_source=water,
            harvest_history=outcomes or [], soil_history=scans or [],
        )

    def test_yield_ranks_are_normalized_within_crop_not_compared_as_raw_kg(self):
        result = self.recommend(rainfall=2000)
        rows = result["recommendations"]
        self.assertTrue(rows)
        indices = [row["local_yield_vs_state_index"] for row in rows
                   if row["local_yield_vs_state_index"] is not None]
        self.assertEqual(indices, sorted(indices, reverse=True))
        self.assertTrue(all(row["history"]["years"] for row in rows))

    def test_rain_fed_screens_crops_with_unmet_reference_water_need(self):
        result = self.recommend(water="rain-fed", rainfall=500)
        self.assertNotIn("Rice", [row["label"] for row in result["recommendations"]])
        self.assertGreater(result["excluded_counts"]["water"], 0)

    def test_andhra_delta_screen_includes_rice_and_only_supported_field_crops(self):
        result = recommend_crops(
            state="Andhra Pradesh", district="East Godavari",
            inputs={**self.inputs, "rainfall": 500},
            planting_month=6, harvest_month=11, water_source="canal",
        )
        labels = [row["label"].casefold() for row in result["recommendations"]]
        self.assertIn("rice", labels)
        self.assertNotIn("coffee", labels)
        self.assertNotIn("tea", labels)

    def test_unsupported_state_returns_clear_evidence_error(self):
        with self.assertRaises(CropEvidenceUnavailable):
            recommend_crops(state="Punjab", district="Ludhiana", inputs=self.inputs,
                            planting_month=6, harvest_month=11, water_source="canal")

    def test_single_unmatched_harvest_cannot_personalize(self):
        scan = {"id": 10, "lat": 17.0, "lon": 82.0, "N": 80, "P": 25, "K": 40,
                "ph": 6.5, "npk_units_json": self.inputs["npk_units_json"],
                "temperature": 27, "crop_season_rainfall": 2000}
        outcome = {"crop": "Rice", "soil_scan_id": 10, "water_source": "canal",
                   "planting_month": 6, "harvest_month": 11,
                   "yield_quintals_per_acre": 60, "lat": 17.0, "lon": 82.0}
        result = self.recommend(rainfall=2000, outcomes=[outcome], scans=[scan])
        rice = next(row for row in result["recommendations"] if row["label"] == "Rice")
        self.assertEqual(rice["farmer_history"]["seasons_used"], 1)
        self.assertIn("not enough", rice["farmer_history"]["note"])


if __name__ == "__main__":
    unittest.main()
