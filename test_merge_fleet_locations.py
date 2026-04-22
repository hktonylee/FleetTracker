import json
import tempfile
import unittest
from pathlib import Path

from merge_fleet_locations import (
    FleetLocationMergeError,
    merge_locations,
    read_locations,
)


class FleetLocationMergeTest(unittest.TestCase):
    def test_merge_locations_groups_by_fleet_and_sorts_dates(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            first = tmp_path / "2026-04-20.json"
            second = tmp_path / "2026-04-21.json"
            first.write_text(
                json.dumps(
                    {
                        "Boxer ARG": [8.7013, 154.9121],
                        "Ford CSG": [25.6381, 37.0168],
                    }
                )
            )
            second.write_text(json.dumps({"Boxer ARG": [9.0, 155.0]}))

            merged = merge_locations([second, first])

        self.assertEqual(
            merged,
            {
                "Boxer ARG": [
                    {"date": "2026-04-20", "loc": [8.7013, 154.9121]},
                    {"date": "2026-04-21", "loc": [9.0, 155.0]},
                ],
                "Ford CSG": [
                    {"date": "2026-04-20", "loc": [25.6381, 37.0168]},
                ],
            },
        )

    def test_read_locations_rejects_invalid_coordinate_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "2026-04-20.json"
            path.write_text(json.dumps({"Boxer ARG": [8.7013]}))

            with self.assertRaises(FleetLocationMergeError):
                read_locations(path)

    def test_merge_locations_rejects_non_date_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "latest.json"
            path.write_text(json.dumps({"Boxer ARG": [8.7013, 154.9121]}))

            with self.assertRaises(FleetLocationMergeError):
                merge_locations([path])


if __name__ == "__main__":
    unittest.main()
