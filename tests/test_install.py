import struct
import unittest
import zlib

from wp2vis import install, package


class FakeSession:
    def __init__(self, *, stub_ver=(1, 0), supports_vis_slot=False):
        self.stub_ver = stub_ver
        self.supports_vis_slot = supports_vis_slot
        self.stored = {}
        self.calls = []

    async def request(self, c1, c2, payload, expect):
        self.calls.append((c2, payload))
        if c2 == install.INFO and payload == bytes([install.STUB_SLOT]):
            return bytes([install.Status.OK]) + struct.pack("<IB", *self.stub_ver)
        if c2 == install.INFO:
            slot = payload[0]
            if slot == install.VIS_SLOT and not self.supports_vis_slot:
                return bytes([install.Status.BAD_REQUEST])
            if slot not in self.stored:
                return bytes([install.Status.OK])
            return bytes([install.Status.OK]) + self.stored[slot][:package.HEADER_SIZE]
        if c2 == install.BEGIN:
            self.xfer_slot = payload[0]
            self.buf = bytearray()
            return bytes([install.Status.OK])
        if c2 == install.DATA:
            off = struct.unpack_from("<I", payload)[0]
            assert off == len(self.buf)
            self.buf.extend(payload[4:])
            return bytes([install.Status.OK]) + struct.pack("<I", len(self.buf))
        if c2 == install.END:
            self.stored[self.xfer_slot] = bytes(self.buf)
            return bytes([install.Status.OK])
        if c2 == install.DELETE:
            self.stored.pop(payload[0], None)
            return bytes([install.Status.OK])
        raise AssertionError(c2)


class InstallTest(unittest.IsolatedAsyncioTestCase):
    async def test_install_info_remove_legacy_stub(self):
        s = FakeSession(stub_ver=(1, 0), supports_vis_slot=False)
        st = await install.stub(s)
        self.assertEqual((st.version, st.abi_minor), (1, 0))
        self.assertIsNone(await install.info(s))

        pkg = package.pack(b"\x00" * 300, name="menu-visibility", version=2)
        self.assertEqual(len(list(install.chunks(pkg))), 3)
        slot = await install.install(s, pkg)
        self.assertEqual(slot, install.UI_SLOT)
        hdr = await install.info(s)
        self.assertEqual((hdr.name, hdr.version, hdr.kind), ("menu-visibility", 2, package.KIND_UI))

        await install.remove(s)
        self.assertIsNone(await install.info(s))

    async def test_install_uses_vis_slot_on_merged_wp2_stub(self):
        s = FakeSession(stub_ver=(10, 3), supports_vis_slot=True)
        s.stored[install.UI_SLOT] = package.pack(b"\x00" * 64, name="loader", version=1)
        pkg = package.pack(b"\x00" * 300, name="menu-visibility", version=5)
        slot = await install.install(s, pkg)
        self.assertEqual(slot, install.VIS_SLOT)
        self.assertIn(install.UI_SLOT, s.stored)
        hdr = await install.info(s)
        self.assertEqual((hdr.name, hdr.version), ("menu-visibility", 5))
        await install.remove(s)
        self.assertIsNone(await install.info(s))
        self.assertIn(install.UI_SLOT, s.stored)

    async def test_refuses_plain_wp2_stub_without_clobbering_loader(self):
        s = FakeSession(stub_ver=(10, 3), supports_vis_slot=False)
        pkg = package.pack(b"\x00" * 300, name="menu-visibility", version=1)
        with self.assertRaisesRegex(ValueError, "wp2vis upgrade"):
            await install.install(s, pkg)
        self.assertEqual(s.stored, {})
