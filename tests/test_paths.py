import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from wp2vis import paths


class PathsTest(unittest.TestCase):
    def test_missing_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"CMF_WATCH_UTILS": str(Path(d) / "nope")}):
                with self.assertRaises(FileNotFoundError):
                    paths.firmware()
