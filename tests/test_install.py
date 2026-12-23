import struct
import unittest
from unittest import mock

from wp2vis import install, link, package


class FakeSession:
    def __init__(
        self,
        *,
        stub_ver=(1, 0),
        supports_vis_slot=False,
        supports_legacy_vis_slot=False,
        supports_ota_key=True,
    ):
        self.stub_ver = stub_ver
        self.supports_vis_slot = supports_vis_slot
        self.supports_legacy_vis_slot = supports_legacy_vis_slot
        self.supports_ota_key = supports_ota_key
        self.ota_key = None
        self.stored = {}
        self.calls = []

    async def request(self, c1, c2, payload, expect, **_kwargs):
        self.calls.append((c2, payload))
        if c2 == install.INFO and payload == bytes([install.STUB_SLOT]):
            return bytes([install.Status.OK]) + struct.pack("<IB", *self.stub_ver)
        if c2 == install.OTA_KEY:
            if not self.supports_ota_key:
                raise TimeoutError()
            self.ota_key = payload
            return bytes([install.Status.OK])
        if c2 == install.INFO:
            slot = payload[0]
            if slot == install.VIS_SLOT and not self.supports_vis_slot:
                return bytes([install.Status.BAD_REQUEST])
            if slot == install.LEGACY_VIS_SLOT and not self.supports_legacy_vis_slot:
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

    async def test_detect_slot_supports_legacy_vis_slot_under_stub15_only(self):
        legacy = FakeSession(stub_ver=(13, 0), supports_vis_slot=False, supports_legacy_vis_slot=True)
        self.assertEqual(await install.detect_slot(legacy), install.LEGACY_VIS_SLOT)

        plain_v32 = FakeSession(stub_ver=(32, 3), supports_vis_slot=False, supports_legacy_vis_slot=True)
        with self.assertRaisesRegex(ValueError, "wp2vis upgrade"):
            await install.detect_slot(plain_v32)

    async def test_refuses_plain_wp2_stub_without_clobbering_loader(self):
        s = FakeSession(stub_ver=(10, 3), supports_vis_slot=False)
        pkg = package.pack(b"\x00" * 300, name="menu-visibility", version=1)
        with self.assertRaisesRegex(ValueError, "wp2vis upgrade"):
            await install.install(s, pkg)
        self.assertEqual(s.stored, {})

    async def test_set_ota_key_ok_and_timeout(self):
        s = FakeSession(stub_ver=(11, 0), supports_vis_slot=True, supports_ota_key=True)
        self.assertTrue(await install.set_ota_key(s, b"\x42" * 16))
        self.assertEqual(s.ota_key, b"\x42" * 16)

        old = FakeSession(stub_ver=(10, 0), supports_vis_slot=True, supports_ota_key=False)
        self.assertFalse(await install.set_ota_key(old, b"\x42" * 16))

    async def test_connect_preferred_uses_channel_k_without_bind(self):
        s = link.Session()
        secret = "11" * 16
        with (
            mock.patch.object(s, "attach") as attach_mock,
            mock.patch.object(s, "_shell_value", return_value=secret),
            mock.patch.object(s, "request", return_value=b"\x00" + struct.pack("<IB", 11, 0)) as req_mock,
            mock.patch.object(s, "_bind_after_attach") as bind_mock,
        ):
            async def fake_attach(gatt):
                s.gatt = gatt
            attach_mock.side_effect = fake_attach
            used_channel_k = await s.connect_preferred(object())
            self.assertTrue(used_channel_k)
            self.assertEqual(s.key, bytes.fromhex(secret))
            req_mock.assert_awaited_once()
            bind_mock.assert_not_called()

    async def test_connect_preferred_falls_back_to_bind_on_timeout(self):
        s = link.Session()
        secret = "22" * 16
        with (
            mock.patch.object(s, "attach") as attach_mock,
            mock.patch.object(s, "_shell_value", return_value=secret),
            mock.patch.object(s, "request", side_effect=TimeoutError()),
            mock.patch.object(s, "_bind_after_attach") as bind_mock,
        ):
            async def fake_attach(gatt):
                s.gatt = gatt
            attach_mock.side_effect = fake_attach
            used_channel_k = await s.connect_preferred(object())
            self.assertFalse(used_channel_k)
            bind_mock.assert_awaited_once()
