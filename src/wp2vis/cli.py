import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import time
import zlib

from bleak.exc import BleakError

from . import blegatt, firmware, fmc, h4, install, link, package, paths, sdk


def cmd_pack(args):
    image = args.image.read_bytes()
    elf = args.elf.read_bytes()
    entry = package.check_elf(image, elf)
    data = package.pack(image, name=args.name, version=args.version, entry=entry, relocs=package.relocations(elf))
    with args.output.open("xb") as out:
        out.write(data)


def cmd_info(args):
    pkg = package.parse(args.package.read_bytes())
    print(json.dumps({
        "name": pkg.name,
        "version": pkg.version,
        "kind": pkg.kind,
        "abi": pkg.abi,
        "relocs": len(pkg.relocs),
        "entry": pkg.entry,
        "image_size": len(pkg.image),
        "crc32": f"{zlib.crc32(pkg.image):#010x}",
    }, indent=2))


def cmd_firmware(args):
    data = firmware.patch(paths.stock_app(), args.stub.read_bytes())
    with args.output.open("xb") as out:
        out.write(data)


def _edit_xml(path: Path, file_name: str | None = None, **fields: int) -> None:
    path.write_bytes(firmware.ota_xml_set(path.read_bytes().decode(), file_name, **fields).encode())


def ota_image(image: Path, app: bytes, tmp: Path, version_code: int | None = None, temp_only: bool = False) -> Path:
    outer, inner, temp, out = tmp / "outer", tmp / "inner", tmp / "TEMP.bin", tmp / "out.bin"
    paths.fwkit("unpack", image, outer)
    paths.fwkit("unpack", "--no-raw", outer / "raw/TEMP.bin.bin", inner)
    (inner / "parts/app.bin.part").write_bytes(app)
    _edit_xml(inner / "ota.xml", "app.bin", file_size=len(app), orig_size=len(app), checksum=zlib.crc32(app))
    paths.fwkit("pack", inner, temp)
    stored = firmware.xz_chunks(firmware.fix_aota_crc(temp.read_bytes()))
    (outer / "parts/TEMP.bin.part").write_bytes(stored)
    _edit_xml(outer / "ota.xml", "TEMP.bin", file_size=len(stored), orig_size=len(stored), checksum=zlib.crc32(stored))
    if version_code is not None:
        _edit_xml(outer / "ota.xml", version_code=version_code)
    if temp_only:
        hdr = bytearray((outer / "hdr.bin").read_bytes())
        if hdr[0x220:0x228] != b"TEMP.bin":
            raise ValueError("TEMP.bin is not the first AOTA entry after ota.xml")
        struct.pack_into("<I", hdr, 0x0C, 2)
        (outer / "hdr.bin").write_bytes(hdr)
        xml = outer / "ota.xml"
        xml.write_bytes(firmware.ota_xml_only(xml.read_bytes().decode(), "TEMP.bin").encode())
        (outer / "agps.bin").unlink()
    paths.fwkit("pack", outer, out)
    out.write_bytes(firmware.fix_aota_crc(out.read_bytes()))
    return out


def cmd_ota_image(args):
    stock, app = paths.stock_app(), args.app.read_bytes()
    firmware.check_acth(app)
    if app == stock or len(app) < len(stock):
        raise ValueError("app.bin must contain the patched visibility stub")
    with tempfile.TemporaryDirectory() as tmp:
        built = ota_image(paths.firmware(), app, Path(tmp), args.version_code, temp_only=args.temp_only)
        if paths.app_from(built) != app:
            raise ValueError("the rebuilt image does not carry this app.bin")
        print(paths.fwkit("verify", built).strip())
        with args.output.open("xb") as out, built.open("rb") as src:
            shutil.copyfileobj(src, out)


def cmd_nor(args):
    data = firmware.stage_nor(args.nor.read_bytes(), args.app.read_bytes())
    with args.output.open("xb") as out:
        out.write(data)


async def with_watch(args, action):
    transport = blegatt.gatt_over_ble(args.address) if args.hci_port is None else h4.gatt_over_h4(args.hci_port)
    async with transport as gatt:
        session = link.Session()
        await session.connect_preferred(gatt, allow_bind=True)
        return await action(session)


