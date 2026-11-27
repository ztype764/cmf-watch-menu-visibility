# CMF Watch Pro 2 — Menu Visibility

Standalone **Menu visibility** toggle feature for the CMF Watch Pro 2 (`JX402` `1.0.0.73`) — **no App Loader required**.

It lets you hide or show any of the 25 stock menu items directly from a **"Menu visibility"** row inside the watch's stock app list (`view 0x12`), using native LVGL pill toggle switches persisted to `/NAND:/wp2vis/.stock-hidden`.

## Architecture

- **`fw/vis-stub`** (`WP2V`, flashed once into `app.bin` via OTA):
  - Hooks `APPLIST_LAYOUT` (`0x101EB160`) to read `/NAND:/wp2vis/.stock-hidden`, insert the `"Menu visibility"` row at the top of the stock menu (`0x12`), and hide/re-chain disabled stock items.
  - Registers `VISIBILITY_VIEW_ID` (`0xF1`) in the extended view table to load `/NAND:/wp2vis/V.pkg` into `ResFbHeap`.
  - Exposes a minimal BLE install/info/delete handler (`0x90A0..=0x90A4`) so the UI package on NAND can be updated over BLE without re-flashing firmware.
- **`fw/vis-ui`** (`V.pkg` on NAND, updated over BLE without OTA):
  - Renders the `"Menu visibility"` screen (`0xF1`) with the 25 stock menu names and pill toggle switches that toggle `/NAND:/wp2vis/.stock-hidden` and `StubRam.stock_hidden_mask` in place.
  - Right-swipe pops back to `0x12` natively via the stock view stack.
- **`src/wp2vis`**:
  - Python CLI to package `vis-ui`, patch `app.bin`, build full/temp OTA images and emulator NOR images, and install/update `vis-ui` over BLE (`wp2vis install`) or H4 (`--hci-port`).

> **Note:** `vis-stub` patches the same `JX402 1.0.0.73` `app.bin` hooks (`BOOT_CALL`, `BLE_CALL`, `APPLIST_LAYOUT`, `VIEW_TABLE`, `STUB_OFFSET`) as `cmf-watch-sdk`, so it is a standalone replacement rather than a side-by-side patch on top of `wp2-stub`.

## Build & Verify

```bash
# 1. Build Rust stub + relocatable UI binary
(cd fw && cargo build --release -p vis-stub -p vis-ui)

# 2. Package UI & patch app.bin
wp2vis pack target/vis-ui.bin --elf fw/target/thumbv7em-none-eabi/release/vis-ui --output target/vis-ui.wp2app
wp2vis firmware --stub target/vis-stub.bin --output target/app-vis.bin
wp2vis ota-image --app target/app-vis.bin --output target/fw-vis.bin

# 3. Run unit tests
(cd fw && cargo test -p vis-core -p vis-ui)
python -m unittest discover -s tests -v
```

## Flashing to the Watch

1. Flash `target/fw-vis.bin` once via stock BLE OTA (`cmf-watch-utils/tools/ota_client.py`).
2. Install or update the standalone visibility UI over BLE (no OTA needed for UI updates):
   ```bash
   wp2vis scan --show-address
   wp2vis install --address <WATCH_ADDR> target/vis-ui.wp2app
   ```
