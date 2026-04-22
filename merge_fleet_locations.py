#!/usr/bin/env python3
"""Merge dated fleet location JSON files into per-fleet history."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class FleetLocationMergeError(RuntimeError):
    """Raised when fleet location files cannot be merged."""


def date_from_location_path(path: Path) -> str:
    date = path.stem
    if not DATE_RE.match(date):
        raise FleetLocationMergeError(f"location filename must be YYYY-MM-DD.json: {path}")
    return date


def location_paths(input_dir: Path) -> list[Path]:
    if not input_dir.exists():
        raise FleetLocationMergeError(f"input directory does not exist: {input_dir}")
    if not input_dir.is_dir():
        raise FleetLocationMergeError(f"input path is not a directory: {input_dir}")

    paths = sorted(input_dir.glob("*.json"))
    if not paths:
        raise FleetLocationMergeError(f"no .json files found in {input_dir}")
    return paths


def read_locations(path: Path) -> dict[str, list[float]]:
    try:
        raw = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise FleetLocationMergeError(f"invalid JSON in {path}: {exc}") from exc

    if not isinstance(raw, dict):
        raise FleetLocationMergeError(f"{path} must contain an object")

    locations: dict[str, list[float]] = {}
    for name, loc in raw.items():
        if not isinstance(name, str) or not name:
            raise FleetLocationMergeError(f"{path} contains an invalid fleet name: {name!r}")
        locations[name] = parse_location(path, name, loc)
    return locations


def parse_location(path: Path, name: str, loc: Any) -> list[float]:
    if not isinstance(loc, list) or len(loc) != 2:
        raise FleetLocationMergeError(f"{path} location for {name!r} must be [lat, lon]")

    lat, lon = loc
    if not isinstance(lat, int | float) or not isinstance(lon, int | float):
        raise FleetLocationMergeError(f"{path} location for {name!r} must contain numbers")
    if not -90 <= lat <= 90:
        raise FleetLocationMergeError(f"{path} latitude for {name!r} is out of range: {lat}")
    if not -180 <= lon <= 180:
        raise FleetLocationMergeError(f"{path} longitude for {name!r} is out of range: {lon}")
    return [float(lat), float(lon)]


def merge_locations(paths: list[Path]) -> dict[str, list[dict[str, object]]]:
    merged: dict[str, list[dict[str, object]]] = {}
    for path in sorted(paths):
        date = date_from_location_path(path)
        for name, loc in read_locations(path).items():
            merged.setdefault(name, []).append({"date": date, "loc": loc})

    return {
        name: sorted(entries, key=lambda entry: str(entry["date"]))
        for name, entries in sorted(merged.items())
    }


def write_json(output_path: Path, data: dict[str, list[dict[str, object]]]) -> None:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Merge YYYY-MM-DD fleet location JSON files into per-fleet history."
    )
    parser.add_argument(
        "--input-dir",
        type=Path,
        default=Path("locations"),
        help="directory containing YYYY-MM-DD.json location files (default: locations)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("fleet_locations.json"),
        help="merged JSON output path (default: fleet_locations.json)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        paths = location_paths(args.input_dir)
        merged = merge_locations(paths)
        write_json(args.output, merged)
    except FleetLocationMergeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Wrote {len(merged)} fleet history set(s) -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
