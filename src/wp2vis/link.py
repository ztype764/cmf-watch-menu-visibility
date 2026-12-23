import asyncio
import hashlib
import os
import struct
import zlib

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

IV = bytes.fromhex("5051525354555657606162636465665A")
HEAD = 0xF5
HEADER = struct.Struct(">BHHHHH")
SHELL_W = "77d4ff01-2fe2-2334-0d35-9ccd078f529c"
SHELL_N = "77d4ff02-2fe2-2334-0d35-9ccd078f529c"
CMD_W = "0000fff2-0000-1000-8000-00805f9b34fb"
DATA_N = "02f00000-0000-0000-0000-00000000ffe2"
CMD_N = "0000fff1-0000-1000-8000-00805f9b34fb"
SYSTEM = 0xFFFF
PLAIN_REPLIES = frozenset({0x0048})
PHONE = b"\xa5CMF Watch Pro 2"
ZERO_KEY = bytes(16)
STUB_INFO = 0x90A0
STUB_MSG = 0x90A5
STUB_EVENT = 0xB0A6
STUB_PING = 0x90A7
EVENT_ANY = 0xFF
MSG_MAX = 128


class Rebind(Exception):
    pass


def encrypt(key: bytes, data: bytes) -> bytes:
    body = data + struct.pack("<I", zlib.crc32(data))
    return AES.new(key, AES.MODE_CBC, IV).encrypt(pad(body, 16))


def decrypt(key: bytes, data: bytes) -> bytes:
    if not data or len(data) % 16:
        raise ValueError("ciphertext is not a whole number of blocks")
    try:
        body = unpad(AES.new(key, AES.MODE_CBC, IV).decrypt(data), 16)
    except ValueError as error:
        raise ValueError("bad padding") from error
    if len(body) < 4 or zlib.crc32(body[:-4]) != struct.unpack("<I", body[-4:])[0]:
        raise ValueError("payload CRC mismatch")
    return body[:-4]


def frame(c1: int, c2: int, payload: bytes, key: bytes | None) -> bytes:
    body = encrypt(key, payload) if key else payload + struct.pack("<I", zlib.crc32(payload))
    return HEADER.pack(HEAD, len(body), c1, 1, 1, c2) + body


class Parser:
    def __init__(self):
        self.buf = b""

    def feed(self, data: bytes) -> list[tuple[int, int, bytes]]:
        self.buf += data
        out = []
        while True:
            start = self.buf.find(bytes([HEAD]))
            if start < 0:
                self.buf = b""
                break
            self.buf = self.buf[start:]
            if len(self.buf) < HEADER.size:
                break
            _, length, c1, _, _, c2 = HEADER.unpack_from(self.buf)
            size = length - 4 if c1 == SYSTEM and c2 in PLAIN_REPLIES else length
            if len(self.buf) < HEADER.size + size:
                break
            out.append((c1, c2, self.buf[HEADER.size:HEADER.size + size]))
            self.buf = self.buf[HEADER.size + size:]
        return out


def authkey(rnd1: bytes, rnd2: bytes, secret: bytes) -> bytes:
    return hashlib.sha256(rnd1 + rnd2 + secret).digest()[:16]


def channel_key(secret_hex: str) -> bytes:
    """Channel key K (NVRAM APP_SECRET): leaves the watch's paired authkey and Nothing X untouched."""
    return bytes.fromhex(secret_hex)


def session_key(nonce: bytes, auth: bytes) -> bytes:
    return hashlib.sha256(nonce[:16] + auth).digest()[:16]


