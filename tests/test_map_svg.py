import base64
import lzma
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import ecortc_map_svg as m  # noqa: E402


class TestMapSvg(unittest.TestCase):
    def test_render_svg_basic(self) -> None:
        sample = {
            "map_sets": {
                "ar": [["0", "Kuchyně", "5", "1", "0", "500", "500", "1-0-2", " ", "1"]],
                "ct": [["0", "1", "1", "100", "100", "100", "400", "400", "400", "400", "100"]],
            },
            "outline": {"data": [["1", "0;0,0;1000,0;1000,1000;0,1000"]]},
            "furniture": {"info": [{"type": 8, "content": "200,200;400,200;400,400;200,400;8"}]},
        }
        svg = m.render_svg(sample, trace_pts=[(0, 0, 66), (500, 500, 66)], dock_pos=(100, 100))
        self.assertIn("<svg", svg)
        self.assertIn("Kuchyně", svg)
        self.assertIn("<polygon", svg)
        self.assertIn("<polyline", svg)
        self.assertIn("<circle", svg)
        self.assertIn("</svg>", svg)

    def test_decode_map_trace_lzma(self) -> None:
        raw_pts = struct.pack("<hhBhhB", 24, 13, 154, 44, 22, 66)
        std_lzma = lzma.compress(raw_pts, format=lzma.FORMAT_ALONE)
        # Convert 8-byte LE size header back to Ecovacs 4-byte LE size format
        eco_lzma = std_lzma[:5] + struct.pack("<I", len(raw_pts)) + std_lzma[13:]
        b64 = base64.b64encode(eco_lzma).decode("ascii")
        pts = m.decode_map_trace(b64)
        self.assertEqual(pts, [(240.0, 130.0, 154), (440.0, 220.0, 66)])

    def test_render_svg_empty(self) -> None:
        svg = m.render_svg({"map_sets": {}, "outline": None, "furniture": None})
        self.assertIn("No map geometry available", svg)


if __name__ == "__main__":
    unittest.main()
