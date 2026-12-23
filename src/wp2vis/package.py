from collections.abc import Sequence
from dataclasses import dataclass
import struct
import zlib

HEADER = struct.Struct("<4sHBB24sIIIIII8s")
HEADER_CRC_SPAN = 0x34
HEADER_SIZE = HEADER.size
MAGIC = b"WP2A"
ABI = 1
ABI_MINOR = 0
KIND_APP = 0
KIND_UI = 1
APP_SIZE = 0x20000
UI_SIZE = 0x10000
NAME_BYTES = 23


@dataclass(frozen=True)
class Package:
    kind: int
    abi: int
    abi_minor: int
    name: str
    version: int
    entry: int
    image: bytes
    relocs: tuple[int, ...]


SHN_ABS = 0xFFF1
R_ARM_ABS32 = 2
PC_RELATIVE = {0, 3, 10, 11, 30, 42, 51, 53, 54, 102, 103}


def _check(image: bytes, name: bytes, kind: int, entry: int, relocs: Sequence[int]) -> None:
    if not 1 <= len(name) <= NAME_BYTES:
        raise ValueError(f"name must be 1..{NAME_BYTES} UTF-8 bytes, got {len(name)}")
    if kind not in (KIND_APP, KIND_UI):
        raise ValueError(f"unsupported kind {kind}; expected KIND_APP ({KIND_APP}) or KIND_UI ({KIND_UI})")
    if not 0 <= entry < len(image):
        raise ValueError(f"entry {entry:#x} is outside the {len(image)}-byte image")
    limit = APP_SIZE if kind == KIND_APP else UI_SIZE
    if len(image) > limit:
        raise ValueError(f"image is {len(image)} bytes; the region holds {limit}")
    previous = -1
    for off in relocs:
        if off <= previous or off + 4 > len(image):
            raise ValueError(f"relocation {off:#x} is out of order or outside the image")
        previous = off


def pack(image: bytes, *, name: str = "menu-visibility", version: int = 1, entry: int = 0,
         relocs: Sequence[int] = (), abi_minor: int = ABI_MINOR, kind: int = KIND_UI) -> bytes:
    encoded = name.encode("utf-8")
    _check(image, encoded, kind, entry, relocs)
    table = struct.pack(f"<{len(relocs)}I", *relocs)
    fields = [MAGIC, ABI, kind, abi_minor, encoded, version, len(image), entry, len(relocs),
              zlib.crc32(image + table), 0, b""]
    fields[10] = zlib.crc32(HEADER.pack(*fields)[:HEADER_CRC_SPAN])
    return HEADER.pack(*fields) + image + table


def parse(data: bytes) -> Package:
    if len(data) < HEADER_SIZE:
        raise ValueError("package is shorter than its header")
    magic, abi, kind, abi_minor, raw_name, version, size, entry, count, crc, header_crc, reserved = \
        HEADER.unpack_from(data)
    if magic != MAGIC:
        raise ValueError("not a WP2 visibility package")
    if zlib.crc32(data[:HEADER_CRC_SPAN]) != header_crc:
        raise ValueError("header CRC mismatch")
    if any(reserved):
        raise ValueError("reserved header bytes are not zero")
    if abi != ABI:
        raise ValueError(f"unsupported ABI {abi}")
    if len(data) != HEADER_SIZE + size + 4 * count:
        raise ValueError(f"header says {size} image bytes and {count} relocations, "
                         f"package has {len(data) - HEADER_SIZE} bytes")
    body = data[HEADER_SIZE:]
    if zlib.crc32(body) != crc:
        raise ValueError("image CRC mismatch")
    image = body[:size]
    relocs = struct.unpack(f"<{count}I", body[size:])
    encoded = raw_name.rstrip(b"\0")
    try:
        name = encoded.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError("name is not valid UTF-8") from error
    _check(image, encoded, kind, entry, relocs)
    return Package(kind, abi, abi_minor, name, version, entry, image, relocs)


def _sections(elf: bytes):
    if elf[:4] != b"\x7fELF":
        raise ValueError("not an ELF file")
    shoff, = struct.unpack_from("<I", elf, 0x20)
    shentsize, shnum = struct.unpack_from("<HH", elf, 0x2E)
    return [struct.unpack_from("<10I", elf, shoff + i * shentsize) for i in range(shnum)]


def relocations(elf: bytes) -> list[int]:
    sections = _sections(elf)
    offsets = []
    for _, kind, _, _, off, size, link, info, _, _ in sections:
        if kind == 4:
            raise ValueError("SHT_RELA sections are not supported")
        if kind != 9 or not sections[info][2] & 2:
            continue
        symtab = sections[link][4]
        for rel in range(off, off + size, 8):
            r_offset, r_info = struct.unpack_from("<II", elf, rel)
            typ, sym = r_info & 0xFF, r_info >> 8
            if typ not in PC_RELATIVE and typ != R_ARM_ABS32:
                raise ValueError(f"unsupported relocation type {typ} at {r_offset:#x}; "
                                 "build with -C target-feature=+no-movt")
            shndx, = struct.unpack_from("<H", elf, symtab + 16 * sym + 14)
            if shndx == SHN_ABS and typ != 0:
                raise ValueError(f"relocation at {r_offset:#x} targets an absolute symbol")
            if typ == R_ARM_ABS32:
                offsets.append(r_offset)
    return sorted(offsets)


def check_elf(image: bytes, elf: bytes) -> int:
    sections = _sections(elf)
    entry, = struct.unpack_from("<I", elf, 0x18)
    end = max((addr + size for _, _, flags, addr, _, size, *_ in sections if flags & 2), default=0)
    if not entry & 1 or entry > len(image):
        raise ValueError(f"ELF entry is {entry:#x}; UI images must be linked at 0 with a Thumb entry")
    if len(image) != end:
        raise ValueError(f"image is {len(image)} bytes but the ELF occupies {end}; .bss missing?")
    return entry - 1
