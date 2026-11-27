import struct
import unittest
import zlib

from wp2vis import install, package


class FakeSession:
    def __init__(self):
        self.stored = None
        self.calls = []

    async def request(self, c1, c2, payload, expect):
        self.calls.append((c2, payload))
        if c2 == install.INFO and payload == bytes([install.STUB_SLOT]):
            return bytes([install.Status.OK]) + struct.pack("<IB", 1, 0)
        if c2 == install.INFO and payload == bytes([install.UI_SLOT]):
            if self.stored is None:
                return bytes([install.Status.OK])
            return bytes([install.Status.OK]) + self.stored[:package.HEADER_SIZE]
        if c2 == install.BEGIN:
            self.buf = bytearray()
            return bytes([install.Status.OK])
        if c2 == install.DATA:
            off = struct.unpack_from("<I", payload)[0]
            assert off == len(self.buf)
            self.buf.extend(payload[4:])
            return bytes([install.Status.OK]) + struct.pack("<I", len(self.buf))
        if c2 == install.END:
            self.stored = bytes(self.buf)
            return bytes([install.Status.OK])
        if c2 == install.DELETE:
            self.stored = None
            return bytes([install.Status.OK])
        raise AssertionError(c2)


class InstallTest(unittest.IsolatedAsyncioTestCase):
    async def test_install_info_remove_roundtrip(self):
        s = FakeSession()
        st = await install.stub(s)
        self.assertEqual((st.version, st.abi_minor), (1, 0))
        self.assertIsNone(await install.info(s))

        pkg = package.pack(b"\x00" * 300, name="menu-visibility", version=2)
        self.assertEqual(len(list(install.chunks(pkg))), 3)
        await install.install(s, pkg)
        hdr = await install.info(s)
        self.assertEqual((hdr.name, hdr.version, hdr.kind), ("menu-visibility", 2, package.KIND_UI))

        await install.remove(s)
        self.assertIsNone(await install.info(s))
