"""In-process tests for POST /api/transcribe (offline Whisper). Needs the base.en model cached."""
import io
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app as app_module  # noqa: E402

FIXTURE = os.path.join(ROOT, "test_resources", "fixtures", "query.wav")


class TranscribeApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app_module.app.config["TESTING"] = True
        cls.client = app_module.app.test_client()
        r = cls.client.post("/login", data={"username": "stu001", "password": "Password@123"})
        assert r.status_code in (200, 302), r.status_code

    def test_requires_login(self):
        anon = app_module.app.test_client()
        r = anon.post("/api/transcribe")
        self.assertIn(r.status_code, (302, 401))

    def test_missing_audio(self):
        self.assertEqual(self.client.post("/api/transcribe").status_code, 400)

    def test_oversize_rejected(self):
        big = io.BytesIO(b"\0" * (app_module.MAX_VOICE_UPLOAD_BYTES + 10))
        r = self.client.post("/api/transcribe", data={"audio": (big, "big.webm")},
                             content_type="multipart/form-data")
        self.assertEqual(r.status_code, 413)

    def test_spoken_question(self):
        with open(FIXTURE, "rb") as fh:
            r = self.client.post("/api/transcribe", data={"audio": (fh, "query.wav")},
                                 content_type="multipart/form-data")
        self.assertEqual(r.status_code, 200, r.get_json())
        self.assertIn("placed", r.get_json()["text"].lower())

    def test_garbage_audio_is_handled(self):
        r = self.client.post("/api/transcribe", data={"audio": (io.BytesIO(b"not audio"), "x.webm")},
                             content_type="multipart/form-data")
        self.assertIn(r.status_code, (200, 422))


if __name__ == "__main__":
    unittest.main()
