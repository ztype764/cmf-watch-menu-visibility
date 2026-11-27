from collections.abc import Iterator
from dataclasses import dataclass
import enum
import struct
import zlib

from . import package
from .link import SYSTEM

MAX_DATA = 128
UI_SLOT = 0xFF
STUB_SLOT = 0xFE
INFO, BEGIN, DATA, END, DELETE = 0x90A0, 0x90A1, 0x90A2, 0x90A3, 0x90A4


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


async def info(s) -> Header | None:
    raw = await _call(s, INFO, bytes([UI_SLOT]))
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
    if len(reply) != 6 or reply[0] != Status.OK:
        raise ValueError(f"unexpected stub version reply {reply.hex()}")
    return Stub(struct.unpack_from("<I", reply, 1)[0], reply[5])


async def install(s, data: bytes) -> None:
    package.parse(data)
    await upload(s, data)


async def upload(s, data: bytes) -> None:
    await _call(s, BEGIN, struct.pack("<BII", UI_SLOT, len(data), zlib.crc32(data)))
    for offset, part in chunks(data):
        reply = await _call(s, DATA, struct.pack("<I", offset) + part)
        if struct.unpack("<I", reply)[0] != offset + len(part):
            raise ValueError(f"watch expects offset {struct.unpack('<I', reply)[0]}, sent {offset + len(part)}")
    await _call(s, END, b"\0")


async def remove(s) -> None:
    await _call(s, DELETE, bytes([UI_SLOT]))
