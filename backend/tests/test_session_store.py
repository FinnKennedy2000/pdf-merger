import sys
import unittest
from pathlib import Path

from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import TEMP_DIR
from services import session_store


class SessionIdValidationTests(unittest.TestCase):
    def test_rejects_ids_that_escape_temp_dir(self):
        for bad in ["../../etc", "..", "a/b", "", "sess id", "x" * 65, "sess;rm"]:
            with self.subTest(session_id=bad):
                with self.assertRaises(HTTPException) as ctx:
                    session_store.session_dir(bad)
                self.assertEqual(ctx.exception.status_code, 400)

    def test_accepts_uuid_style_ids_and_stays_under_temp_dir(self):
        sid = "0f9c1a2b-3d4e-5f60-8a9b-0c1d2e3f4a5b"
        resolved = session_store.session_dir(sid).resolve()
        self.assertTrue(resolved.is_relative_to(TEMP_DIR.resolve()))
        self.assertEqual(resolved.name, sid)


if __name__ == "__main__":
    unittest.main()
