import os
import struct
import unittest
from unittest import skipUnless

from wp2vis import firmware, paths

try:
    STOCK = paths.stock_app()
except (FileNotFoundError, ImportError, ValueError):
    STOCK = None
HAVE_STOCK = STOCK is not None


def fake_stub(boot=0x1025A0A1, ble=0x1025A0C1, view_proc=0x1025A0E1, view_name=0x1025A100, applist=0x1025A111):
    return b"WP2V" + struct.pack("<IIIIIII", 1, boot, ble, view_proc, view_name, applist, 0)[:24] + bytes(0x100)


class FirmwareTest(unittest.TestCase):
    def test_thumb_bl_known_encoding(self):
        self.assertEqual(firmware.thumb_bl(0x100D34F0, 0x100CC284), bytes.fromhex("f8f7c8fe"))

    def test_fix_acth_roundtrip(self):
        app = bytearray(b"ACTHHTCA" + bytes(0x1F8) + os.urandom(4096))
        firmware.fix_acth(app)
        self.assertEqual(firmware.sum32(app[:0x200]), 0xFFFFFFFF)

    def test_rejects_wrong_magic(self):
        bad = bytearray(fake_stub())
        bad[:4] = b"WP2S"
        with self.assertRaisesRegex(ValueError, "stub header"):
            firmware.add_stub(bytearray(firmware.STUB_OFFSET), bytes(bad))

    @skipUnless(HAVE_STOCK, "needs JX402_V1.0.0.73.bin")
    def test_stub_patch_points(self):
        stub = b"WP2V" + struct.pack("<IIIIII", 1, 0x1025A0A1, 0x1025A0C1, 0x1025A0E1, 0x1025A100, 0x1025A111) + bytes(0x100)
        out = firmware.patch(STOCK, stub)
        firmware.check_acth(out)
        for off in firmware.HEAP_LITERALS:
            self.assertEqual(struct.unpack_from("<I", out, off)[0], firmware.HEAP_NEW)
        self.assertEqual(out[0x25A080:0x25A080 + len(stub)], stub)
        table = struct.unpack_from("<I", out, firmware.VIEW_START_LITERALS[0] - firmware.APP_VBASE)[0]
        end = struct.unpack_from("<I", out, firmware.VIEW_END_LITERALS[0] - firmware.APP_VBASE)[0]
        self.assertEqual((end - table) // 0x18, 162 + 1)  # stock + 0xF1 only
        entry = out[end - 0x18 - firmware.APP_VBASE:end - firmware.APP_VBASE]
        self.assertEqual(struct.unpack_from("<IIIIHHHH", entry),
                         (0x1025A100, 0x1025A0E1, 0, 0, firmware.VISIBILITY_VIEW_ID, 0x102, 466, 466))
        self.assertEqual(struct.unpack_from("<I", out, firmware.APPLIST_LAYOUT - firmware.APP_VBASE)[0], 0x1025A111)
