#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "wp2vis @ https://github.com/ztype764/cmf-watch-menu-visibility/archive/refs/heads/master.tar.gz",
#   "cmf-watch-utils @ https://github.com/freethinkel/cmf-watch-utils/archive/0f768dc371dbb15a09ec34c4189e128c83f22e74.tar.gz",
#   "cmf-watch-fwkit @ https://github.com/freethinkel/cmf-watch-utils/archive/0f768dc371dbb15a09ec34c4189e128c83f22e74.tar.gz#subdirectory=tooling",
# ]
# ///
"""Flash a pre-built CMF Watch Pro 2 Menu Visibility release (fw-vis.bin + vis-ui.wp2app)."""

from __future__ import annotations

import argparse
from pathlib import Path
import shutil
import sys
import urllib.request

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if (REPO_ROOT / "src" / "wp2vis").is_dir():
    sys.path.insert(0, str(REPO_ROOT / "src"))

from wp2vis import cli  # noqa: E402

REPO = "ztype764/cmf-watch-menu-visibility"
FW_ASSET = "fw-vis.bin"
UI_ASSET = "vis-ui.wp2app"


def release_download_url(asset: str, tag: str | None = None) -> str:
    """Return the direct GitHub Release asset URL for a tag or the latest release."""
    if tag and tag != "latest":
        return f"https://github.com/{REPO}/releases/download/{tag}/{asset}"
    return f"https://github.com/{REPO}/releases/latest/download/{asset}"


def download_asset(asset: str, dest: Path, *, tag: str | None = None, timeout: float = 60.0) -> Path:
    """Download a release asset atomically to dest."""
    url = release_download_url(asset, tag)
    print(f"Downloading {asset} from {url} ...", file=sys.stderr)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "wp2vis-flash-release"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, tmp.open("wb") as out:
            shutil.copyfileobj(resp, out)
        tmp.replace(dest)
    except Exception:
        tmp.unlink(missing_ok=True)
        raise
    return dest


def resolve_asset(
    explicit: Path | None,
    asset: str,
    *,
    tag: str | None = None,
    search_dirs: tuple[Path, ...] | None = None,
    download_dir: Path | None = None,
) -> Path:
    """Locate a release asset locally or download it from GitHub Releases."""
    if explicit is not None:
        if not explicit.is_file():
            raise FileNotFoundError(f"asset not found: {explicit}")
        return explicit
    dirs = search_dirs or (SCRIPT_DIR, Path.cwd())
    if tag is None:
        for base in dirs:
            candidate = base / asset
            if candidate.is_file():
                return candidate
    target_dir = download_dir or (REPO_ROOT / "target" if (REPO_ROOT / "src" / "wp2vis").is_dir() else dirs[0])
    return download_asset(asset, target_dir / asset, tag=tag)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="flash-release.py",
        description="Flash CMF Watch Pro 2 firmware + Menu Visibility UI from a GitHub release.",
    )
    p.add_argument("--address", help="Watch BLE address (auto-scans for 'CMF Watch Pro 2' if omitted)")
    p.add_argument("--scan", action="store_true", help="Scan for nearby CMF watches and print BLE addresses")
    p.add_argument("--tag", help="Download assets from this GitHub release tag (default: latest release if missing locally)")
    p.add_argument("--image", type=Path, help=f"Path to {FW_ASSET} (default: next to script / CWD, or downloaded)")
    p.add_argument("--ui", type=Path, help=f"Path to {UI_ASSET} (default: next to script / CWD, or downloaded)")
    p.add_argument("--ui-only", action="store_true", help=f"Only install {UI_ASSET} to slot 0xFA (or 0xFD on <stub 15) (skip firmware OTA)")
    p.add_argument("--authkey", help="16-byte hex authkey override")
    p.add_argument("--key", help="16-byte hex session key override")
    p.add_argument("--pace", type=float, default=0.0)
    p.add_argument("--pipeline", type=int, default=4)
    p.add_argument("--dry-run", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.scan:
        cli.main(["scan", "--show-address"])
        return 0

    ui_path = resolve_asset(args.ui, UI_ASSET, tag=args.tag)
    if args.ui_only:
        cmd = ["install"]
        if args.address:
            cmd.extend(["--address", args.address])
        cmd.append(str(ui_path))
        cli.main(cmd)
        return 0

    fw_path = resolve_asset(args.image, FW_ASSET, tag=args.tag)
    cmd = ["flash", "--image", str(fw_path), "--ui", str(ui_path)]
    if args.address:
        cmd.extend(["--address", args.address])
    if args.authkey:
        cmd.extend(["--authkey", args.authkey])
    if args.key:
        cmd.extend(["--key", args.key])
    if args.pace:
        cmd.extend(["--pace", str(args.pace)])
    if args.pipeline != 4:
        cmd.extend(["--pipeline", str(args.pipeline)])
    if args.dry_run:
        cmd.append("--dry-run")
    cli.main(cmd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
