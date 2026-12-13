"""Check the frame format and selection policy without running browsers or network clients."""

import struct
import unittest
import zlib

from app.agents.preview import clean_png, capture, web_root
from app.agents.verification import Trace


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def png(width, height, raw, extras=b""):
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + extras + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


class PreviewChecks(unittest.TestCase):
    def test_png_keeps_only_valid_pixels_and_discards_metadata(self):
        pixels = b"\x00\xee\xdd\xcc"
        original = png(1, 1, pixels, chunk(b"tEXt", b"example metadata"))
        self.assertEqual(clean_png(original, 1, 1), png(1, 1, pixels))
        for invalid in (original+b"more", original[:-10], png(1, 1, pixels*10_000),
                        png(1, 1, b"\xffabc"), png(2, 1, pixels), b"<html>data</html>",
                        original[:31]+b"FF"+original[33:]):
            with self.assertRaises(ValueError):
                clean_png(invalid, 1, 1)

    def test_detects_web_root_and_rejects_ambiguous_projects(self):
        self.assertEqual(web_root({"index.html": b"<main>hello</main>"}), ("", "static"))
        self.assertEqual(web_root({"web/package.json": b'{"scripts":{"build":"vite build"}}',
                                   "web/index.html": b"x"}), ("web/", "build"))
        self.assertEqual(web_root({"web/package.json": b'{"scripts":{"build":"next build"}}'}),
                         ("web/", "next"))
        self.assertIsNone(web_root({"docs/index.html": b"x", "web/index.html": b"y"}))
        self.assertIsNone(web_root({"secret/index.html": b"hidden"}))
        self.assertIsNone(web_root({"app.py": b"pass"}))

    def test_rejects_sensitive_and_untrusted_preview_payloads(self):
        for data in ({"text": "password=masked", "frames":[]}, {"frames":[{"data": "not a png"}]},
                     {"frames":[], "errors":"script"}, {}, None):
            trace = Trace()
            capture(trace, data, 12)
            self.assertFalse(trace.frames)
            self.assertFalse(trace.files)
            self.assertIsNone(trace.steps[0].exit_code)
            self.assertNotIn("masked", str(trace.steps))
