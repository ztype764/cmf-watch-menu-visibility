import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import skipUnless

from wp2vis import sdk

try:
    SDK_DIR = sdk.find_sdk(allow_clone=False)
except FileNotFoundError:
    SDK_DIR = None


class SdkOverlayTest(unittest.TestCase):
    @skipUnless(SDK_DIR is not None, "needs local cmf-watch-sdk checkout")
    def test_resolve_ref_matches_stub10(self):
        ref = sdk.resolve_ref(SDK_DIR, watch_stub=10, prefer_remote=False)
        self.assertEqual(sdk.stub_version_at(SDK_DIR, ref), 10)

    @skipUnless(SDK_DIR is not None, "needs local cmf-watch-sdk checkout")
    def test_apply_overlay_clean_on_worktree(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "sdk"
            subprocess.run(["git", "worktree", "add", "--detach", str(work), "HEAD"],
                           cwd=SDK_DIR, check=True, capture_output=True)
            try:
                sdk.apply_overlay(work)
                self.assertTrue((work / "fw/wp2-stub/src/vis.rs").is_file())
                self.assertIn("VISIBILITY_VIEW_ID = 0xF1", (work / "src/wp2apps/firmware.py").read_text())
            finally:
                subprocess.run(["git", "worktree", "remove", "--force", str(work)],
                               cwd=SDK_DIR, capture_output=True)
