import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock, skipUnless

from wp2vis import cli, sdk

try:
    SDK_DIR = sdk.find_sdk(allow_clone=False)
except FileNotFoundError:
    SDK_DIR = None


def _write_fake_build(target_dir: Path, *, stub_version: int = 10, sdk_ref: str = "stub-v10",
                      weak: int = 350, motor: int = 1000, ui_version: int = 1) -> sdk.BuildResult:
    target_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "app-vis.bin": b"app" * 16,
        "fw-vis.bin": b"ota" * 16,
        "vis-ui.wp2app": b"ui" * 16,
        "loader.wp2app": b"loader" * 16,
    }
    for name, content in files.items():
        (target_dir / name).write_bytes(content)
    meta = {
        "sdk_ref": sdk_ref,
        "sdk_commit": "deadbeef" * 5,
        "stub_version": stub_version,
        "weak": weak,
        "motor": motor,
        "version_code": None,
        "temp_only": False,
        "ui_version": ui_version,
        "overlay_sha256": sdk.overlay_fingerprint(),
        "app_vis_sha256": hashlib.sha256(files["app-vis.bin"]).hexdigest(),
        "fw_vis_sha256": hashlib.sha256(files["fw-vis.bin"]).hexdigest(),
        "vis_ui_sha256": hashlib.sha256(files["vis-ui.wp2app"]).hexdigest(),
        "loader_sha256": hashlib.sha256(files["loader.wp2app"]).hexdigest(),
    }
    (target_dir / sdk.BUILD_META_FILE).write_text(json.dumps(meta), encoding="utf-8")
    return sdk.BuildResult(
        sdk_ref=sdk_ref,
        sdk_commit=meta["sdk_commit"],
        stub_version=stub_version,
        app_bin=target_dir / "app-vis.bin",
        ota_bin=target_dir / "fw-vis.bin",
        ui_pkg=target_dir / "vis-ui.wp2app",
        loader_pkg=target_dir / "loader.wp2app",
        cached=True,
    )


