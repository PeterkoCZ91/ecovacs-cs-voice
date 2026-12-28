import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_lang  # noqa: E402

FREE_FORM = {"rooms", "errors"}  # user-specific room names; funny error list is optional per code


def shape(node: object) -> object:
    if isinstance(node, dict):
        return {k: (None if k in FREE_FORM else shape(v)) for k, v in node.items()}
    return type(node).__name__


class LanguageFilesTest(unittest.TestCase):
    def test_every_language_has_the_same_keys_as_czech(self) -> None:
        reference = ecortc_lang.load("cs")
        for code in ecortc_lang.available():
            with self.subTest(lang=code):
                data = ecortc_lang.load(code)
                self.assertEqual(shape(data), shape(reference))
                self.assertEqual(set(data["announcer"]["errors"]), set(reference["announcer"]["errors"]))

    def test_unknown_language_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            ecortc_lang.load("../cs")


if __name__ == "__main__":
    unittest.main()