async def _detect_watch_stub(address: str | None = None, hci_port: int | None = None) -> tuple[int | None, str | None]:
    transport = blegatt.gatt_over_ble(address) if address is not None or hci_port is None else h4.gatt_over_h4(hci_port)
    try:
        async with transport as gatt:
            session = link.Session()
            await session.connect_preferred(gatt, allow_bind=False)
            return (await install.stub(session)).version, None
    except (TimeoutError, ValueError) as error:
        if "no session" in str(error) or isinstance(error, TimeoutError):
            return None, None
        raise


async def _prepare_ota_auth(address: str | None) -> tuple[str | None, str | None]:
    """Prefer ephemeral RAM session key via Channel K (0x90A9) so Nothing X pairing stays untouched.
    Falls back to 0x8047 bind only when the running firmware does not yet support 0x90A9."""
    ota_key = os.urandom(16)
    try:
        async with blegatt.gatt_over_ble(address) as gatt:
            session = link.Session()
            used_k = await session.connect_preferred(gatt, allow_bind=True)
            if used_k and await install.set_ota_key(session, ota_key):
                return None, ota_key.hex()
            if session.authkey:
                return session.authkey.hex(), None
            await session._bind_after_attach()
            return (session.authkey.hex() if session.authkey else None), None
    except (TimeoutError, ValueError):
        return None, None


def _run_ota_flash(image: Path, *, address: str | None = None, authkey: str | None = None,
                   key: str | None = None, skip_handshake: bool = False,
                   dry_run: bool = False, stop_after_a040: bool = False,
                   pace: float = 0.0, pipeline: int = 4) -> None:
    from cmf_watch_utils import ota_client

    class _ChannelKOta(ota_client.Ota):
        async def handshake(self):
            self.key = bytes.fromhex(self.args.key)
            self.log("using Channel K ephemeral OTA session key (phone pairing preserved)")

    ns = argparse.Namespace(
        image=str(image),
        address=address,
        authkey=authkey,
        key=key,
        version="0100005a",
        ota_write=ota_client.OTA_SVC,
        idle_timeout=120.0,
        pace=pace,
        pipeline=pipeline,
        dry_run=dry_run,
        stop_after_a040=stop_after_a040,
        verbose=False,
    )
    ota = _ChannelKOta(ns) if skip_handshake else ota_client.Ota(ns)
    asyncio.run(ota.run())
    if not dry_run and not stop_after_a040 and not ota.end_sent:
        raise ValueError("OTA transfer did not complete with 0x9041 END")


async def _install_after_reboot(address: str | None, ui_data: bytes, loader_data: bytes | None,
                                wait_seconds: float = 90.0) -> int:
    deadline = time.monotonic() + wait_seconds
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            async with blegatt.gatt_over_ble(address, timeout=15.0) as gatt:
                session = link.Session()
                await session.connect_preferred(gatt, allow_bind=True)
                if loader_data is not None:
                    await install.upload(session, install.UI_SLOT, loader_data)
                return await install.install(session, ui_data)
        except (BleakError, OSError, TimeoutError, ValueError) as err:
            last_err = err
            await asyncio.sleep(3.0)
    raise TimeoutError(f"watch did not reconnect after OTA reboot: {last_err}")


def cmd_fmc(args):
    fw = fmc.fetch_latest()
    print(json.dumps({
        "version": fw.version,
        "stub": fw.stub,
        "tag": fw.tag,
        "base": fw.base,
        "source": fw.source,
        "updated": fw.updated,
        "image": fw.image,
    }, indent=2))


