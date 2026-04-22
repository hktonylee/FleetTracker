import unittest

from PIL import Image, ImageDraw

from extract_fleet_locations import (
    Marker,
    OcrLine,
    associate_locations,
    detect_map_calibration,
    detect_map_bounds,
    detect_markers,
    normalize_label_text,
    pixel_to_lat_lon,
    select_best_labels,
)


class FleetLocationExtractionTest(unittest.TestCase):
    def test_pixel_to_lat_lon_uses_calibration(self):
        lat, lon = pixel_to_lat_lon(1023.4, 613.0)

        self.assertEqual(lat, 0.0)
        self.assertEqual(lon, 0.0)

    def test_detect_map_calibration_accounts_for_padding(self):
        image = Image.new("RGB", (2366, 1345), (255, 255, 255))
        draw = ImageDraw.Draw(image)
        draw.rectangle((12, 9, 2357, 1323), fill=(35, 74, 103))

        calibration = detect_map_calibration(image)

        self.assertAlmostEqual(calibration.pixels_per_degree, 6.386, places=3)
        self.assertAlmostEqual(calibration.prime_meridian_x, 1035.4, places=3)
        self.assertAlmostEqual(calibration.equator_y, 622.0, places=3)

    def test_detect_map_bounds_ignores_non_white_padding(self):
        image = Image.new("RGB", (2366, 1345), (183, 187, 199))
        draw = ImageDraw.Draw(image)
        draw.rectangle((12, 9, 2357, 1323), fill=(35, 74, 103))
        draw.rectangle((350, 180, 900, 500), fill=(35, 31, 32))
        draw.polygon([(1100, 600), (1109, 609), (1100, 618), (1091, 609)], fill=(230, 190, 45))

        bounds = detect_map_bounds(image)

        self.assertEqual(bounds, (12, 9, 2357, 1323))

    def test_detect_markers_finds_yellow_diamond(self):
        image = Image.new("RGB", (120, 120), (35, 74, 103))
        draw = ImageDraw.Draw(image)
        draw.polygon([(60, 51), (69, 60), (60, 69), (51, 60)], fill=(230, 190, 45))

        markers = detect_markers(image)

        self.assertEqual(len(markers), 1)
        self.assertAlmostEqual(markers[0].x, 60, delta=1)
        self.assertAlmostEqual(markers[0].y, 60, delta=1)

    def test_detect_markers_finds_older_large_yellow_diamond(self):
        image = Image.new("RGB", (140, 140), (35, 74, 103))
        draw = ImageDraw.Draw(image)
        draw.polygon([(70, 49), (91, 70), (70, 91), (49, 70)], fill=(230, 190, 45))

        markers = detect_markers(image)

        self.assertEqual(len(markers), 1)
        self.assertAlmostEqual(markers[0].x, 70, delta=1)
        self.assertAlmostEqual(markers[0].y, 70, delta=1)

    def test_normalize_label_text_repairs_common_ocr_errors(self):
        self.assertEqual(normalize_label_text("U55 Mimitz {CVM-6B}"), "USS Nimitz (CVN-68)")
        self.assertEqual(normalize_label_text("Iwe dima ARG"), "Iwo Jima ARG")
        self.assertEqual(normalize_label_text("Foard C3G"), "Ford CSG")
        self.assertEqual(normalize_label_text("Abraham Lincain CSG"), "Abraham Lincoln CSG")
        self.assertEqual(normalize_label_text("USS Essex (LHD-2"), "USS Essex (LHD-2)")
        self.assertEqual(normalize_label_text("ESSEX ARG"), "Essex ARG")
        self.assertEqual(normalize_label_text("Ronald F Reagan CSG ("), "Ronald Reagan CSG")

    def test_select_best_labels_removes_ocr_fragments(self):
        labels = select_best_labels(
            [
                "USS Theodore R",
                "USS Theodore Roosevelt (CVN-71)",
                "Iwo Jima ARG",
                "lwo ima ARG",
                "Wasp ESG",
                "George Washington CSG",
                "i ge Washington CSG",
            ]
        )

        self.assertEqual(
            labels,
            [
                "George Washington CSG",
                "Iwo Jima ARG",
                "USS Theodore Roosevelt (CVN-71)",
                "Wasp ESG",
            ],
        )

    def test_associate_locations_maps_label_to_nearest_marker(self):
        markers = [Marker(x=1023.4, y=613.0, width=16, height=16, area=150)]
        labels = [OcrLine(text="Boxer ARG", left=1000, top=575, right=1080, bottom=600)]

        locations = associate_locations(
            markers,
            labels,
            max_distance=100,
            pixels_per_degree=6.386,
            prime_meridian_x=1023.4,
            equator_y=613.0,
        )

        self.assertEqual(locations, {"Boxer ARG": [0.0, 0.0]})


if __name__ == "__main__":
    unittest.main()
