import json
import os
import shutil
import socket
import struct
import subprocess
import time
from pathlib import Path
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "runs" / f"verify-vis-{int(time.time())}"
NOR = ROOT / "target" / "nor-vis.bin"
UI_PKG = ROOT / "target" / "vis-ui.wp2app"
QEMU = ROOT.parent / "cmf-watch-utils" / "runtime" / "qemu-system-arm.exe"
ROM = ROOT.parent / "cmf-watch-utils" / "runtime" / "compat.bin"
FIXTURES = ROOT.parent / "cmf-watch-utils" / "fixtures"
GDB = Path(r"C:\Tools\xpack-arm\bin\arm-none-eabi-gdb.exe")

STUB_RAM = 0x3871_EEC0
VIS_RAM = 0x3871_FCC0
SPIN_ADDR = 0x3871_FE80
AWAKE_PTR = 0x3803_7D14
OS_MUTEX_LOCK = 0x101B_E219
CURRENT_THREAD = 0x3804_45B8
OPEN_VIEW = 0x1018_98BD
FS_FIND_MOUNT = 0x1010_6FA1
FS_MKDIR = 0x1010_79F1
FS_OPEN = 0x1010_7031
FS_WRITE = 0x1010_7295
FS_CLOSE = 0x1010_71E1
GUEST_CLOCK = 0x4000_4118


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Qmp:
    def __init__(self, port: int):
        for _ in range(200):
            try:
                self.sock = socket.create_connection(("127.0.0.1", port))
                break
            except OSError:
                time.sleep(0.1)
        else:
            raise RuntimeError(f"QMP port {port} did not open")
        self.stream = self.sock.makefile("rwb", buffering=0)
        self.stream.readline()
        self.request("qmp_capabilities")

    def request(self, command, **arguments):
        self.stream.write(json.dumps({"execute": command, "arguments": arguments}).encode() + b"\n")
        while True:
            reply = json.loads(self.stream.readline())
            if "return" in reply or "error" in reply:
                return reply

    def hmp(self, line: str):
        return self.request("human-monitor-command", **{"command-line": line})


def save_png(name: str):
    data = (OUT / "frame.ppm").read_bytes()
    _, size, _, pixels = data.split(b"\n", 3)
    w, h = map(int, size.split())
    Image.frombytes("RGB", (w, h), pixels[: w * h * 3]).save(OUT / name)


def gdb(port: int, *commands: str) -> str:
    script = OUT / "verify.gdb"
    script.write_text("\n".join([
        "set pagination off",
        "set architecture armv7e-m",
        "set remotetimeout 30",
        f"target remote 127.0.0.1:{port}",
        *commands,
        "detach",
    ]) + "\n")
    res = subprocess.run([str(GDB), "-batch", "-x", str(script)], capture_output=True, text=True, timeout=60)
    if res.returncode or "Error" in res.stderr:
        raise RuntimeError(f"gdb failed:\n{res.stdout}\n{res.stderr}")
    return res.stdout


def call(gdb_port: int, fn: int, *args: int, thread: bytes = b"ui_s") -> int:
    regs = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc", "xpsr"]
    spin = SPIN_ADDR
    only = f" if *(unsigned *)(*(unsigned *){CURRENT_THREAD:#x} + 0x78) == {int.from_bytes(thread, 'little'):#x}" if thread else ""
    out = gdb(
        gdb_port,
        f"tbreak *{OS_MUTEX_LOCK & ~1:#x}{only}",
        "continue",
        *(f"set $saved_{r} = ${r}" for r in regs),
        f"set *(unsigned short *){spin:#x} = 0xe7fe",
        *(f"set $r{i} = {a:#x}" for i, a in enumerate(args)),
        "set $sp = ((unsigned) $sp - 256) & ~7",
        f"set $lr = {spin | 1:#x}",
        f"set $pc = {fn & ~1:#x}",
        "set $xpsr = $xpsr | 0x01000000",
        f"tbreak *{spin:#x}",
        "continue",
        'printf "returned %d\\n", $r0',
        *(f"set ${r} = $saved_{r}" for r in regs),
    )
    return int(out.split("returned ")[-1].split()[0])


