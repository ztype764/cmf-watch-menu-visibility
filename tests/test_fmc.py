import unittest
from unittest import mock

from wp2vis import fmc


class FmcTest(unittest.TestCase):
    def test_parse_record_and_tag(self):
        fw = fmc.parse_record({
            "version": "1.0.0.73-wp2.13",
            "stub": 10,
            "base": "JX402 1.0.0.73",
            "source": "https://github.com/cmf-tech-community/cmf-watch-sdk",
            "updated": "2026-11-29 10:19:25.984Z",
            "image": "app_loader_stub10_1bbnu42sbi.bin",
        })
        self.assertEqual(fw.version, "1.0.0.73-wp2.13")
        self.assertEqual(fw.stub, 10)
        self.assertEqual(fw.tag, "1.0.0.73-wp2.13-patched")

    def test_rejects_missing_version_or_stub(self):
        with self.assertRaises(ValueError):
            fmc.parse_record({"version": "", "stub": 10})
        with self.assertRaises(ValueError):
            fmc.parse_record({"version": "1.0.0.73-wp2.13", "stub": 0})
