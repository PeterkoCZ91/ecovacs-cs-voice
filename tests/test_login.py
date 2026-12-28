import base64
import json
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_login


def _jwt(claims: dict) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"x.{body}.y"


class LoginHelperTests(unittest.TestCase):
    def test_secret_is_owner_only_even_if_file_existed(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "token.txt")
            with open(path, "w") as fh:
                fh.write("old and much longer content")
            os.chmod(path, 0o644)
            ecortc_login.save_secret(path, "new")
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            with open(path) as fh:
                self.assertEqual(fh.read(), "new")

    def test_token_needs_u_and_r_claims(self):
        self.assertTrue(ecortc_login.token_is_usable(_jwt({"u": "a", "r": "b"})))
        for bad in (_jwt({"u": "a"}), "not-a-jwt", "x.!!!.y"):
            self.assertFalse(ecortc_login.token_is_usable(bad))

    def test_robot_line(self):
        line = ecortc_login.robot_line({"nick": "Kitchen", "did": "D", "resource": "R", "class": "C"})
        self.assertEqual(line, "Kitchen:  --eid D --er R --et C")

    def test_missing_account_file(self):
        self.assertEqual(ecortc_login.load_account("/nonexistent/account.json"), {})

    def test_device_verification_hint_mentions_issue_2053(self):
        msg = ecortc_login.device_verification_hint(has_login2=False)
        self.assertIn("2053", msg)
        self.assertIn("use_login2", msg)
        self.assertEqual(ecortc_login.device_verification_hint(has_login2=True), "")


if __name__ == "__main__":
    unittest.main()
