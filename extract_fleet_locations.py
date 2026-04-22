#!/usr/bin/env python3
"""Extract approximate fleet marker locations from downloaded USNI tracker maps."""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from PIL import Image


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LABEL_RE = re.compile(r"\b(ARG|CSG|ESG|USS)\b", re.IGNORECASE)

# Calibrated against stable known marker neighborhoods on the USNI world map.
# The projection is close enough to equirectangular for marker-level extraction.
DEFAULT_PIXELS_PER_DEGREE = 6.386
DEFAULT_PRIME_MERIDIAN_X = 1023.4
DEFAULT_EQUATOR_Y = 613.0
REFERENCE_MAP_WIDTH = 2346
REFERENCE_MAP_HEIGHT = 1315


@dataclass(frozen=True)
class Marker:
    x: float
    y: float
    width: int
    height: int
    area: int


@dataclass(frozen=True)
class OcrLine:
    text: str
    left: float
    top: float
    right: float
    bottom: float

    @property
    def center(self) -> tuple[float, float]:
        return ((self.left + self.right) / 2, (self.top + self.bottom) / 2)


@dataclass(frozen=True)
class MapCalibration:
    pixels_per_degree: float
    prime_meridian_x: float
    equator_y: float


class LocationExtractionError(RuntimeError):
    """Raised when image location extraction fails."""


def detect_map_calibration(image: Image.Image) -> MapCalibration:
    left, top, right, bottom = detect_map_bounds(image)
    map_width = right - left + 1
    map_height = bottom - top + 1
    scale_x = map_width / REFERENCE_MAP_WIDTH
    scale_y = map_height / REFERENCE_MAP_HEIGHT

    return MapCalibration(
        pixels_per_degree=DEFAULT_PIXELS_PER_DEGREE * ((scale_x + scale_y) / 2),
        prime_meridian_x=left + (DEFAULT_PRIME_MERIDIAN_X * scale_x),
        equator_y=top + (DEFAULT_EQUATOR_Y * scale_y),
    )


def detect_map_bounds(image: Image.Image) -> tuple[int, int, int, int]:
    rgb = image.convert("RGB")
    width, height = rgb.size
    pixels = rgb.load()
    column_counts = [0] * width
    row_counts = [0] * height

    for y in range(height):
        row_count = 0
        for x in range(width):
            if is_map_pixel(pixels[x, y]):
                row_count += 1
                column_counts[x] += 1
        row_counts[y] = row_count

    min_column_pixels = max(5, int(height * 0.25))
    min_row_pixels = max(5, int(width * 0.25))
    map_columns = [x for x, count in enumerate(column_counts) if count >= min_column_pixels]
    map_rows = [y for y, count in enumerate(row_counts) if count >= min_row_pixels]

    if not map_columns or not map_rows:
        return (0, 0, width - 1, height - 1)
    return (min(map_columns), min(map_rows), max(map_columns), max(map_rows))


def is_map_pixel(pixel: tuple[int, int, int]) -> bool:
    red, green, blue = pixel
    return (
        is_ocean_pixel(red, green, blue)
        or is_land_pixel(red, green, blue)
        or is_yellow_pixel(red, green, blue)
    )


def is_ocean_pixel(red: int, green: int, blue: int) -> bool:
    return (
        20 <= red <= 65
        and 50 <= green <= 100
        and 75 <= blue <= 130
        and blue > green
        and green > red
    )


def is_land_pixel(red: int, green: int, blue: int) -> bool:
    return (
        18 <= red <= 60
        and 18 <= green <= 50
        and 18 <= blue <= 55
        and abs(red - green) <= 16
        and abs(green - blue) <= 20
    )


def is_yellow_pixel(red: int, green: int, blue: int) -> bool:
    return red > 150 and green > 110 and blue < 110


def detect_markers(image: Image.Image) -> list[Marker]:
    rgb = image.convert("RGB")
    width, height = rgb.size
    scan_height = int(height * 0.86)
    yellow_pixels: set[tuple[int, int]] = set()

    for y in range(scan_height):
        for x in range(width):
            red, green, blue = rgb.getpixel((x, y))
            if red > 180 and green > 135 and blue < 95:
                yellow_pixels.add((x, y))

    components = connected_components(yellow_pixels)
    markers: list[Marker] = []
    for component in components:
        xs = [point[0] for point in component]
        ys = [point[1] for point in component]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        box_width = max_x - min_x + 1
        box_height = max_y - min_y + 1
        area = len(component)
        aspect = box_width / box_height

        if is_marker_component(area, box_width, box_height, aspect):
            markers.append(
                Marker(
                    x=sum(xs) / area,
                    y=sum(ys) / area,
                    width=box_width,
                    height=box_height,
                    area=area,
                )
            )

    return sorted(markers, key=lambda marker: (marker.y, marker.x))