def cmd_build(args):
    watch_stub = None
    repo_url = sdk.SDK_REPO_URL
    fmc_fw = fmc.fetch_latest() if args.fmc else None
    version_code = args.version_code
    if fmc_fw is not None:
        watch_stub = fmc_fw.stub
        repo_url = fmc_fw.source
        if version_code is None:
            version_code = 0x10000 + fmc_fw.stub
    if args.address or args.hci_port:
        watch_stub, _ = asyncio.run(_detect_watch_stub(args.address, args.hci_port))
    res = sdk.build_merged(
        output_dir=args.output_dir,
        sdk_ref=args.sdk_ref,
        watch_stub=watch_stub,
        repo_url=repo_url,
        fetch=not args.no_fetch,
        weak=args.weak,
        motor=args.motor,
        version_code=version_code,
        temp_only=args.temp_only,
        ui_version=args.ui_version,
    )
    nor_out = None
    if args.nor:
        nor_path = args.output_dir / "nor-vis.bin"
        nor_path.write_bytes(firmware.stage_nor(args.nor.read_bytes(), res.app_bin.read_bytes()))
        nor_out = str(nor_path)
    out = {
        "sdk_ref": res.sdk_ref,
        "sdk_commit": res.sdk_commit,
        "stub_version": res.stub_version,
        "app_bin": str(res.app_bin),
        "ota_bin": str(res.ota_bin),
        "ui_pkg": str(res.ui_pkg),
        "loader_pkg": str(res.loader_pkg),
        "nor": nor_out,
    }
    if fmc_fw is not None:
        out["fmc_version"] = fmc_fw.version
        out["release_tag"] = fmc_fw.tag
    print(json.dumps(out, indent=2))


def _flash_ota_with_auth(
    image: Path,
    *,
    address: str | None = None,
    authkey: str | None = None,
    key: str | None = None,
    dry_run: bool = False,
    stop_after_a040: bool = False,
    pace: float = 0.0,
    pipeline: int = 4,
) -> bool:
    """Prepare OTA auth (preferring Channel K + 0x90A9 to keep Nothing X paired) and flash OTA."""
    skip_handshake = key is not None and not authkey
    if not authkey and not key:
        authkey, key = asyncio.run(_prepare_ota_auth(address))
        skip_handshake = key is not None
        if not skip_handshake:
            print(
                "Note: watch firmware lacks 0x90A9; using one-time pairing bind for this OTA. "
                "Future upgrades on the new firmware will preserve phone pairing.",
                file=sys.stderr,
            )
    _run_ota_flash(
        image,
        address=address,
        authkey=authkey,
        key=key,
        skip_handshake=skip_handshake,
        dry_run=dry_run,
        stop_after_a040=stop_after_a040,
        pace=pace,
        pipeline=pipeline,
    )
    return skip_handshake


def cmd_flash(args):
    if not args.image.is_file():
        raise FileNotFoundError(f"firmware image not found: {args.image}")
    ui_data = None
    if args.ui is not None:
        if not args.ui.is_file():
            raise FileNotFoundError(f"visibility UI package not found: {args.ui}")
        ui_data = args.ui.read_bytes()
    pairing_preserved = _flash_ota_with_auth(
        args.image,
        address=args.address,
        authkey=args.authkey,
        key=args.key,
        dry_run=args.dry_run,
        stop_after_a040=args.stop_after_a040,
        pace=args.pace,
        pipeline=args.pipeline,
    )
    if args.dry_run or args.stop_after_a040:
        return
    slot = None
    if ui_data is not None:
        time.sleep(8.0)
        slot = asyncio.run(_install_after_reboot(args.address, ui_data, None))
    print(json.dumps({
        "flashed": True,
        "pairing_preserved": pairing_preserved,
        "image": str(args.image),
        "ui_slot": None if slot is None else hex(slot),
    }, indent=2))


