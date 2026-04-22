# FleetTracker

Fetches USNI News Fleet and Marine Tracker images into `images/YYYY-MM-DD.jpg`.

## Usage

```sh
python3 fetch_fleet_image.py
```

Download all images from the archive:

```sh
python3 fetch_fleet_image.py --all
```

Optional output directory:

```sh
python3 fetch_fleet_image.py --output-dir images
```

Existing files are skipped unless `--overwrite` is provided.

Some older USNI tracker uploads are PNG files. If Pillow is installed, the script
converts those to real JPEG bytes before saving them with the dated `.jpg` name.

The script uses the USNI Fleet Tracker category page:

https://news.usni.org/category/fleet-tracker

It downloads the newest tracker image and names it from the post date, for example
`images/2026-04-20.jpg`.

## Tests

```sh
python3 -m unittest
```

## Location Extraction

Extract approximate fleet marker coordinates from an already-downloaded image:

```sh
python3 extract_fleet_locations.py --image images/2026-04-20.jpg
```

This writes `locations/2026-04-20.json` in the form:

```json
{
  "Boxer ARG": [8.7013, 154.9121]
}
```

Process every local image without downloading anything:

```sh
python3 extract_fleet_locations.py --all
```

The extractor uses local OCR via `tesseract` and derives approximate coordinates
from the yellow map markers. The coordinates should be treated as map-derived
estimates, not authoritative source geodata.

Merge the dated location files into a single per-fleet history:

```sh
python3 merge_fleet_locations.py
```

This writes `fleet_locations.json` in the form:

```json
{
  "Boxer ARG": [
    {"date": "2026-04-20", "loc": [8.7013, 154.9121]}
  ]
}
```