def is_marker_component(area: int, width: int, height: int, aspect: float) -> bool:
    if (
        80 <= area <= 260
        and 10 <= width <= 26
        and 10 <= height <= 26
        and 0.65 <= aspect <= 1.45
    ):
        return True

    # Older USNI tracker maps use larger filled diamonds.
    return (
        900 <= area <= 1050
        and 38 <= width <= 46
        and 38 <= height <= 46
        and 0.90 <= aspect <= 1.10
    )


def connected_components(points: set[tuple[int, int]]) -> list[list[tuple[int, int]]]:
    remaining = set(points)
    components: list[list[tuple[int, int]]] = []
    while remaining:
        start = remaining.pop()
        stack = [start]
        component = [start]
        while stack:
            x, y = stack.pop()
            for nx in (x - 1, x, x + 1):
                for ny in (y - 1, y, y + 1):
                    neighbor = (nx, ny)
                    if neighbor in remaining:
                        remaining.remove(neighbor)
                        stack.append(neighbor)
                        component.append(neighbor)
        components.append(component)
    return components


def extract_ocr_lines(image: Image.Image, tesseract_cmd: str) -> list[OcrLine]:
    lines = ocr_tsv_lines(image, tesseract_cmd, preprocess=False)
    lines.extend(ocr_tsv_lines(image, tesseract_cmd, preprocess=True))
    return dedupe_lines(lines)