def peek(qmp: Qmp, addr: int, size: int) -> bytes:
    dump = OUT / "peek.bin"
    if dump.exists():
        dump.unlink()
    qmp.request("stop")
    try:
        qmp.request("pmemsave", val=addr, size=size, filename=str(dump))
    finally:
        qmp.request("cont")
    for _ in range(100):
        if dump.is_file() and dump.stat().st_size == size:
            break
        time.sleep(0.05)
    return dump.read_bytes()


def guest_clock(qmp: Qmp) -> float:
    xp = qmp.hmp(f"xp /1wx {GUEST_CLOCK:#x}")["return"]
    return (int(xp.split()[-1], 16) & 0x3FFFFFF) / 8


def gsleep(qmp: Qmp, sec: float):
    target = guest_clock(qmp) + sec
    end = time.monotonic() + 30 + sec * 10
    while guest_clock(qmp) < target:
        if time.monotonic() > end:
            raise TimeoutError("guest clock stuck")
        time.sleep(0.05)


def send_input(qmp: Qmp, *lines: str, pause: float = 0.5):
    with (OUT / "input.txt").open("a") as f:
        for line in lines:
            f.write(line + "\n")
            f.flush()
            gsleep(qmp, 0.125)
    gsleep(qmp, pause)


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    qmp_port = free_port()
    gdb_port = free_port()
    env = os.environ.copy()
    env["PATH"] = r"C:\msys64\ucrt64\bin;C:\Tools\xpack-arm\bin;" + env["PATH"]
    cmd = [
        str(ROOT / ".venv/Scripts/cmf-watch-utils.exe"),
        "emu", "run", "--headless", "--allow-reboot",
        "--fixtures", str(FIXTURES),
        "--qemu", str(QEMU),
        "--rom", str(ROM),
        "--nor", str(NOR),
        "--qmp-port", str(qmp_port),
        "--seconds", "180",
        "--output", str(OUT),
    ]
    vm = subprocess.Popen(cmd, cwd=ROOT, env=env)
    qmp = None
    try:
        qmp = Qmp(qmp_port)
        uart_path = OUT / "uart0.log"
        for _ in range(120):
            if uart_path.exists() and "launcher enter" in uart_path.read_text(errors="replace"):
                break
            time.sleep(0.5)
        else:
            raise TimeoutError("launcher enter not seen")

        qmp.hmp(f"gdbserver tcp::{gdb_port}")
        pkg = UI_PKG.read_bytes()
        dir_off = len(pkg)
        path_off = dir_off + 32
        file_off = path_off + 32
        mp_off = file_off + 64
        blob = bytearray(mp_off + 16)
        blob[:len(pkg)] = pkg
        blob[dir_off:dir_off + 14] = b"/NAND:/wp2vis\0"
        blob[path_off:path_off + 20] = b"/NAND:/wp2vis/V.pkg\0"
        tmp_pkg = OUT / "blob.bin"
        tmp_pkg.write_bytes(blob)

        for _ in range(10):
            c = struct.unpack("<I", peek(qmp, AWAKE_PTR, 4))[0]
            if 0x38000000 <= c < 0x38800000:
                break
            time.sleep(1)

        spin = SPIN_ADDR
        regs = [f"r{i}" for i in range(13)] + ["sp", "lr", "pc", "xpsr"]
        only = f" if *(unsigned *)(*(unsigned *){CURRENT_THREAD:#x} + 0x78) == {int.from_bytes(b'ui_s', 'little'):#x}"

        def inner_call(fn, *args, save_to=None):
            cmds = [
                f"set *(unsigned short *){spin:#x} = 0xe7fe",
                *(f"set $r{i} = {a}" for i, a in enumerate(args)),
                "set $sp = ((unsigned)$saved_sp - 256) & ~7",
                f"set $lr = {spin | 1:#x}",
                f"set $pc = {fn & ~1:#x}",
                f"tbreak *{spin:#x}",
                "continue",
                f'printf "rc({fn:#x})=%d\\n", $r0',
            ]
            if save_to:
                cmds.append(f"set {save_to} = $r0")
            return cmds

        rel_pkg = tmp_pkg.relative_to(ROOT).as_posix()
        gdb(
            gdb_port,
            f"set *(unsigned *)(*(unsigned *){AWAKE_PTR:#x}) = 0xffffffff",
            f"tbreak *{OS_MUTEX_LOCK & ~1:#x}{only}",
            "continue",
            *(f"set $saved_{r} = ${r}" for r in regs),
            *inner_call(0x10188235, 2, len(blob), 0, save_to="$buf"),
            f'eval "restore {rel_pkg} binary 0x%x", $buf',
            f"set $dir = $buf + {dir_off}",
            f"set $path = $buf + {path_off}",
            f"set $file = $buf + {file_off}",
            f"set $mp_out = $buf + {mp_off}",
            *inner_call(FS_FIND_MOUNT, "$mp_out", "$dir", "0"),
            "set $mp = *(unsigned *)($mp_out)",
            *inner_call(FS_MKDIR, "$mp", "$dir"),
            *inner_call(FS_OPEN, "$file", "$path", "0x12"),
            *inner_call(FS_WRITE, "$file", "$buf", str(len(pkg))),
            *inner_call(FS_CLOSE, "$file"),
            *inner_call(0x10188381, 2, "$buf"),
            *(f"set ${r} = $saved_{r}" for r in regs if r != "xpsr"),
        )

        # Open view 0x12 -> Custom Apps at row 0 (y=128), Menu visibility at row 1 (y=232)
        call(gdb_port, OPEN_VIEW, 0x12, 0)
        gsleep(qmp, 1.5)
        save_png("1_applist_before.png")

        # Tap Menu visibility at row 1 (y=232) -> opens 0xF1 directly
        send_input(qmp, "t 1 200 232", "t 0 200 232", pause=2.0)
        save_png("2_visibility.png")
        ram_hdr = peek(qmp, VIS_RAM, 24)
        print("VisRam[0..24]:", ram_hdr.hex())
        assert struct.unpack_from("<I", ram_hdr, 0)[0] == 0x57503256
        assert ram_hdr[4:6] == b"\x01\x01", f"UI not active: {ram_hdr.hex()}"

        # Toggle Exercise (row 0, y=180) and Exercise Records (row 1, y=308)
        send_input(qmp, "t 1 200 180", "t 0 200 180", pause=1.0)
        send_input(qmp, "t 1 200 308", "t 0 200 308", pause=1.0)
        save_png("3_visibility_toggled.png")
        mask = struct.unpack_from("<I", peek(qmp, VIS_RAM + 20, 4), 0)[0]
        print("stock_hidden_mask after toggle:", hex(mask))
        assert mask == 3

        # Right-swipe back to 0x12 -> hidden rows disappear immediately
        send_input(qmp, "t 1 60 233", "t 1 200 233", "t 1 420 233", "t 0 420 233", pause=2.0)
        save_png("4_applist_after.png")

        # Reset SoC to prove persistence across cold boot
        boots_before = uart_path.read_text(errors="replace").count("*** Booting Zephyr")
        qmp.request("system_reset")
        for _ in range(120):
            u = uart_path.read_text(errors="replace")
            if u.count("*** Booting Zephyr") > boots_before and "launcher enter" in u[u.rfind("*** Booting Zephyr"):]:
                break
            time.sleep(0.5)
        else:
            raise TimeoutError("reboot did not reach launcher")
        qmp.hmp(f"gdbserver tcp::{gdb_port}")
        call(gdb_port, OPEN_VIEW, 0x12, 0)
        gsleep(qmp, 1.5)
        save_png("5_applist_after_reboot.png")
        mask_after = struct.unpack_from("<I", peek(qmp, VIS_RAM + 20, 4), 0)[0]
        print("stock_hidden_mask after reboot:", hex(mask_after))
        assert mask_after == 3

        uart = uart_path.read_text(errors="replace")
        print("FATAL:", uart.count("ZEPHYR FATAL ERROR"), "MllcFailedHook:", uart.count("MllcFailedHook"))
        assert "ZEPHYR FATAL ERROR" not in uart and "MllcFailedHook" not in uart
        print("SUCCESS!")
    finally:
        try:
            qmp.request("quit")
        except Exception:
            pass
        vm.wait(timeout=15)


if __name__ == "__main__":
    main()
