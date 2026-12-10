import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from wp2vis import cli

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "flash-release.py"


def _load_flash_release():
    spec = importlib.util.spec_from_file_location("flash_release", SCRIPT_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class ReleaseFlashTest(unittest.TestCase):
    def test_cli_flash_with_ui_preserves_pairing_and_installs_after_reboot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fw = root / "fw-vis.bin"
            ui = root / "vis-ui.wp2app"
            fw.write_bytes(b"FW")
            ui.write_bytes(b"UI")

            async def fake_install(_addr, ui_data, loader_data):
                self.assertEqual(ui_data, b"UI")
                self.assertIsNone(loader_data)
                return 0xFD

            out = io.StringIO()
            with (
                mock.patch.object(cli, "_prepare_ota_auth", return_value=(None, "aa" * 16)),
                mock.patch.object(cli, "_run_ota_flash") as flash_mock,
                mock.patch.object(cli, "_install_after_reboot", side_effect=fake_install),
                mock.patch.object(cli.time, "sleep"),
                mock.patch("sys.stdout", out),
            ):
                cli.main(["flash", "--image", str(fw), "--ui", str(ui), "--address", "AA:BB:CC:DD:EE:FF"])

            flash_mock.assert_called_once()
            self.assertTrue(flash_mock.call_args.kwargs["skip_handshake"])
            self.assertEqual(flash_mock.call_args.kwargs["key"], "aa" * 16)
            summary = json.loads(out.getvalue())
            self.assertEqual(summary["ui_slot"], "0xfd")
            self.assertTrue(summary["pairing_preserved"])

    def test_cli_flash_rejects_missing_ui_before_ota(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fw = root / "fw-vis.bin"
            fw.write_bytes(b"FW")
            with mock.patch.object(cli, "_run_ota_flash") as flash_mock:
                with self.assertRaises(SystemExit) as cm:
                    cli.main(["flash", "--image", str(fw), "--ui", str(root / "missing.wp2app")])
            self.assertEqual(cm.exception.code, 1)
            flash_mock.assert_not_called()

    def test_flash_release_uses_local_assets_when_present(self):
        mod = _load_flash_release()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fw = root / "fw-vis.bin"
            ui = root / "vis-ui.wp2app"
            fw.write_bytes(b"FW")
            ui.write_bytes(b"UI")

            with (
                mock.patch.object(mod, "download_asset") as dl_mock,
                mock.patch.object(mod.cli, "main") as cli_mock,
                mock.patch.object(mod, "SCRIPT_DIR", root),
                mock.patch("pathlib.Path.cwd", return_value=root),
            ):
                rc = mod.main(["--address", "11:22:33:44:55:66"])

            self.assertEqual(rc, 0)
            dl_mock.assert_not_called()
            cli_mock.assert_called_once_with([
                "flash",
                "--image",
                str(fw),
                "--ui",
                str(ui),
                "--address",
                "11:22:33:44:55:66",
            ])

    def test_flash_release_downloads_tagged_assets_and_runs_ui_only(self):
        mod = _load_flash_release()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            seen_urls = []

            class FakeResp(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            def fake_urlopen(req, timeout=60.0):
                seen_urls.append(req.full_url)
                return FakeResp(b"PKG")

            with (
                mock.patch.object(mod.urllib.request, "urlopen", side_effect=fake_urlopen),
                mock.patch.object(mod.cli, "main") as cli_mock,
                mock.patch.object(mod, "SCRIPT_DIR", root),
                mock.patch.object(mod, "REPO_ROOT", root),
                mock.patch("pathlib.Path.cwd", return_value=root),
            ):
                rc = mod.main(["--tag", "1.0.0.73-wp2.14-patched", "--ui-only"])

            self.assertEqual(rc, 0)
            self.assertEqual(
                seen_urls,
                ["https://github.com/ztype764/cmf-watch-menu-visibility/releases/download/1.0.0.73-wp2.14-patched/vis-ui.wp2app"],
            )
            cli_mock.assert_called_once_with(["install", str(root / "vis-ui.wp2app")])

    def test_flash_release_scan_forwards_to_cli(self):
        mod = _load_flash_release()
        with mock.patch.object(mod.cli, "main") as cli_mock:
            rc = mod.main(["--scan"])
        self.assertEqual(rc, 0)
        cli_mock.assert_called_once_with(["scan", "--show-address"])