def ocr_tsv_lines(
    image: Image.Image, tesseract_cmd: str, *, preprocess: bool
) -> list[OcrLine]:
    scale = 2 if preprocess else 1
    ocr_image = prepare_ocr_image(image) if preprocess else image

    with tempfile.NamedTemporaryFile(suffix=".png") as tmp:
        ocr_image.save(tmp.name)
        proc = subprocess.run(
            [tesseract_cmd, tmp.name, "stdout", "--psm", "11", "-l", "eng", "tsv"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )

    if proc.returncode != 0:
        raise LocationExtractionError(f"tesseract failed with exit code {proc.returncode}")

    rows = csv.DictReader(io.StringIO(proc.stdout), delimiter="\t")
    grouped: dict[tuple[str, str, str], list[dict[str, str]]] = {}
    for row in rows:
        text = row.get("text", "").strip()
        if not text:
            continue
        try:
            confidence = float(row.get("conf", "-1"))
        except ValueError:
            confidence = -1
        if confidence < 0:
            continue
        key = (row.get("block_num", ""), row.get("par_num", ""), row.get("line_num", ""))
        grouped.setdefault(key, []).append(row)

    lines: list[OcrLine] = []
    for words in grouped.values():
        words.sort(key=lambda row: int(row["left"]))
        text = normalize_label_text(" ".join(word["text"] for word in words))
        if not is_candidate_label(text):
            continue

        left = min(int(word["left"]) for word in words) / scale
        top = min(int(word["top"]) for word in words) / scale
        right = max(int(word["left"]) + int(word["width"]) for word in words) / scale
        bottom = max(int(word["top"]) + int(word["height"]) for word in words) / scale
        lines.append(OcrLine(text=text, left=left, top=top, right=right, bottom=bottom))

    return lines


def prepare_ocr_image(image: Image.Image) -> Image.Image:
    rgb = image.convert("RGB")
    width, height = rgb.size
    out = Image.new("L", (width, height), 255)
    pixels = out.load()

    for y in range(int(height * 0.86)):
        for x in range(width):
            red, green, blue = rgb.getpixel((x, y))
            if red > 145 and green > 115 and blue < 115 and red > green * 0.75:
                pixels[x, y] = 0

    return out.resize((width * 2, height * 2))


def normalize_label_text(text: str) -> str:
    replacements = {
        "{": "(",
        "}": ")",
        "[": "(",
        "]": ")",
        "U55": "USS",
        "WSS": "USS",
        "C3G": "CSG",
        "C96": "CSG",
        "C5G": "CSG",
        "C56": "CSG",
        "CVM": "CVN",
        "CYN": "CVN",
        "LHG": "LHD",
        "Foard": "Ford",
        "Iwe dima": "Iwo Jima",
        "Iwe Jima": "Iwo Jima",
        "lwe ima": "Iwo Jima",
        "lwo ima": "Iwo Jima",
        "IwoJima": "Iwo Jima",
        "Mimitz": "Nimitz",
        "Seorze": "George",
        "HAY,": "H.W.",
        "HAW.": "H.W.",
        "Lincain": "Lincoln",
        "Theadore": "Theodore",
        "Ronald F Reagan": "Ronald Reagan",
        "ESSEX": "Essex",
    }
    normalized = text.strip()
    for before, after in replacements.items():
        normalized = normalized.replace(before, after)
    normalized = re.sub(r"\s+", " ", normalized)
    normalized = re.sub(r"\(\s+", "(", normalized)
    normalized = re.sub(r"\s+\)", ")", normalized)
    normalized = normalized.replace("(CVN-7 1)", "(CVN-71)")
    normalized = normalized.replace("(LHD. 3)", "(LHD-3)")
    normalized = normalized.replace("(CVM-6B)", "(CVN-68)")
    normalized = normalized.replace("(CVN-6B)", "(CVN-68)")
    normalized = re.sub(r"(\((?:CVN|LHD|LHA)-\d+)$", r"\1)", normalized)
    normalized = re.sub(r"\s+\($", "", normalized)
    return normalized.strip(" .,_—-")


def is_candidate_label(text: str) -> bool:
    if not LABEL_RE.search(text):
        return False
    if "," in text and not text.upper().startswith("USS "):
        return False
    if text.upper().startswith("USS ") and "(" not in text:
        return False
    return len(text) >= 5


def dedupe_lines(lines: Iterable[OcrLine]) -> list[OcrLine]:
    unique: list[OcrLine] = []
    for line in lines:
        if any(similar_line(line, existing) for existing in unique):
            continue
        unique.append(line)
    return unique


def similar_line(a: OcrLine, b: OcrLine) -> bool:
    if a.text == b.text:
        ax, ay = a.center
        bx, by = b.center
        return math.hypot(ax - bx, ay - by) < 40
    return False


def associate_locations(
    markers: list[Marker],
    labels: list[OcrLine],
    *,
    max_distance: float,
    pixels_per_degree: float,
    prime_meridian_x: float,
    equator_y: float,
) -> dict[str, list[float]]:
    grouped: dict[tuple[float, float], list[str]] = {}
    for label in labels:
        marker = nearest_marker(label, markers)
        if marker is None:
            continue
        label_x, label_y = label.center
        distance = math.hypot(label_x - marker.x, label_y - marker.y)
        if distance > max_distance:
            continue
        latitude, longitude = pixel_to_lat_lon(
            marker.x,
            marker.y,
            pixels_per_degree=pixels_per_degree,
            prime_meridian_x=prime_meridian_x,
            equator_y=equator_y,
        )
        grouped.setdefault((latitude, longitude), []).append(label.text)

    locations: dict[str, list[float]] = {}
    for coordinates, names in grouped.items():
        for name in select_best_labels(names):
            locations[name] = [coordinates[0], coordinates[1]]
    return dict(sorted(locations.items()))


def select_best_labels(names: Iterable[str]) -> list[str]:
    best_by_family: dict[str, str] = {}
    for raw_name in names:
        name = normalize_label_text(raw_name)
        if not is_candidate_label(name):
            continue
        family = label_family(name)
        current = best_by_family.get(family)
        if current is None or label_score(name) > label_score(current):
            best_by_family[family] = name
    return sorted(best_by_family.values())


def label_family(name: str) -> str:
    hull_match = re.search(r"\((CVN|LHD|LHA)-\d+\)", name)
    if hull_match:
        return hull_match.group(0)

    words = re.findall(r"[A-Za-z.]+", name)
    upper_words = [word.upper() for word in words]
    if "CSG" in upper_words:
        index = upper_words.index("CSG")
        previous = words[max(0, index - 1) : index]
        return " ".join(previous + ["CSG"]).upper()
    for group_type in ("ARG", "ESG"):
        if group_type not in upper_words:
            continue
        index = upper_words.index(group_type)
        previous = words[max(0, index - 2) : index]
        return " ".join(previous + [group_type]).upper()
    return name.upper()


def label_score(name: str) -> int:
    score = len(name)
    if " CSG" in name or " ARG" in name or " ESG" in name:
        score += 50
    if name.startswith("USS ") and re.search(r"\((CVN|LHD|LHA)-\d+\)", name):
        score += 40
    if name.startswith("i "):
        score -= 20
    return score


def nearest_marker(label: OcrLine, markers: list[Marker]) -> Marker | None:
    if not markers:
        return None
    label_x, label_y = label.center
    return min(markers, key=lambda marker: math.hypot(label_x - marker.x, label_y - marker.y))


def pixel_to_lat_lon(
    x: float,
    y: float,
    *,
    pixels_per_degree: float = DEFAULT_PIXELS_PER_DEGREE,
    prime_meridian_x: float = DEFAULT_PRIME_MERIDIAN_X,
    equator_y: float = DEFAULT_EQUATOR_Y,
) -> tuple[float, float]:
    latitude = (equator_y - y) / pixels_per_degree
    longitude = (x - prime_meridian_x) / pixels_per_degree
    latitude = max(-90.0, min(90.0, latitude))
    longitude = ((longitude + 180.0) % 360.0) - 180.0
    return round(latitude, 4), round(longitude, 4)


def extract_image_locations(
    image_path: Path,
    *,
    tesseract_cmd: str,
    max_distance: float,
    pixels_per_degree: float | None,
    prime_meridian_x: float | None,
    equator_y: float | None,
) -> dict[str, list[float]]:
    image = Image.open(image_path).convert("RGB")
    calibration = detect_map_calibration(image)
    markers = detect_markers(image)
    labels = extract_ocr_lines(image, tesseract_cmd)
    return associate_locations(
        markers,
        labels,
        max_distance=max_distance,
        pixels_per_degree=(
            pixels_per_degree
            if pixels_per_degree is not None
            else calibration.pixels_per_degree
        ),
        prime_meridian_x=(
            prime_meridian_x
            if prime_meridian_x is not None
            else calibration.prime_meridian_x
        ),
        equator_y=equator_y if equator_y is not None else calibration.equator_y,
    )


def date_from_image_path(path: Path) -> str:
    date = path.stem
    if not DATE_RE.match(date):
        raise LocationExtractionError(f"image filename must be YYYY-MM-DD.jpg: {path}")
    return date


def write_json(output_dir: Path, date: str, locations: dict[str, list[float]]) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{date}.json"
    output_path.write_text(json.dumps(locations, indent=2, sort_keys=True) + "\n")
    return output_path


def image_paths(args: argparse.Namespace) -> list[Path]:
    if args.all:
        return sorted(args.image_dir.glob("*.jpg"))
    if args.image:
        return [args.image]
    candidates = sorted(args.image_dir.glob("*.jpg"))
    if not candidates:
        raise LocationExtractionError(f"no .jpg images found in {args.image_dir}")
    return [candidates[-1]]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract approximate fleet marker coordinates from USNI tracker images."
    )
    parser.add_argument("--all", action="store_true", help="process every image in --image-dir")
    parser.add_argument("--image", type=Path, help="specific tracker image to process")
    parser.add_argument(
        "--image-dir",
        type=Path,
        default=Path("images"),
        help="directory containing YYYY-MM-DD.jpg images (default: images)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("locations"),
        help="directory for YYYY-MM-DD.json outputs (default: locations)",
    )
    parser.add_argument(
        "--tesseract",
        default="tesseract",
        help="tesseract executable path (default: tesseract)",
    )
    parser.add_argument(
        "--max-distance",
        type=float,
        default=260,
        help="maximum label-to-marker pixel distance (default: 260)",
    )
    parser.add_argument(
        "--pixels-per-degree",
        type=float,
        default=None,
        help=(
            "map calibration scale; by default this is detected from the image "
            f"(reference value: {DEFAULT_PIXELS_PER_DEGREE})"
        ),
    )
    parser.add_argument(
        "--prime-meridian-x",
        type=float,
        default=None,
        help=(
            "map calibration x-origin; by default this is detected from the image "
            f"(reference value: {DEFAULT_PRIME_MERIDIAN_X})"
        ),
    )
    parser.add_argument(
        "--equator-y",
        type=float,
        default=None,
        help=(
            "map calibration y-origin; by default this is detected from the image "
            f"(reference value: {DEFAULT_EQUATOR_Y})"
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.all and args.image:
        parser.error("--all and --image cannot be used together")

    try:
        paths = image_paths(args)
        for image_path in paths:
            date = date_from_image_path(image_path)
            locations = extract_image_locations(
                image_path,
                tesseract_cmd=args.tesseract,
                max_distance=args.max_distance,
                pixels_per_degree=args.pixels_per_degree,
                prime_meridian_x=args.prime_meridian_x,
                equator_y=args.equator_y,
            )
            output_path = write_json(args.output_dir, date, locations)
            print(f"Wrote {len(locations)} location(s) -> {output_path}")
    except LocationExtractionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
