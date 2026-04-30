from io import BytesIO
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from fetch_fleet_image import (
    LATEST_LINK,
    archive_page_urls,
    download_entry,
    ensure_jpeg,
    extract_entries,
    full_size_wordpress_url,
    update_latest_symlink,
)


class FleetImageParserTest(unittest.TestCase):
    def test_extracts_latest_entry_from_category_article_markup(self):
        html = """
        <article class="post56 category-fleet-tracker">
          <figure>
            <a href="https://news.usni.org/2026/04/20/usni-news-fleet-and-marine-tracker-april-20-2026">
              <img src="https://news.usni.org/wp-content/uploads/2026/04/FT_4_20_26-1-720x480.jpg"
                   srcset="https://news.usni.org/wp-content/uploads/2026/04/FT_4_20_26-1-320x179.jpg 320w,
                           https://news.usni.org/wp-content/uploads/2026/04/FT_4_20_26-1-2048x1148.jpg 2048w" />
            </a>
          </figure>
        </article>
        """

        entries = extract_entries(html)

        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].date, "2026-04-20")
        self.assertEqual(
            entries[0].article_url,
            "https://news.usni.org/2026/04/20/usni-news-fleet-and-marine-tracker-april-20-2026",
        )
        self.assertEqual(
            entries[0].image_urls[0],
            "https://news.usni.org/wp-content/uploads/2026/04/FT_4_20_26-1.jpg",
        )

    def test_full_size_wordpress_url_preserves_non_size_suffixes(self):
        self.assertEqual(
            full_size_wordpress_url(
                "https://news.usni.org/wp-content/uploads/2026/04/FT_4_20_26-1-720x480.jpg"
            ),
            "https://news.usni.org/wp-content/uploads/2026/04/FT_4_20_26-1.jpg",
        )

    def test_archive_page_urls_uses_last_pagination_link(self):
        html = """
        <a class="page-numbers" href="https://news.usni.org/category/fleet-tracker/page/2">2</a>
        <a class="page-numbers" href="https://news.usni.org/category/fleet-tracker/page/47">47</a>
        """

        urls = archive_page_urls(html)

        self.assertEqual(len(urls), 47)
        self.assertEqual(urls[0], "https://news.usni.org/category/fleet-tracker")
        self.assertEqual(
            urls[-1], "https://news.usni.org/category/fleet-tracker/page/47"
        )

    def test_download_entry_skips_existing_file_without_overwrite(self):
        html = """
        <article class="post56 category-fleet-tracker">
          <a href="https://news.usni.org/2026/04/20/usni-news-fleet-and-marine-tracker-april-20-2026">
            <img src="https://news.usni.org/wp-content/uploads/2026/04/FT_4_20_26-1-720x480.jpg" />
          </a>
        </article>
        """
        entry = extract_entries(html)[0]

        with tempfile.TemporaryDirectory() as tmpdir:
            image_path = Path(tmpdir) / "2026-04-20.jpg"
            image_path.write_bytes(b"already here")

            result = download_entry(entry, Path(tmpdir), 1, overwrite=False, delay=0)

        self.assertIsNone(result)

    def test_update_latest_symlink_replaces_existing_link(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            first_image = root / "images" / "2026-04-20.jpg"
            second_image = root / "images" / "2026-04-27.jpg"
            first_image.parent.mkdir()
            first_image.write_bytes(b"first")
            second_image.write_bytes(b"second")
            link_path = root / "latest_fleet_image.jpg"

            update_latest_symlink(first_image, link_path=link_path)
            update_latest_symlink(second_image, link_path=link_path)

            self.assertTrue(link_path.is_symlink())
            self.assertEqual(link_path.readlink(), Path("images/2026-04-27.jpg"))

    def test_latest_link_uses_jpg_extension(self):
        self.assertEqual(LATEST_LINK, Path("latest_fleet_image.jpg"))

    def test_ensure_jpeg_converts_png_bytes(self):
        png_bytes = BytesIO()
        Image.new("RGBA", (2, 2), (255, 0, 0, 255)).save(png_bytes, format="PNG")

        jpeg_bytes = ensure_jpeg(png_bytes.getvalue())

        self.assertTrue(jpeg_bytes.startswith(b"\xff\xd8\xff"))


if __name__ == "__main__":
    unittest.main()
