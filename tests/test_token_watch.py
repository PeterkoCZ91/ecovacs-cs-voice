import base64
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_token_watch as tw  # noqa: E402


def _make_jwt(exp: float) -> str:
    hdr = base64.urlsafe_b64encode(b'{"alg":"HS256"}').rstrip(b"=").decode()
    pl = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).rstrip(b"=").decode()
    return f"{hdr}.{pl}.sig"


class TestTokenWatch(unittest.TestCase):
    def _check_offset(self, offset_h: float, warn_h: float = 48.0) -> tuple[int, dict]:
        now = time.time()
        with tempfile.NamedTemporaryFile("w", delete=False) as fh:
            fh.write(_make_jwt(now + offset_h * 3600))
            path = fh.name
        try:
            return tw.inspect_token_file(path, warn_hours=warn_h, now=now)
        finally:
            os.unlink(path)

    def test_ok(self) -> None:
        rc, info = self._check_offset(120.0)
        self.assertEqual(rc, 0)
        self.assertEqual(info["status"], "ok")

    def test_expiring_soon(self) -> None:
        rc, info = self._check_offset(12.0)
        self.assertEqual(rc, 2)
        self.assertEqual(info["status"], "expiring_soon")

    def test_expired(self) -> None:
        rc, info = self._check_offset(-1.0)
        self.assertEqual(rc, 3)
        self.assertEqual(info["status"], "expired")


if __name__ == "__main__":
    unittest.main()
