import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_diag as d  # noqa: E402


class TestDiag(unittest.TestCase):
    def test_decode_fault_history(self) -> None:
        raw = (
            '[{"alert_lds_error":"2026-12-27 14:55:22_2"},'
            '{"alert_lds_error":"2026-12-27 14:59:21_5"},'
            '{"other_err":"1"}]'
        )
        rows = d.decode_fault_history(raw)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["subcode"], "2")
        self.assertIn("Data format error", rows[0]["meaning"])
        self.assertEqual(rows[1]["subcode"], "5")
        self.assertIn("Motor speed too low", rows[1]["meaning"])
        self.assertEqual(rows[2]["key"], "other_err")

    def test_decode_fault_history_empty(self) -> None:
        self.assertEqual(d.decode_fault_history("[]"), [])

    @unittest.skipUnless(shutil.which("zstd"), "zstd binary not installed")
    def test_decode_b64_zstd_empty_array(self) -> None:
        # Real Zstd-compressed "[]" sample observed in onMapSet_V2
        self.assertEqual(d.decode_b64_zstd("KLUv/SACEQAAW10="), [])


if __name__ == "__main__":
    unittest.main()
