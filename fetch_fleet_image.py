#!/usr/bin/env python3
"""Fetch USNI Fleet and Marine Tracker images."""

from __future__ import annotations

import argparse
import io
import os
import re
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen


CATEGORY_URL = "https://news.usni.org/category/fleet-tracker"
LATEST_LINK = Path("latest_fleet_image.jpg")
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
ARTICLE_RE = re.compile(r"<article\b.*?</article>", re.IGNORECASE | re.DOTALL)
HREF_RE = re.compile(r"""href=["']([^"']+)["']""", re.IGNORECASE)
IMG_RE = re.compile(r"""<img\b[^>]*>""", re.IGNORECASE | re.DOTALL)
SRC_RE = re.compile(r"""src=["']([^"']+)["']""", re.IGNORECASE)
SRCSET_RE = re.compile(r"""srcset=["']([^"']+)["']""", re.IGNORECASE)
DATE_PATH_RE = re.compile(r"/(\d{4})/(\d{2})/(\d{2})/")
WP_SIZE_SUFFIX_RE = re.compile(r"-\d+x\d+(?=\.(?:jpe?g|png|webp)$)", re.IGNORECASE)
PAGE_URL_RE = re.compile(
    r"""https://news\.usni\.org/category/fleet-tracker/page/(\d+)""",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class TrackerEntry:
    article_url: str
    image_urls: tuple[str, ...]
    date: str


class FleetTrackerError(RuntimeError):
    """Raised when the tracker image cannot be found or downloaded."""


def fetch_bytes(url: str, timeout: int, *, retries: int = 2, delay: float = 1.0) -> tuple[bytes, str]:
    request = Request(url, headers={"User-Agent": USER_AGENT})
    last_error: HTTPError | URLError | TimeoutError | None = None
    for attempt in range(retries + 1):
        try:
            with urlopen(request, timeout=timeout) as response:
                content_type = response.headers.get("content-type", "")
                return response.read(), content_type
        except (HTTPError, URLError, TimeoutError) as exc:
            last_error = exc
            if attempt < retries:
                time.sleep(delay * (attempt + 1))

    raise FleetTrackerError(f"failed to fetch {url}: {last_error}") from last_error


def extract_entries(html: str) -> list[TrackerEntry]:
    entries: list[TrackerEntry] = []
    for article in ARTICLE_RE.findall(html):
        if "category-fleet-tracker" not in article:
            continue

        article_url = first_tracker_link(article)
        date = date_from_url(article_url) if article_url else None
        image_urls = image_candidates(article)
        if article_url and date and image_urls:
            entries.append(TrackerEntry(article_url, tuple(image_urls), date))

    return entries


def archive_page_urls(first_page_html: str) -> list[str]:
    page_numbers = [int(match) for match in PAGE_URL_RE.findall(first_page_html)]
    last_page = max(page_numbers, default=1)
    urls = [CATEGORY_URL]
    urls.extend(f"{CATEGORY_URL}/page/{page}" for page in range(2, last_page + 1))
    return urls


def first_tracker_link(article_html: str) -> str | None:
    for href in HREF_RE.findall(article_html):
        if "/usni-news-fleet-and-marine-tracker-" in href:
            return href
    return None


def date_from_url(url: str) -> str | None:
    match = DATE_PATH_RE.search(url)
    if not match:
        return None
    year, month, day = match.groups()
    return f"{year}-{month}-{day}"


def image_candidates(article_html: str) -> list[str]:
    candidates: list[str] = []
    for img_tag in IMG_RE.findall(article_html):
        srcset_match = SRCSET_RE.search(img_tag)
        if srcset_match:
            candidates.extend(srcset_urls_largest_first(srcset_match.group(1)))

        src_match = SRC_RE.search(img_tag)
        if src_match:
            candidates.append(src_match.group(1))

    normalized: list[str] = []
    for url in candidates:
        for candidate in (full_size_wordpress_url(url), url):
            if candidate not in normalized:
                normalized.append(candidate)
    return normalized


def srcset_urls_largest_first(srcset: str) -> list[str]:
    parsed: list[tuple[int, str]] = []
    for item in srcset.split(","):
        parts = item.strip().split()
        if not parts:
            continue
        url = parts[0]
        width = 0
        if len(parts) > 1 and parts[1].endswith("w"):
            try:
                width = int(parts[1][:-1])
            except ValueError:
                width = 0
        parsed.append((width, url))
    return [url for _, url in sorted(parsed, reverse=True)]


def full_size_wordpress_url(url: str) -> str:
    parts = urlsplit(url)
    path = WP_SIZE_SUFFIX_RE.sub("", parts.path)
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, parts.fragment))


def download_first_image(urls: Iterable[str], timeout: int) -> tuple[bytes, str]:
    errors: list[str] = []
    for url in urls:
        try:
            image_bytes, content_type = fetch_bytes(url, timeout)
        except FleetTrackerError as exc:
            errors.append(str(exc))
            continue

        if not content_type.lower().startswith("image/"):
            errors.append(f"{url}: expected image content, got {content_type!r}")
            continue
        return ensure_jpeg(image_bytes), url

    detail = "; ".join(errors) if errors else "no image URLs found"
    raise FleetTrackerError(f"failed to download tracker image: {detail}")