def cmd_upgrade(args):
    watch_stub, _ = asyncio.run(_detect_watch_stub(args.address))
    res = None
    if not args.update:
        res = sdk.find_cached_build(
            output_dir=args.output_dir,
            watch_stub=watch_stub,
            sdk_ref=args.sdk_ref,
            weak=args.weak,
            motor=args.motor,
            version_code=args.version_code,
            ui_version=args.ui_version,
        )
    if res is None:
        res = sdk.build_merged(
            output_dir=args.output_dir,
            sdk_ref=args.sdk_ref,
            watch_stub=None if args.update else watch_stub,
            fetch=True if args.update else not args.no_fetch,
            weak=args.weak,
            motor=args.motor,
            version_code=args.version_code,
            ui_version=args.ui_version,
        )
    else:
        print(f"Using cached build for stub {res.stub_version} ({res.sdk_commit[:7]})", file=sys.stderr)
    skip_handshake = _flash_ota_with_auth(
        res.ota_bin,
        address=args.address,
        authkey=args.authkey,
        key=args.key,
        dry_run=args.dry_run,
        stop_after_a040=args.stop_after_a040,
        pace=args.pace,
        pipeline=args.pipeline,
    )
    if args.dry_run or args.stop_after_a040:
        return
    time.sleep(8.0)
    loader_data = res.loader_pkg.read_bytes() if args.with_loader else None
    slot = asyncio.run(_install_after_reboot(args.address, res.ui_pkg.read_bytes(), loader_data))
    print(json.dumps({
        "upgraded": True,
        "updated": args.update,
        "cached": res.cached,
        "pairing_preserved": skip_handshake,
        "sdk_ref": res.sdk_ref,
        "sdk_commit": res.sdk_commit,
        "stub_version": res.stub_version,
        "ui_slot": hex(slot),
        "loader_updated": args.with_loader,
    }, indent=2))


def cmd_install(args):
    data = args.package.read_bytes()
    slot = asyncio.run(with_watch(args, lambda s: install.install(s, data)))
    print(json.dumps({"installed": "V", "slot": hex(slot)}))


def cmd_remove(args):
    slot = asyncio.run(with_watch(args, install.remove))
    print(json.dumps({"removed": "V", "slot": hex(slot)}))


def cmd_status(args):
    async def both(s):
        st = await install.stub(s)
        try:
            slot = await install.detect_slot(s)
            ui = await install.info(s, slot)
        except ValueError:
            slot, ui = None, None
        return st, slot, ui

    stub, slot, ui = asyncio.run(with_watch(args, both))
    print(json.dumps({
        "stub": {"version": stub.version, "abi_minor": stub.abi_minor},
        "visibility_slot": None if slot is None else hex(slot),
        "ui": None if ui is None else {"name": ui.name, "version": ui.version, "kind": ui.kind},
    }))


def cmd_scan(args):
    found = asyncio.run(blegatt.scan(args.timeout))
    print(json.dumps({"devices": [
        {"name": name, "rssi": rssi, "address": address if args.show_address else "<redacted>"}
        for name, rssi, address in found]}))


