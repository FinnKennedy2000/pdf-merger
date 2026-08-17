import os
import random
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

import fitz
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.compressor import compress_to_target


class CompressToTargetTests(unittest.TestCase):
    def test_compresses_image_heavy_pdf_and_preserves_page_orientation(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            input_pdf = tmp_path / "image_heavy.pdf"

            self._write_image_heavy_pdf(input_pdf)
            original_size = os.path.getsize(input_pdf)

            result = compress_to_target(input_pdf, max_bytes=900_000)
            output_pdf = Path(result["path"])

            self.assertTrue(result["compressed_to_target"])
            self.assertLess(result["size_bytes"], original_size)
            self.assertLessEqual(result["size_bytes"], 900_000)
            # The ladder must land on the *finest* rung that fits, not the first
            # one it happens to render — overshooting wastes real quality.
            self.assertGreaterEqual(result["size_bytes"], 900_000 * 0.6)

            with fitz.open(output_pdf) as doc:
                self.assertEqual(doc.page_count, 2)
                self.assert_page_size(doc[0], width=595, height=842)
                self.assert_page_size(doc[1], width=842, height=595)

    def test_refuses_to_go_below_the_quality_floor(self):
        with tempfile.TemporaryDirectory() as tmp:
            input_pdf = Path(tmp) / "image_heavy.pdf"
            self._write_image_heavy_pdf(input_pdf)

            # Far below anything 96dpi/q50 can reach: it must give up and say
            # so rather than shipping an unreadable document.
            result = compress_to_target(input_pdf, max_bytes=20_000)

            self.assertFalse(result["compressed_to_target"])
            self.assertTrue(Path(result["path"]).exists())
            with fitz.open(result["path"]) as doc:
                self.assertEqual(doc.page_count, 2)

    def _write_image_heavy_pdf(self, path: Path):
        doc = fitz.open()
        image = self._noise_image(width=1800, height=1200)
        image_stream = BytesIO()
        image.save(image_stream, format="PNG")
        image_bytes = image_stream.getvalue()

        for width, height in ((595, 842), (842, 595)):
            page = doc.new_page(width=width, height=height)
            page.insert_image(page.rect, stream=image_bytes)

        doc.save(path)
        doc.close()

    def _noise_image(self, width: int, height: int) -> Image.Image:
        rng = random.Random(123)
        data = bytearray(width * height * 3)

        for index in range(0, len(data), 3):
            pixel = index // 3
            x = pixel % width
            y = pixel // width
            data[index] = (x * 3 + rng.randrange(64)) % 256
            data[index + 1] = (y * 5 + rng.randrange(64)) % 256
            data[index + 2] = ((x + y) * 2 + rng.randrange(64)) % 256

        return Image.frombytes("RGB", (width, height), bytes(data))

    def assert_page_size(self, page, width: int, height: int):
        self.assertAlmostEqual(page.rect.width, width)
        self.assertAlmostEqual(page.rect.height, height)


if __name__ == "__main__":
    unittest.main()
