from collections.abc import Iterator
from dataclasses import dataclass
import enum
import struct
import zlib

from . import package
from .link import SYSTEM

MAX_DATA = 128
VIS_SLOT = 0xFA
LEGACY_VIS_SLOT = 0xFD
STUB_SLOT = 0xFE
UI_SLOT = 0xFF
INFO, BEGIN, DATA, END, DELETE, OTA_KEY = 0x90A0, 0x90A1, 0x90A2, 0x90A3, 0x90A4, 0x90A9


class Status(enum.IntEnum):
    OK = 0
    BAD_REQUEST = 1
    IO = 2
    SEQUENCE = 3
    CRC = 4
    BUSY = 5
    INVALID = 6


@dataclass(frozen=True)
class Header:
    name: str
    version: int
    kind: int
    abi_minor: int


def chunks(data: bytes) -> Iterator[tuple[int, bytes]]:
    for offset in range(0, len(data), MAX_DATA):
        yield offset, data[offset:offset + MAX_DATA]


async def _call(s, c2: int, payload: bytes) -> bytes:
    reply = await s.request(SYSTEM, c2, payload, c2 | 0xA000)
    if not reply:
        raise ValueError("empty reply")
    if reply[0] != Status.OK:
        try:
            name = Status(reply[0]).name
        except ValueError:
            name = f"status {reply[0]}"
        raise ValueError(f"watch refused command {c2:#06x}: {name}")
    return reply[1:]


async def detect_slot(s) -> int:
    """Use slot 0xFA on merged wp2-stub firmware (falling back to 0xFD on <stub 15); 0xFF only on standalone vis-stub."""
    reply = await s.request(SYSTEM, INFO, bytes([VIS_SLOT]), INFO | 0xA000)
    if reply[:1] == bytes([Status.OK]):
        return VIS_SLOT
    st = await stub(s)
    if st.version < 15:
        legacy = await s.request(SYSTEM, INFO, bytes([LEGACY_VIS_SLOT]), INFO | 0xA000)
        if legacy[:1] == bytes([Status.OK]):
            return LEGACY_VIS_SLOT
    if st.version >= 2 or (st.abi_minor or 0) > 0:
        raise ValueError(
            f"watch runs wp2-stub v{st.version} without Menu Visibility support; run `wp2vis upgrade` first"
        )
    return UI_SLOT


async def info(s, slot: int | None = None) -> Header | None:
    if slot is None:
        slot = await detect_slot(s)
    raw = await _call(s, INFO, bytes([slot]))
    if not raw:
        return None
    if len(raw) != package.HEADER_SIZE:
        raise ValueError(f"header is {len(raw)} bytes")
    _, _, kind, abi_minor, name, version, *_ = package.HEADER.unpack(raw)
    return Header(name.rstrip(b"\0").decode("utf-8", "replace"), version, kind, abi_minor)


@dataclass(frozen=True)
class Stub:
    version: int
    abi_minor: int


async def stub(s) -> Stub:
    reply = await s.request(SYSTEM, INFO, bytes([STUB_SLOT]), INFO | 0xA000)
    if reply[:1] == bytes([Status.BAD_REQUEST]):
        return Stub(1, 0)
    if len(reply) != 6 or reply[0] != Status.OK:
        raise ValueError(f"unexpected stub version reply {reply.hex()}")
    return Stub(struct.unpack_from("<I", reply, 1)[0], reply[5])


async def detect_app_slot(s, name: str | None = None) -> int:
    """Return the existing slot holding `name` or the first empty app slot (0..7 or 0..15)."""
    st = await stub(s)
    slots = 16 if st.version >= 8 else 8
    first_empty = None
    for slot in range(slots):
        hdr = await info(s, slot)
        if hdr is None:
            if first_empty is None:
                first_empty = slot
        elif name and hdr.name == name:
            return slot
    if first_empty is None:
        raise ValueError(f"all {slots} app slots are full")
    return first_empty


async def install(s, data: bytes, slot: int | None = None) -> int:
    pkg = package.parse(data)
    if slot is None:
        if pkg.kind == package.KIND_APP:
            slot = await detect_app_slot(s, pkg.name)
        else:
            slot = await detect_slot(s)
    await upload(s, slot, data)
    return slot


async def upload(s, slot: int, data: bytes) -> None:
    await _call(s, BEGIN, struct.pack("<BII", slot, len(data), zlib.crc32(data)))
    for offset, part in chunks(data):
        reply = await _call(s, DATA, struct.pack("<I", offset) + part)
        if struct.unpack("<I", reply)[0] != offset + len(part):
            raise ValueError(f"watch expects offset {struct.unpack('<I', reply)[0]}, sent {offset + len(part)}")
    await _call(s, END, b"\0")


async def remove(s, slot: int | None = None) -> int:
    if slot is None:
        slot = await detect_slot(s)
    await _call(s, DELETE, bytes([slot]))
    return slot


async def set_ota_key(s, ota_key: bytes) -> bool:
    """Inject an ephemeral 16-byte RAM session key over Channel K for OTA without touching NVRAM pairing."""
    if len(ota_key) != 16:
        raise ValueError("OTA session key must be 16 bytes")
    try:
        reply = await s.request(SYSTEM, OTA_KEY, ota_key, OTA_KEY | 0xA000, timeout=2.0)
    except TimeoutError:
        return False
    return reply[:1] == bytes([Status.OK])