def parser():
    top = argparse.ArgumentParser(prog="wp2vis")
    commands = top.add_subparsers(dest="command", required=True)

    pack = commands.add_parser("pack", help="Wrap vis-ui.bin in a WP2 visibility package")
    pack.add_argument("image", type=Path)
    pack.add_argument("--name", default="menu-visibility")
    pack.add_argument("--version", type=int, default=1)
    pack.add_argument("--output", type=Path, required=True)
    pack.add_argument("--elf", type=Path, required=True)
    pack.set_defaults(handler=cmd_pack)

    info = commands.add_parser("info", help="Validate a package and print its header")
    info.add_argument("package", type=Path)
    info.set_defaults(handler=cmd_info)

    fw = commands.add_parser("firmware", help="Patch stock app.bin with standalone vis-stub")
    fw.add_argument("--stub", type=Path, required=True)
    fw.add_argument("--output", type=Path, required=True)
    fw.set_defaults(handler=cmd_firmware)

    ota = commands.add_parser("ota-image", help="Full or temp OTA image carrying a patched app.bin")
    ota.add_argument("--app", type=Path, required=True)
    ota.add_argument("--output", type=Path, required=True)
    ota.add_argument("--version-code", type=lambda s: int(s, 0), metavar="N")
    ota.add_argument("--temp-only", action="store_true")
    ota.set_defaults(handler=cmd_ota_image)

    nor = commands.add_parser("nor", help="Put a patched app.bin into a NOR image")
    nor.add_argument("nor", type=Path)
    nor.add_argument("--app", type=Path, required=True)
    nor.add_argument("--output", type=Path, required=True)
    nor.set_defaults(handler=cmd_nor)

    fmc_cmd = commands.add_parser("fmc", help="Show the latest patched firmware record from FMC community")
    fmc_cmd.set_defaults(handler=cmd_fmc)

    build = commands.add_parser(
        "build",
        help="Build merged fw-vis.bin + vis-ui.wp2app from cmf-watch-sdk git (preserving all stub features)",
    )
    build.add_argument("--fmc", action="store_true", help="Match the latest firmware version/stub published on FMC")
    build.add_argument("--sdk-ref", help="Git ref in cmf-watch-sdk (default: match watch stub or main)")
    build.add_argument("--no-fetch", action="store_true", help="Do not run git fetch on cmf-watch-sdk")
    build.add_argument("--address", help="Query watch BLE address to match its installed stub version")
    build.add_argument("--hci-port", type=int, help="Query emulator H4 port to match its stub version")
    build.add_argument("--weak", type=int, default=350, metavar="PERMILLE", help="Weak vibration permille (default 350)")
    build.add_argument("--motor", type=int, default=1000, metavar="PERMILLE", help="Motor scale permille (default 1000)")
    build.add_argument("--version-code", type=lambda s: int(s, 0), metavar="N")
    build.add_argument("--temp-only", action="store_true")
    build.add_argument("--ui-version", type=int, default=1)
    build.add_argument("--output-dir", type=Path, default=Path("target"))
    build.add_argument("--nor", type=Path, help="Optional stock NOR image to also emit target/nor-vis.bin")
    build.set_defaults(handler=cmd_build)

    for cmd_name, fn, help_text in (
        ("flash", cmd_flash, "Flash an OTA firmware image over BLE using cmf-watch-utils"),
        ("upgrade", cmd_upgrade, "Detect watch stub, build merged firmware from git, flash OTA, and install vis-ui"),
    ):
        sub = commands.add_parser(cmd_name, help=help_text)
        if cmd_name == "flash":
            sub.add_argument("--image", type=Path, default=Path("target/fw-vis.bin"))
            sub.add_argument("--ui", type=Path, help="Optional vis-ui.wp2app package to install after OTA reboot")
        else:
            sub.add_argument("-u", "--update", action="store_true",
                             help="Pull and build the latest firmware instead of matching the watch's current stub or cached build")
            sub.add_argument("--sdk-ref", help="Git ref in cmf-watch-sdk (default: match watch stub, or latest with -u)")
            sub.add_argument("--no-fetch", action="store_true")
            sub.add_argument("--weak", type=int, default=350, metavar="PERMILLE")
            sub.add_argument("--motor", type=int, default=1000, metavar="PERMILLE")
            sub.add_argument("--version-code", type=lambda s: int(s, 0), metavar="N")
            sub.add_argument("--ui-version", type=int, default=1)
            sub.add_argument("--output-dir", type=Path, default=Path("target"))
            sub.add_argument("--with-loader", action="store_true", help="Also upload loader.wp2app after OTA reboot")
        sub.add_argument("--address", help="Watch BLE address")
        sub.add_argument("--authkey", help="16-byte hex authkey override")
        sub.add_argument("--key", help="16-byte hex session key override")
        sub.add_argument("--pace", type=float, default=0.0)
        sub.add_argument("--pipeline", type=int, default=4)
        sub.add_argument("--dry-run", action="store_true")
        sub.add_argument("--stop-after-a040", action="store_true")
        sub.set_defaults(handler=fn)

    for name, fn, help_text in (
        ("install", cmd_install, "Install or update vis-ui package over BLE/H4"),
        ("remove", cmd_remove, "Remove vis-ui package from NAND"),
        ("status", cmd_status, "Query stub version and installed UI package"),
    ):
        sub = commands.add_parser(name, help=help_text)
        target = sub.add_mutually_exclusive_group()
        target.add_argument("--hci-port", type=int)
        target.add_argument("--address")
        if name == "install":
            sub.add_argument("package", type=Path)
        sub.set_defaults(handler=fn)

    scan = commands.add_parser("scan", help="List nearby CMF watches")
    scan.add_argument("--timeout", type=float, default=5.0)
    scan.add_argument("--show-address", action="store_true")
    scan.set_defaults(handler=cmd_scan)
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        args.handler(args)
    except (BleakError, OSError, TimeoutError, ValueError, FileNotFoundError) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
