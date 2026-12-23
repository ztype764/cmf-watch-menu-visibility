#!/usr/bin/env python3
"""Host-side BLE / Channel-K GPS log bridge for CMF Watch Pro 2."""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

REPO_ROOT = Path(__file__).resolve().parents[1]
if (REPO_ROOT / "src" / "wp2vis").is_dir():
    sys.path.insert(0, str(REPO_ROOT / "src"))

from wp2vis import blegatt, h4, install, link, paths, sdk  # noqa: E402

GPS_MODES = {
    0: "OFF",
    1: "Normal (workout GPS)",
    2: "EPO download",
    3: "GPS firmware download",
    4: "Constellation mode 4",
    5: "Constellation mode 5",
}

FIX_QUALITIES = {
    0: "No fix yet",
    1: "GPS fix (3D/standard)",
    2: "DGPS fix",
}

RC_NAMES = {
    0: "OK",
    -1: "No permission / GPS not held",
    -11: "Outbox full (retry)",
    -22: "Unsupported by current App Loader (too old)",
    -107: "No BLE host listening",
}


def _kv(tokens: list[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for tok in tokens:
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    return out


def _mode_label(raw: str) -> str:
    try:
        m = int(raw, 0)
    except ValueError:
        return raw
    return f"{m} ({GPS_MODES.get(m, 'unknown')})"


def _rc_label(raw: str) -> str:
    try:
        rc = int(raw, 0)
    except ValueError:
        return raw
    desc = RC_NAMES.get(rc)
    return f"{rc} ({desc})" if desc else str(rc)


def format_human(text: str) -> str:
    """Translate a compact watch log-bridge line into a human-readable explanation."""
    parts = text.strip().split()
    if not parts:
        return text
    tag, kv = parts[0], _kv(parts[1:])
    t_prefix = f"[{kv['t']}s] " if "t" in kv else ""

    if tag == "BOOT":
        abi = kv.get("abi", "?")
        rc = _rc_label(kv.get("gps_rc", "?"))
        ctx_zero = kv.get("ctx_addr", "0x0") in ("0", "0x0")
        ctx_note = "BLE context missing" if ctx_zero else f"BLE context {kv.get('ctx_addr')}"
        abi_note = " (ABI < 1.2: update loader.wp2app for GPS support)" if abi.startswith("1.0") or abi.startswith("1.1") else ""
        return f"Watch app booted (ABI {abi}{abi_note}; initial GPS request={rc}; {ctx_note})."

    if tag in ("INIT", "PING", "CHG", "TICK", "CROWN"):
        st_raw = kv.get("st", "").strip("[]")
        nums = [int(x) for x in st_raw.split(",") if x.strip()] if st_raw else []
        state_desc = kv.get("st", "?")
        if len(nums) >= 5:
            epo, force, applied, special, recov = nums[:5]
            notes = []
            if special != 0:
                notes.append(f"BLOCKED by special mode={_mode_label(str(special))}")
            if force != 0 and applied == 0:
                notes.append("requested ON but hardware receiver has not powered on yet")
            elif force == 0 and applied == 0:
                notes.append("receiver is powered OFF")
            elif applied != 0:
                notes.append("receiver is powered ON")
            note_s = f" [{'; '.join(notes)}]" if notes else ""
            state_desc = (
                f"requested={_mode_label(str(force))}, active={_mode_label(str(applied))}, "
                f"special={_mode_label(str(special))}, recovery={recov}, EPO={epo}{note_s}"
            )
        return (
            f"{t_prefix}GPS state ({tag}): {state_desc}; "
            f"last api.gps()={_rc_label(kv.get('rc', '?'))}; GPS events received={kv.get('evt', '?')}."
        )

    if tag == "BLE":
        conn = "connected" if kv.get("conn") == "1" else "disconnected"
        ak = "present" if kv.get("ak") == "1" else "MISSING (watch is unpaired/key cleared)"
        sk = "active" if kv.get("sk") == "1" else "MISSING (no active stock session)"
        ph = kv.get("ph", "?")
        if ":" in ph:
            ph_rc, ph_val = ph.split(":", 1)
            ph_desc = f"{'linked' if ph_val != '0' else 'NOT linked'} (rc={ph_rc}, val={ph_val})"
        else:
            ph_desc = ph
        return (
            f"{t_prefix}BLE/Phone status: stream={conn}, pairing key={ak}, session key={sk}, "
            f"phone link={ph_desc}, prop 0x62={kv.get('p62', '?')} (buf={kv.get('buf', '?')})."
        )

    if tag == "INFO":
        fix = kv.get("fix", "0")
        fix_s = FIX_QUALITIES.get(int(fix), f"quality {fix}") if fix.isdigit() else fix
        snr_parts = kv.get("snr", "0/0/0").split("/")
        snr_desc = kv.get("snr", "?")
        if len(snr_parts) == 3:
            cnt, nz, mx = snr_parts
            sig_note = "no satellite signals heard (check sky view / AG3352 UART)" if cnt == "0" and mx == "0" else "satellites heard"
            snr_desc = f"{cnt} seen, {nz} non-zero SNR bins, max SNR={mx} ({sig_note})"
        coords = "available" if kv.get("lat") == "1" and kv.get("lon") == "1" else "empty"
        return (
            f"{t_prefix}GPS memory block (0x38016C40): {fix_s}, sats in use={kv.get('sat', '?')}, "
            f"TTFF={kv.get('ttff', '?')}s, GSV={snr_desc}, position={coords}."
        )

    if tag == "FIX":
        if len(parts) >= 3 and parts[2] == "None":
            return f"{t_prefix}Fix API (api.gps_fix): returned None (GPS is off or unsupported by loader)."
        f = kv.get("f", "0")
        f_s = FIX_QUALITIES.get(int(f), f"quality {f}") if f.isdigit() else f
        alt_dm = kv.get("alt", "0")
        try:
            alt_s = f"{int(alt_dm) / 10:.1f}m"
        except ValueError:
            alt_s = alt_dm
        coords = "available" if kv.get("l") == "1/1" else "empty"
        return (
            f"{t_prefix}Fix API (api.gps_fix): {f_s}, sats={kv.get('sat', '?')}, "
            f"TTFF={kv.get('ttff', '?')}s, alt={alt_s}, age_ms={kv.get('ms', '?')}, coords={coords}."
        )

    if tag == "GPS_EVT":
        num = parts[1] if len(parts) > 1 else ""
        x = kv.get("x", "0")
        q = FIX_QUALITIES.get(int(x), f"quality {x}") if x.isdigit() else x
        return f"GPS event {num}: {q}, satellites in use={kv.get('y', '?')}."

    if tag == "TOUCH":
        want = "ON" if kv.get("gps") == "1" else "OFF"
        return f"Screen tapped: requested GPS {want} -> {_rc_label(kv.get('rc', '?'))}."

    if tag == "LIFECYCLE":
        kind = kv.get("kind")
        if kind == "5":
            return "App PAUSED (popup, AOD, or switched away; loader turns GPS off while paused)."
        if kind == "6":
            return "App RESUMED (returned to foreground; loader re-enables GPS if held)."
        return f"Lifecycle event kind={kind}."

    if tag == "CMD_GPS":
        want = "ON" if kv.get("on") == "1" else "OFF"
        return f"Host command toggled GPS {want} -> {_rc_label(kv.get('rc', '?'))}."

    if tag == "CMD_MODE":
        return (
            f"Host command set GPS mode {_mode_label(kv.get('m', '?'))}: "
            f"ux2sys 0x63 returned {_rc_label(kv.get('ux_rc', '?'))}, state={kv.get('st', '?')}."
        )

    if tag == "CMD_UX":
        return f"ux2sys property {kv.get('p', '?')}: rc={kv.get('rc', '?')}, value={kv.get('val', '?')}."

    if tag == "PANIC":
        return "Watch app panicked and exited."

    return text


def format_diag_human(diag: dict) -> list[str]:
    """Translate `probe_watch()` snapshot into clear diagnostic lines."""
    stub = diag.get("stub") or {}
    loader = diag.get("loader")
    vis = diag.get("vis")
    lines = [
        f"Firmware stub: v{stub.get('version', '?')} (loader ABI minor {stub.get('abi_minor', '?')})"
    ]
    if loader is None:
        lines.append("App Loader (slot 0xFF): MISSING — custom apps and GPS API cannot run until installed.")
    else:
        abi_m = loader.get("abi_minor", 0)
        gps_cap = "supports GPS API" if abi_m >= 2 else "TOO OLD for GPS API (needs ABI minor >= 2)"
        lines.append(f"App Loader (slot 0xFF): {loader.get('name')} v{loader.get('version')} (ABI 1.{abi_m}; {gps_cap})")
    if vis is None:
        lines.append("Menu Visibility UI (slot 0xFD): not installed.")
    else:
        lines.append(f"Menu Visibility UI (slot 0xFD): {vis.get('name')} v{vis.get('version')}.")
    run_slot = diag.get("running_slot")
    if run_slot is None:
        lines.append("Foreground app: none (open Custom Apps -> log-bridge on the watch).")
    else:
        flags = diag.get("app_flags", 0)
        paused = "paused" if flags & 2 else "active"
        lines.append(f"Foreground app: slot {run_slot} ({paused}, flags={flags:#x}).")
    apps = diag.get("apps") or {}
    if apps:
        summary = ", ".join(f"{s}:{info['name']}(v{info['version']}/1.{info['abi_minor']})" for s, info in sorted(apps.items(), key=lambda kv: int(kv[0])))
        lines.append(f"Installed apps: {summary}")
    else:
        lines.append("Installed apps: none.")
    if diag.get("at_getgpssnr") is not None:
        lines.append(f"AT GETGPSSNR: {diag['at_getgpssnr']}")
    return lines


def _transport(address: str | None, hci_port: int | None):
    return blegatt.gatt_over_ble(address) if hci_port is None else h4.gatt_over_h4(hci_port)


async def probe_watch(s: link.Session) -> dict:
    st = await install.stub(s)
    loader = await install.info(s, install.UI_SLOT)
    try:
        vis = await install.info(s, install.VIS_SLOT)
    except ValueError:
        vis = None
    slots = 16 if st.version >= 8 else 8
    apps = {}
    for slot in range(slots):
        hdr = await install.info(s, slot)
        if hdr is not None:
            apps[slot] = {"name": hdr.name, "version": hdr.version, "abi_minor": hdr.abi_minor}
    running_slot, app_flags = await s.ping()
    gps_snr = None
    try:
        gps_snr = (await s.at("AT GETGPSSNR", timeout=2.0)).decode(errors="replace").strip()
    except TimeoutError:
        pass
    return {
        "stub": {"version": st.version, "abi_minor": st.abi_minor},
        "loader": None if loader is None else {"name": loader.name, "version": loader.version, "abi_minor": loader.abi_minor},
        "vis": None if vis is None else {"name": vis.name, "version": vis.version},
        "running_slot": None if running_slot == 0xFF else running_slot,
        "app_flags": app_flags,
        "apps": apps,
        "at_getgpssnr": gps_snr,
    }


async def cmd_diag(args: argparse.Namespace) -> None:
    async with _transport(args.address, args.hci_port) as gatt:
        s = link.Session()
        await s.connect_preferred(gatt, allow_bind=True)
        diag = await probe_watch(s)
        if args.json:
            print(json.dumps(diag, indent=2))
        else:
            for line in format_diag_human(diag):
                print(line)


async def cmd_install(args: argparse.Namespace) -> None:
    pkg_path = sdk.build_log_bridge(version=args.version)
    data = pkg_path.read_bytes()
    async with _transport(args.address, args.hci_port) as gatt:
        s = link.Session()
        used_k = await s.connect_preferred(gatt, allow_bind=True)
        slot = await install.install(s, data, slot=args.slot)
        diag = await probe_watch(s)
        print(json.dumps({
            "installed": "log-bridge",
            "package": str(pkg_path),
            "slot": slot,
            "pairing_preserved": used_k,
            "watch": diag,
        }, indent=2))


async def cmd_watch(args: argparse.Namespace) -> None:
    runs_dir = paths.ROOT / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = args.out or (runs_dir / f"log-bridge-{stamp}.jsonl")

    deadline = None if args.seconds is None else time.monotonic() + args.seconds
    sent_cmds = False

    with log_path.open("a", encoding="utf-8") as log_file:
        def record(obj: dict) -> None:
            line = json.dumps(obj, ensure_ascii=False)
            log_file.write(line + "\n")
            log_file.flush()
            ts = obj.get("ts", "")
            if "human" in obj:
                print(f"[{ts}] (#{obj['seq']} slot={obj['slot']}) {obj['human']}", flush=True)
                if args.raw:
                    print(f"    raw: {obj['text']}", flush=True)
            elif obj.get("event") == "connected":
                print(f"[{ts}] Connected ({'Channel K' if obj.get('channel_k') else '0x8047 bind'}):", flush=True)
                for summary_line in format_diag_human(obj):
                    print(f"  {summary_line}", flush=True)
            else:
                print(f"[{ts}] {line}", flush=True)

        async with _transport(args.address, args.hci_port) as gatt:
            s = link.Session()
            used_k = await s.connect_preferred(gatt, allow_bind=True)
            diag = await probe_watch(s)
            record({"ts": datetime.now(timezone.utc).isoformat(), "event": "connected", "channel_k": used_k, **diag})

            if not args.cmd:
                args.cmd = ["!ping"]

            while deadline is None or time.monotonic() < deadline:
                if not sent_cmds:
                    try:
                        for c in args.cmd:
                            await s.send_msg(c.encode("utf-8"), slot=args.slot)
                        sent_cmds = True
                    except ValueError as err:
                        if "status 7" in str(err):  # NO_APP: wait until user opens log-bridge on the watch
                            pass
                        else:
                            record({"ts": datetime.now(timezone.utc).isoformat(), "event": "msg_error", "error": str(err)})
                            sent_cmds = True

                rem = None if deadline is None else max(0.1, deadline - time.monotonic())
                try:
                    seq, slot, data = await s.recv_event(timeout=min(rem, 2.0) if rem is not None else 2.0, poll=args.poll)
                except TimeoutError:
                    continue
                raw_text = data.decode("utf-8", "replace")
                record({
                    "ts": datetime.now(timezone.utc).isoformat(),
                    "seq": seq,
                    "slot": slot,
                    "text": raw_text,
                    "human": format_human(raw_text),
                    "hex": data.hex(),
                })
    print(f"Saved logs to {log_path}", file=sys.stderr)


def cmd_explain(args: argparse.Namespace) -> None:
    for line_no, raw in enumerate(args.logfile.read_text(encoding="utf-8").splitlines(), 1):
        if not raw.strip():
            continue
        obj = json.loads(raw)
        ts = obj.get("ts", f"line {line_no}")
        if obj.get("event") == "connected":
            print(f"[{ts}] Connected ({'Channel K' if obj.get('channel_k') else '0x8047 bind'}):")
            for summary_line in format_diag_human(obj):
                print(f"  {summary_line}")
        elif "text" in obj:
            human = format_human(obj["text"])
            print(f"[{ts}] (#{obj.get('seq', '?')} slot={obj.get('slot', '?')}) {human}")
            if args.raw:
                print(f"    raw: {obj['text']}")
        else:
            print(f"[{ts}] {obj}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="log-bridge", description="Build, install, and stream GPS log-bridge over Channel K")
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="Build fw/log-bridge and pack target/log-bridge.wp2app")
    b.add_argument("--version", type=int, default=1)

    ex = sub.add_parser("explain", help="Translate a saved runs/log-bridge-*.jsonl file into human-readable lines")
    ex.add_argument("logfile", type=Path)
    ex.add_argument("--raw", action="store_true", help="Also print raw watch log strings")

    for name in ("diag", "install", "watch"):
        c = sub.add_parser(name)
        c.add_argument("--address", help="Watch BLE address (auto-scans if omitted)")
        c.add_argument("--hci-port", type=int, help="Emulator H4 port instead of BLE")
        if name == "diag":
            c.add_argument("--json", action="store_true", help="Print raw JSON instead of human-readable summary")
        elif name == "install":
            c.add_argument("--slot", type=int, help="App slot 0..15 (default: reuse log-bridge slot or first free)")
            c.add_argument("--version", type=int, default=1)
        elif name == "watch":
            c.add_argument("--slot", type=int, default=link.EVENT_ANY, help="Target app slot (default: 0xFF any)")
            c.add_argument("--seconds", type=float, help="Stop listening after N seconds")
            c.add_argument("--poll", type=float, default=0.25, help="PING poll interval in seconds")
            c.add_argument("--cmd", action="append", default=[], help="Command to send once app is running (repeatable)")
            c.add_argument("--out", type=Path, help="Output JSONL log file path")
            c.add_argument("--raw", action="store_true", help="Also print raw watch log strings")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "build":
        out = sdk.build_log_bridge(version=args.version)
        print(json.dumps({"package": str(out), "bytes": out.stat().st_size}, indent=2))
    elif args.command == "explain":
        cmd_explain(args)
    elif args.command == "diag":
        asyncio.run(cmd_diag(args))
    elif args.command == "install":
        asyncio.run(cmd_install(args))
    elif args.command == "watch":
        asyncio.run(cmd_watch(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
