import argparse
import asyncio
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import zlib

from bleak.exc import BleakError

from . import blegatt, firmware, h4, install, link, package, paths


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
    transport = blegatt.gatt_over_ble(args.address) if args.address else h4.gatt_over_h4(args.hci_port)
    async with transport as gatt:
        session = link.Session()
        await session.handshake(gatt)
        return await action(session)


def cmd_install(args):
    data = args.package.read_bytes()
    asyncio.run(with_watch(args, lambda s: install.install(s, data)))
    print(json.dumps({"installed": "V"}))


def cmd_remove(args):
    asyncio.run(with_watch(args, install.remove))
    print(json.dumps({"removed": "V"}))


def cmd_status(args):
    async def both(s):
        return await install.stub(s), await install.info(s)

    stub, ui = asyncio.run(with_watch(args, both))
    print(json.dumps({
        "stub": {"version": stub.version, "abi_minor": stub.abi_minor},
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

    fw = commands.add_parser("firmware", help="Patch stock app.bin with vis-stub")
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

    for name, fn, help_text in (
        ("install", cmd_install, "Install or update vis-ui package over BLE/H4"),
        ("remove", cmd_remove, "Remove vis-ui package from NAND"),
        ("status", cmd_status, "Query stub version and installed UI package"),
    ):
        sub = commands.add_parser(name, help=help_text)
        target = sub.add_mutually_exclusive_group(required=True)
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