class SdkOverlayTest(unittest.TestCase):
    @skipUnless(SDK_DIR is not None, "needs local cmf-watch-sdk checkout")
    def test_resolve_ref_matches_stub10(self):
        ref = sdk.resolve_ref(SDK_DIR, watch_stub=10, prefer_remote=False)
        self.assertEqual(sdk.stub_version_at(SDK_DIR, ref), 10)

    @skipUnless(SDK_DIR is not None, "needs local cmf-watch-sdk checkout")
    def test_apply_overlay_clean_on_worktree(self):
        refs = ["HEAD"]
        if sdk._ref_exists(SDK_DIR, "stub-v10"):
            refs.append("stub-v10")
        if sdk._ref_exists(SDK_DIR, "stub-v32"):
            refs.append("stub-v32")
        for ref in refs:
            with self.subTest(ref=ref), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                work = Path(tmp) / "sdk"
                subprocess.run(["git", "worktree", "add", "--detach", str(work), ref],
                               cwd=SDK_DIR, check=True, capture_output=True)
                try:
                    sdk.apply_overlay(work)
                    self.assertTrue((work / "fw/wp2-stub/src/vis.rs").is_file())
                    fw_text = (work / "src/wp2apps/firmware.py").read_text()
                    app_text = (work / "fw/wp2-stub/src/applist.rs").read_text()
                    self.assertIn("VISIBILITY_VIEW_ID = 0xF1", fw_text)
                    self.assertIn("APPLIST_GRID_LAYOUT = 0x101EB190", fw_text)
                    self.assertIn("stock_hidden", app_text)
                    if (work / "fw/wp2-stub/src/lib.rs").is_file():
                        self.assertIn("wp2_applist_grid", app_text)
                    else:
                        self.assertIn("hide_grid", app_text)
                finally:
                    subprocess.run(["git", "worktree", "remove", "--force", str(work)],
                                   cwd=SDK_DIR, capture_output=True)
                    subprocess.run(["git", "worktree", "prune"], cwd=SDK_DIR, capture_output=True)

    def test_find_cached_build_validates_version_and_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            _write_fake_build(target, stub_version=10, sdk_ref="stub-v10")
            hit = sdk.find_cached_build(target, watch_stub=10)
            self.assertIsNotNone(hit)
            self.assertTrue(hit.cached)
            self.assertEqual(hit.stub_version, 10)
            # Different watch stub version must miss cache
            self.assertIsNone(sdk.find_cached_build(target, watch_stub=11))
            # Different options must miss cache
            self.assertIsNone(sdk.find_cached_build(target, watch_stub=10, weak=200))
            # Modified build output invalidates cache
            (target / "fw-vis.bin").write_bytes(b"corrupted")
            self.assertIsNone(sdk.find_cached_build(target, watch_stub=10))

    def test_upgrade_reuses_cache_by_default_and_updates_with_u(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            cached_res = _write_fake_build(target, stub_version=10, sdk_ref="stub-v10")
            fresh_res = sdk.BuildResult(
                sdk_ref="origin/main",
                sdk_commit="cafebabe" * 5,
                stub_version=11,
                app_bin=target / "app-vis.bin",
                ota_bin=target / "fw-vis.bin",
                ui_pkg=target / "vis-ui.wp2app",
                loader_pkg=target / "loader.wp2app",
                cached=False,
            )

            async def fake_detect(_addr=None, _hci=None):
                return 10, "00" * 16

            async def fake_install(_addr, _ui, _loader):
                return 0xFD

            with (
                mock.patch.object(cli, "_detect_watch_stub", side_effect=fake_detect),
                mock.patch.object(cli, "_prepare_ota_auth", return_value=(None, "ab" * 16)),
                mock.patch.object(cli.sdk, "build_merged", return_value=fresh_res) as build_mock,
                mock.patch.object(cli, "_run_ota_flash") as flash_mock,
                mock.patch.object(cli, "_install_after_reboot", side_effect=fake_install),
                mock.patch.object(cli.time, "sleep"),
            ):
                # Without -u: uses cached stub-v10 build without calling build_merged
                cli.main(["upgrade", "--address", "AA:BB:CC:DD:EE:FF", "--output-dir", str(target)])
                build_mock.assert_not_called()
                flash_mock.assert_called_once()
                self.assertEqual(flash_mock.call_args.args[0], cached_res.ota_bin)
                self.assertEqual(flash_mock.call_args.kwargs["key"], "ab" * 16)
                self.assertIsNone(flash_mock.call_args.kwargs["authkey"])
                self.assertTrue(flash_mock.call_args.kwargs["skip_handshake"])

                # With -u: ignores cache and pulls latest (watch_stub=None, fetch=True)
                flash_mock.reset_mock()
                cli.main(["upgrade", "-u", "--address", "AA:BB:CC:DD:EE:FF", "--output-dir", str(target)])
                build_mock.assert_called_once()
                self.assertIsNone(build_mock.call_args.kwargs["watch_stub"])
                self.assertTrue(build_mock.call_args.kwargs["fetch"])
                flash_mock.assert_called_once()
                self.assertTrue(flash_mock.call_args.kwargs["skip_handshake"])

    def test_upgrade_falls_back_to_bind_when_ota_key_unsupported(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            cached_res = _write_fake_build(target, stub_version=10, sdk_ref="stub-v10")

            async def fake_detect(_addr=None, _hci=None):
                return 10, None

            async def fake_install(_addr, _ui, _loader):
                return 0xFD

            with (
                mock.patch.object(cli, "_detect_watch_stub", side_effect=fake_detect),
                mock.patch.object(cli, "_prepare_ota_auth", return_value=("cd" * 16, None)),
                mock.patch.object(cli.sdk, "build_merged") as build_mock,
                mock.patch.object(cli, "_run_ota_flash") as flash_mock,
                mock.patch.object(cli, "_install_after_reboot", side_effect=fake_install),
                mock.patch.object(cli.time, "sleep"),
            ):
                cli.main(["upgrade", "--address", "AA:BB:CC:DD:EE:FF", "--output-dir", str(target)])
                build_mock.assert_not_called()
                flash_mock.assert_called_once()
                self.assertEqual(flash_mock.call_args.args[0], cached_res.ota_bin)
                self.assertEqual(flash_mock.call_args.kwargs["authkey"], "cd" * 16)
                self.assertIsNone(flash_mock.call_args.kwargs["key"])
                self.assertFalse(flash_mock.call_args.kwargs["skip_handshake"])
