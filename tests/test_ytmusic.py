import unittest

from ytmusic import classify_release


class ClassifyReleaseTests(unittest.TestCase):
    def test_missing_statistics_defaults_to_pending(self):
        result = classify_release(
            "Album",
            3,
            {"title": "Album", "id": 1, "albumType": "Album"},
        )

        self.assertEqual(result["lidarr_status"], "pending")
        self.assertEqual(result["lidarr_percent"], 0)


if __name__ == "__main__":
    unittest.main()