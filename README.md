# CMF Watch Pro 2 — Menu Visibility

**Menu visibility** toggle feature for the CMF Watch Pro 2 , built directly onto your watch's `cmf-watch-sdk` firmware (or latest from git) so all custom watch features (`Custom Apps` / App Loader, 16 app slots, widgets, app pages, watch face bootloop guard, `Weak` vibration, and channel `K`) stay intact.

It lets you hide or show any of the 25 stock menu items directly from **"Menu visibility"** inside the watch's stock app menu (`view 0x12`, in both **List** and **Grid** menu styles), using native LVGL pill toggle switches persisted to `/NAND:/wp2vis/.stock-hidden`.

## Architecture

- **Merged firmware (`wp2vis build` / `wp2vis upgrade`)**:
  - Checks out `cmf-watch-sdk` from git (matching `--fmc`, the watch's installed stub version via `INFO 0xFE`, or `origin/main`) into an isolated temporary worktree and overlays Menu Visibility (`fw/vis-overlay/vis.rs`) onto both legacy single-crate stubs (`stub <= 13`) and modern multi-firmware `fmc-wp2-stub` builds (`stub >= 14`):
    - **List & Grid menu styles (`0x12`)**: hooks List (`APPLIST_LAYOUT` at `0x101EB160`) and Grid/Waterfall (`0x101EB190` / `0x1005F181`, using `wp2_applist_grid` on `stub >= 14` and `hide_grid` on `stub <= 13`) to read `/NAND:/wp2vis/.stock-hidden`, include **"Custom Apps"** (`0xF0`) and **"Menu visibility"** (`0xF1`), hide disabled stock items (`LV_OBJ_FLAG_HIDDEN`), and compact visible entries without gaps.
    - **View dispatch**: registers `VISIBILITY_VIEW_ID` (`0xF1`) in the extended view table to load `/NAND:/wp2vis/V.pkg` into `ResFbHeap` using `VisRam` (`0x3871_FCC0`, checked at compile time against `wp2-core::StubRam`).
    - **BLE slot isolation**: serves `VIS_SLOT` (`0xFA`, avoiding the `stub 15..32` `EMOJI_SLOT` at `0xFD`) for `/NAND:/wp2vis/V.pkg` so slot `0xFF` (`wp2-loader`, `L.pkg`) stays untouched (`install.detect_slot()` still falls back to `0xFD` on `< stub 15` watches).
- **`fw/vis-ui`** (`V.pkg` on NAND, updated over BLE without OTA):
  - Renders the `"Menu visibility"` screen (`0xF1`) with the 25 stock menu names and pill toggle switches that toggle `/NAND:/wp2vis/.stock-hidden` and `VisRam.stock_hidden_mask` in place.
  - Right-swipe pops back to `0x12` natively via the stock view stack.
- **`fw/log-bridge` + `scripts/log_bridge.py`** (Channel-K diagnostics app):
  - Standalone `KIND_APP` package (`log-bridge.wp2app`) that installs into an app slot (`0..15` / `0..23`), inspects `api.gps()`, GPS memory (`0x38016C40`), and BLE/phone pairing state on the watch screen, and streams human-readable logs over Channel `K` (`0x90A5` / `0xB0A6`).
- **`src/wp2vis`**:
  - Python CLI (`wp2vis build`, `wp2vis flash`, `wp2vis upgrade`, `wp2vis install`, `wp2vis status`, `wp2vis remove`, `wp2vis scan`) to build the merged firmware from `cmf-watch-sdk` git, flash OTA via `cmf-watch-utils`, and install/update `vis-ui` over BLE or H4.

## Build & Verify

```bash
# 1. Build merged firmware (app-vis.bin, fw-vis.bin, loader.wp2app, vis-ui.wp2app)
uv run wp2vis build

# Match the latest published FMC stub version:
uv run wp2vis build --fmc

# Or match a connected watch's exact stub version:
uv run wp2vis build --address <WATCH_ADDR>

# 2. Run Python and Rust unit tests
uv run python -m unittest discover -s tests -v
(cd fw && cargo +stable-x86_64-pc-windows-gnu test -p vis-core -p vis-ui -p log-bridge --target x86_64-pc-windows-gnu)
```

## Flashing from Releases (Pre-built)

No Rust toolchain or repo clone is required — you only need [`uv`](https://docs.astral.sh/uv/) and Python 3.12+ (automatically managed by `uv`).

1. Open the [GitHub Releases](https://github.com/ztype764/cmf-watch-menu-visibility/releases/latest) page and download all three assets into the same folder:
   - `fw-vis.bin`
   - `vis-ui.wp2app`
   - `flash-release.py`
2. Make sure the watch is nearby over Bluetooth, then run from that folder:

```bash
uv run flash-release.py
```

If you want to target a specific watch BLE address (or scan first):

```bash
uv run flash-release.py --scan
uv run flash-release.py --address <WATCH_ADDR>
```

You can also download only `flash-release.py` (or pass `--tag <TAG>` to fetch a specific release automatically):

```bash
# Downloads fw-vis.bin and vis-ui.wp2app from the latest (or tagged) release and flashes them
uv run flash-release.py --tag 1.0.0.73-wp2.14-patched

# Or update only the Menu visibility UI on a watch that already has merged firmware:
uv run flash-release.py --ui-only
```

If you already cloned this repository, you can flash local or downloaded release files directly with `wp2vis`:

```bash
uv run wp2vis flash --image fw-vis.bin --ui vis-ui.wp2app --address <WATCH_ADDR>
```

## Flashing / Upgrading from Source

To detect your watch's current stub version (e.g. `stub10` or `stub13`), pull the matching/latest `cmf-watch-sdk` firmware from git, build `target/fw-vis.bin` with Menu Visibility merged in, flash it over BLE OTA, and install `target/vis-ui.wp2app` to `VIS_SLOT` (`0xFA`, or `0xFD` on `< stub 15`) after reboot:

```bash
uv run wp2vis scan --show-address
# Reuses a cached build for your watch's current stub version (or builds it once if missing):
uv run wp2vis upgrade --address <WATCH_ADDR>
# Pull and build the latest upstream firmware before flashing:
uv run wp2vis upgrade -u --address <WATCH_ADDR>
```

`wp2vis` is non-destructive to App Loader and your installed apps (flashing only updates the merged firmware and installs `vis-ui` into `VIS_SLOT`), and preserves your phone's Nothing X pairing via Channel K + `0x90A9` (with a one-time pairing bind only when upgrading from an older firmware that lacks `0x90A9`).

Once the merged firmware is on the watch, future UI updates only need BLE (no OTA re-flash):

```bash
uv run wp2vis install --address <WATCH_ADDR> target/vis-ui.wp2app
```

> **Note:** Watches running firmware `1.0.0.73` often advertise with a device suffix (for example `CMF Watch Pro 2-BF21`); find the MAC address with `uv run wp2vis scan --show-address` and pass `--address <WATCH_ADDR>`.

## Channel-K Log Bridge (GPS & BLE Diagnostics)

To build, install, and stream translated GPS/BLE logs from `fw/log-bridge`:

```bash
# Probe watch stub/loader/slots/AT GETGPSSNR
uv run python scripts/log_bridge.py diag --address <WATCH_ADDR>

# Build and install log-bridge.wp2app into an app slot
uv run python scripts/log_bridge.py install --address <WATCH_ADDR>

# Open log-bridge on the watch and stream human-readable Channel-K logs
uv run python scripts/log_bridge.py watch --address <WATCH_ADDR> --cmd "!gps on"
```

Saved `runs/log-bridge-*.jsonl` traces can be re-translated offline with `uv run python scripts/log_bridge.py explain <logfile>`.

## Verification

Verified end-to-end in the QEMU emulator (`uv run python scripts/verify_emu.py` and Grid View verification on `stub 32`) with `0` fatal errors and confirmed on real hardware (`CMF Watch Pro 2`):

| App list (`0x12`) before | Menu visibility (`0xF1`) | Toggled off | App list (`0x12`) after | After cold reboot |
|---|---|---|---|---|
| ![App list before](docs/images/1_applist_before.png) | ![Visibility screen](docs/images/2_visibility.png) | ![Visibility toggled](docs/images/3_visibility_toggled.png) | ![App list after](docs/images/4_applist_after.png) | ![App list after reboot](docs/images/5_applist_after_reboot.png) |

| Grid style (`0x101EB184`) before | Grid style after hiding (`mask = 0x3`) |
|---|---|
| ![Grid before](docs/images/6_grid_before.png) | ![Grid after](docs/images/7_grid_after.png) |

1. **List style (`0x12`):** `Custom Apps` (`0xF0`) and `Menu visibility` (`0xF1`) appear at the top; toggling off `Exercise` and `Exercise Records` (`stock_hidden_mask = 0x3`, persisted to `/NAND:/wp2vis/.stock-hidden`) immediately hides and re-chains them across right-swipe and cold reboot.
2. **Grid style (`0x101EB184`):** Both **Custom Apps** and **Menu visibility** icons appear at the top; hidden stock items (`Exercise`, `Exercise Records`) are removed cleanly and remaining icons compact without gaps while preserving click targets and fisheye scroll behavior.
