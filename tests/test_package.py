import struct
import unittest

from wp2vis import package


class PackageTest(unittest.TestCase):
    def test_round_trip(self):
        image = b"\x00\xbf" * 8
        relocs = [0, 4, 12]
        raw = package.pack(image, name="menu-visibility", version=3, entry=0, relocs=relocs)
        pkg = package.parse(raw)
        self.assertEqual(pkg.name, "menu-visibility")
        self.assertEqual(pkg.version, 3)
        self.assertEqual(pkg.kind, package.KIND_UI)
        self.assertEqual(pkg.image, image)
        self.assertEqual(pkg.relocs, tuple(relocs))

    def test_header_crc_checked(self):
        raw = bytearray(package.pack(b"\x00" * 16))
        raw[0x20] ^= 1
        with self.assertRaisesRegex(ValueError, "header CRC"):
            package.parse(bytes(raw))

    def test_body_crc_checked(self):
        raw = bytearray(package.pack(b"\x00" * 16))
        raw[-1] ^= 1
        with self.assertRaisesRegex(ValueError, "image CRC"):
            package.parse(bytes(raw))

    def test_relocs_strictly_increase(self):
        with self.assertRaisesRegex(ValueError, "relocation"):
            package.pack(b"\x00" * 16, relocs=[4, 4])

    def test_reserved_must_be_zero(self):
        raw = bytearray(package.pack(b"\x00" * 16))
        struct.pack_into("<I", raw, 0x38, 1)
        with self.assertRaisesRegex(ValueError, "reserved"):
            package.parse(bytes(raw))
