import sys
import tempfile
import unittest
from pathlib import Path

import fitz

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.merger import merge_pdfs


class MergePdfsTests(unittest.TestCase):
    def test_preserves_portrait_and_landscape_page_sizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            portrait = tmp_path / "portrait.pdf"
            landscape = tmp_path / "landscape.pdf"
            merged = tmp_path / "merged.pdf"

            self._write_pdf(portrait, width=595, height=842)
            self._write_pdf(landscape, width=842, height=595)

            merge_pdfs([portrait, landscape], merged)

            with fitz.open(merged) as doc:
                self.assertEqual(doc.page_count, 2)
                self.assert_page_size(doc[0], width=595, height=842)
                self.assert_page_size(doc[1], width=842, height=595)

    def test_preserves_rotated_page_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            rotated = tmp_path / "rotated.pdf"
            merged = tmp_path / "merged.pdf"

            doc = fitz.open()
            page = doc.new_page(width=595, height=842)
            page.set_rotation(90)
            doc.save(rotated)
            doc.close()

            merge_pdfs([rotated], merged)

            with fitz.open(merged) as doc:
                self.assertEqual(doc.page_count, 1)
                self.assertEqual(doc[0].rotation, 90)

    def _write_pdf(self, path: Path, width: int, height: int):
        doc = fitz.open()
        doc.new_page(width=width, height=height)
        doc.save(path)
        doc.close()

    def assert_page_size(self, page, width: int, height: int):
        self.assertAlmostEqual(page.rect.width, width)
        self.assertAlmostEqual(page.rect.height, height)


class SafeFilenameTests(unittest.TestCase):
    def test_sanitises_user_supplied_names(self):
        from routes.merge import safe_filename

        self.assertEqual(safe_filename("Referral 42"), "Referral 42.pdf")
        self.assertEqual(safe_filename("already.pdf"), "already.pdf")
        self.assertEqual(safe_filename("../../etc/passwd"), "etc passwd.pdf")
        self.assertEqual(safe_filename('bad"name\nhere'), 'bad"namehere.pdf')
        self.assertTrue(safe_filename("  ..  ").startswith("DP REFERRAL "))
        self.assertTrue(safe_filename(None).endswith(".pdf"))
        self.assertEqual(len(safe_filename("x" * 500)), 124)


if __name__ == "__main__":
    unittest.main()