class Session:
    def __init__(self):
        self.gatt = None
        self.key = None
        self.authkey = None
        self.frames = asyncio.Queue()
        self.events = asyncio.Queue()
        self.shell = asyncio.Queue()
        self.parser = Parser()

    async def attach(self, gatt):
        self.gatt = gatt

        def on_cmd(data: bytes) -> None:
            for c1, c2, body in self.parser.feed(data):
                if c1 == SYSTEM and c2 == STUB_EVENT:
                    self.events.put_nowait(body)
                else:
                    self.frames.put_nowait((c1, c2, body))

        await self.gatt.subscribe(CMD_N, on_cmd)
        await self.gatt.subscribe(SHELL_N, self.shell.put_nowait)
        await self.gatt.subscribe(DATA_N, lambda data: None)
        await asyncio.sleep(0.6)

    async def at(self, command: str, timeout: float = 6.0) -> bytes:
        await self.gatt.write(SHELL_W, command.encode() + b"\r\n")
        reply = b""
        async with asyncio.timeout(timeout):
            while not any(end in reply for end in (b"OK", b"ERROR", b"FAIL")):
                reply += await self.shell.get()
        return reply

    async def _shell_value(self, field: str) -> str:
        text = (await self.at(f"AT {field}")).decode(errors="replace").strip()
        if not text.startswith(f"{field}:") or not text.endswith(",OK"):
            raise ValueError(f"unexpected {field} reply {text!r}")
        return text[len(field) + 1:-len(",OK")]

    async def _exchange(self, c2, payload, expect, key, timeout):
        await self.gatt.write(CMD_W, frame(SYSTEM, c2, payload, key), response=False)
        async with asyncio.timeout(timeout):
            while True:
                c1, got, body = await self.frames.get()
                if c1 == SYSTEM and got == expect:
                    return body

    async def request(self, c1: int, c2: int, payload: bytes, expect: int, timeout: float = 6.0,
                      key: bytes | None = None) -> bytes:
        if c1 != SYSTEM:
            raise ValueError("only system commands are supported")
        key = key or self.key
        await self.gatt.write(CMD_W, frame(SYSTEM, c2, payload, key), response=False)
        async with asyncio.timeout(timeout):
            while True:
                got_c1, got, body = await self.frames.get()
                if got_c1 == SYSTEM and got == expect:
                    try:
                        return decrypt(key, body)
                    except ValueError:
                        continue

    async def _auth_request(self, c2: int, payload: bytes, expect: int, auth: bytes, timeout: float = 6.0) -> bytes:
        body = await self._exchange(c2, payload, expect, auth, timeout)
        try:
            return decrypt(auth, body)
        except ValueError:
            decrypt(ZERO_KEY, body)
            raise Rebind from None

    async def _bind(self, secret: bytes) -> tuple[bytes, bytes]:
        while not self.frames.empty():
            self.frames.get_nowait()
        rnd1 = os.urandom(16)
        reply = await self._exchange(0x8047, rnd1 + hashlib.sha256(rnd1 + secret).digest(), 0x0048, None, 6.0)
        rnd2 = reply[:16]
        if reply[16:48] != hashlib.sha256(rnd2 + secret).digest():
            raise ValueError("watch failed the pairing challenge")
        auth = authkey(rnd1, rnd2, secret)
        await self.gatt.write(CMD_W, frame(SYSTEM, 0x8049, PHONE, auth), response=False)
        try:
            await self._auth_request(0x8049, PHONE, 0x0049, auth, timeout=2.0)
        except TimeoutError:
            await self._auth_request(0x8049, PHONE, 0x0049, auth)
        return auth, await self._auth_request(0x804B, b"\xa5", 0x004C, auth)

    async def resume(self, key: bytes) -> bool:
        self.key = key
        try:
            await self.request(SYSTEM, STUB_INFO, b"\xfe", STUB_INFO | 0xA000, timeout=2.0)
            return True
        except (TimeoutError, ValueError):
            self.key = None
            return False

    async def open_channel(self, gatt) -> None:
        """Open Channel K without running 0x8047 so the phone's Nothing X pairing stays intact."""
        if self.gatt is None:
            await self.attach(gatt)
        for attempt in range(3):
            try:
                self.key = channel_key(await self._shell_value("GETSECRET"))
                return
            except TimeoutError:
                if attempt == 2:
                    raise

    async def _bind_after_attach(self, attempts: int = 3) -> None:
        secret = bytes.fromhex(await self._shell_value("GETSECRET"))
        for _ in range(attempts):
            try:
                auth, nonce = await self._bind(secret)
            except Rebind:
                continue
            self.authkey = auth
            self.key = session_key(nonce, auth)
            await self.request(SYSTEM, 0x804D, b"\xa5", 0x0004)
            try:
                await self.request(SYSTEM, STUB_INFO, b"\xfe", STUB_INFO | 0xA000, timeout=2.0)
                return
            except TimeoutError:
                continue
        raise ValueError("no session: bind popup confirmed during handshake or firmware lacks visibility stub")

    async def connect_preferred(self, gatt, *, allow_bind: bool = True, attempts: int = 3) -> bool:
        """Prefer Channel K (preserves phone pairing); fall back to 0x8047 bind only if Channel K is absent.
        Returns True if connected via Channel K, False if bound via 0x8047."""
        await self.open_channel(gatt)
        try:
            await self.request(SYSTEM, STUB_INFO, b"\xfe", STUB_INFO | 0xA000, timeout=2.0)
            return True
        except TimeoutError:
            self.key = None
            if not allow_bind:
                raise
        await self._bind_after_attach(attempts=attempts)
        return False

    async def handshake(self, gatt, attempts: int = 3, key: bytes | None = None) -> None:
        await self.attach(gatt)
        if key and await self.resume(key):
            return
        await self._bind_after_attach(attempts=attempts)

    async def ping(self, timeout: float = 6.0) -> tuple[int, int]:
        reply = await self.request(SYSTEM, STUB_PING, b"\0", STUB_PING | 0xA000, timeout=timeout)
        if len(reply) != 3 or reply[0] != 0:
            raise ValueError(f"bad PING reply {reply.hex()}")
        return reply[1], reply[2]

    async def send_msg(self, data: bytes, slot: int = EVENT_ANY, wait: float = 10.0) -> None:
        if not 1 <= len(data) <= MSG_MAX:
            raise ValueError(f"message must be 1..{MSG_MAX} bytes, got {len(data)}")
        loop = asyncio.get_running_loop()
        deadline, delay = loop.time() + wait, 0.02
        while True:
            reply = await self.request(SYSTEM, STUB_MSG, bytes([slot]) + data, STUB_MSG | 0xA000)
            st = reply[0] if reply else -1
            if st == 0:
                return
            if st in (8, 9):  # FULL, PAUSED
                if loop.time() + delay > deadline:
                    raise TimeoutError(f"app inbox busy (status {st}) after {wait}s")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 0.5)
                continue
            raise ValueError(f"watch refused MSG: status {st}")

    async def recv_event(self, timeout: float | None = None, poll: float = 0.25) -> tuple[int, int, bytes]:
        async with asyncio.timeout(timeout):
            while True:
                try:
                    async with asyncio.timeout(poll):
                        body = await self.events.get()
                except TimeoutError:
                    await self.ping()
                    continue
                try:
                    plain = decrypt(self.key, body)
                except ValueError:
                    continue
                if len(plain) >= 3:
                    return plain[0], plain[1], plain[2:]
