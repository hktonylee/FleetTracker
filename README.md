# FleetTracker

Fetches USNI News Fleet and Marine Tracker images into `images/YYYY-MM-DD.jpg`.
The latest downloaded tracker image is also exposed at `latest_fleet_image.png`.

![Latest Fleet Tracker image](latest_fleet_image.png)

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