def ensure_jpeg(image_bytes: bytes) -> bytes:
    if image_bytes.startswith(b"\xff\xd8\xff"):
        return image_bytes

    try:
        from PIL import Image
    except ImportError as exc:
        raise FleetTrackerError("Pillow is required to convert non-JPEG images") from exc

    with Image.open(io.BytesIO(image_bytes)) as image:
        if image.mode in ("RGBA", "LA"):
            background = Image.new("RGB", image.size, (255, 255, 255))
            background.paste(image, mask=image.getchannel("A"))
            image = background
        elif image.mode != "RGB":
            image = image.convert("RGB")

        output = io.BytesIO()
        image.save(output, format="JPEG", quality=95)
        return output.getvalue()


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)
    tmp_path.replace(path)
    path.chmod(0o644)


def update_latest_symlink(
    image_path: Path, *, link_path: Path = LATEST_LINK
) -> None:
    link_parent = link_path.parent
    if str(link_parent) not in ("", "."):
        link_parent.mkdir(parents=True, exist_ok=True)

    absolute_image = image_path.resolve()
    absolute_parent = link_parent.resolve()
    target = Path(os.path.relpath(absolute_image, start=absolute_parent))
    temporary_link = link_path.with_name(f".{link_path.name}.tmp")
    if temporary_link.exists() or temporary_link.is_symlink():
        temporary_link.unlink()
    temporary_link.symlink_to(target)
    temporary_link.replace(link_path)
    print(f"Updated {link_path} -> {target}")


def download_entry(
    entry: TrackerEntry,
    output_dir: Path,
    timeout: int,
    *,
    overwrite: bool,
    delay: float,
) -> Path | None:
    output_path = output_dir / f"{entry.date}.jpg"
    if output_path.exists() and not overwrite:
        print(f"Skipped existing {output_path}")
        return None

    image_bytes, image_url = download_first_image(entry.image_urls, timeout)
    write_atomic(output_path, image_bytes)
    print(f"Saved {image_url} -> {output_path}")
    if delay > 0:
        time.sleep(delay)
    return output_path


def fetch_latest(
    output_dir: Path, timeout: int, *, overwrite: bool, delay: float
) -> Path | None:
    html_bytes, _ = fetch_bytes(CATEGORY_URL, timeout)
    entries = extract_entries(html_bytes.decode("utf-8", errors="replace"))
    if not entries:
        raise FleetTrackerError(f"no Fleet and Marine Tracker posts found at {CATEGORY_URL}")

    latest = entries[0]
    output_path = output_dir / f"{latest.date}.jpg"
    saved_path = download_entry(
        latest, output_dir, timeout, overwrite=overwrite, delay=delay
    )
    update_latest_symlink(saved_path or output_path)
    return saved_path


def fetch_all(output_dir: Path, timeout: int, *, overwrite: bool, delay: float) -> list[Path]:
    first_page_bytes, _ = fetch_bytes(CATEGORY_URL, timeout)
    first_page_html = first_page_bytes.decode("utf-8", errors="replace")
    page_urls = archive_page_urls(first_page_html)
    seen_dates: set[str] = set()
    saved_paths: list[Path] = []
    failures: list[str] = []

    for page_index, page_url in enumerate(page_urls, start=1):
        if page_index == 1:
            html = first_page_html
        else:
            if delay > 0:
                time.sleep(delay)
            try:
                html_bytes, _ = fetch_bytes(page_url, timeout)
            except FleetTrackerError as exc:
                failures.append(f"{page_url}: {exc}")
                print(f"Failed {page_url}: {exc}", file=sys.stderr)
                continue
            html = html_bytes.decode("utf-8", errors="replace")

        entries = extract_entries(html)
        print(f"Found {len(entries)} tracker posts on {page_url}")
        for entry in entries:
            if entry.date in seen_dates:
                continue
            seen_dates.add(entry.date)
            try:
                saved_path = download_entry(
                    entry, output_dir, timeout, overwrite=overwrite, delay=delay
                )
            except FleetTrackerError as exc:
                failures.append(f"{entry.article_url}: {exc}")
                print(f"Failed {entry.article_url}: {exc}", file=sys.stderr)
                continue
            if saved_path:
                saved_paths.append(saved_path)

    if seen_dates:
        latest_path = output_dir / f"{max(seen_dates)}.jpg"
        if latest_path.exists():
            update_latest_symlink(latest_path)

    print(f"Downloaded {len(saved_paths)} image(s); discovered {len(seen_dates)} post(s).")
    if failures:
        raise FleetTrackerError(
            f"{len(failures)} download(s) failed; first failure: {failures[0]}"
        )
    return saved_paths


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Download USNI Fleet and Marine Tracker images."
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="download every tracker image found across the archive",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="replace existing files instead of skipping them",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("images"),
        help="directory for downloaded images (default: images)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=30,
        help="network timeout in seconds (default: 30)",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=0.5,
        help="delay between archive/image requests in seconds (default: 0.5)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.all:
            fetch_all(
                args.output_dir,
                args.timeout,
                overwrite=args.overwrite,
                delay=args.delay,
            )
        else:
            fetch_latest(
                args.output_dir,
                args.timeout,
                overwrite=args.overwrite,
                delay=args.delay,
            )
    except FleetTrackerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
