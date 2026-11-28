# CMF Watch Pro 2 — Menu Visibility

**Menu visibility** toggle feature for the CMF Watch Pro 2 , built directly onto your watch's `cmf-watch-sdk` firmware (or latest from git) so all custom watch features (`Custom Apps` / App Loader, 16 app slots, widgets, app pages, watch face bootloop guard, `Weak` vibration, and channel `K`) stay intact.

It lets you hide or show any of the 25 stock menu items directly from a **"Menu visibility"** row inside the watch's stock app list (`view 0x12`), using native LVGL pill toggle switches persisted to `/NAND:/wp2vis/.stock-hidden`.

## Architecture

- **Merged firmware (`wp2vis build` / `wp2vis upgrade`)**:
  - Checks out `cmf-watch-sdk` from git (matching the watch's installed stub version via `INFO 0xFE`, or `main` with `--no-fetch` / `--sdk-ref`) into an isolated temporary worktree and overlays Menu Visibility (`fw/vis-overlay/vis.rs`) onto `wp2-stub`:
    - Hooks `APPLIST_LAYOUT` (`0x101EB160`) to read `/NAND:/wp2vis/.stock-hidden`, show both **"Custom Apps"** (`0xF0`) and **"Menu visibility"** (`0xF1`), and hide/re-chain disabled stock items.
    - Registers `VISIBILITY_VIEW_ID` (`0xF1`) in the extended view table to load `/NAND:/wp2vis/V.pkg` into `ResFbHeap` using `VisRam` (`0x3871_FCC0`, above `wp2-core::StubRam`).
    - Handles BLE slot `0xFD` (`0x90A0..=0x90A4`) for `/NAND:/wp2vis/V.pkg` so slot `0xFF` (`wp2-loader`, `L.pkg`) is never overwritten.
- **`fw/vis-ui`** (`V.pkg` on NAND, updated over BLE without OTA):
  - Renders the `"Menu visibility"` screen (`0xF1`) with the 25 stock menu names and pill toggle switches that toggle `/NAND:/wp2vis/.stock-hidden` and `VisRam.stock_hidden_mask` in place.
  - Right-swipe pops back to `0x12` natively via the stock view stack.
- **`src/wp2vis`**:
  - Python CLI (`wp2vis build`, `wp2vis flash`, `wp2vis upgrade`, `wp2vis install`, `wp2vis status`, `wp2vis remove`, `wp2vis scan`) to build the merged firmware from `cmf-watch-sdk` git, flash OTA via `cmf-watch-utils`, and install/update `vis-ui` over BLE or H4.

## Build & Verify

```bash
# 1. Build merged firmware (app-vis.bin, fw-vis.bin, loader.wp2app, vis-ui.wp2app)
uv run wp2vis build

# Or match a connected watch's exact stub version and pull latest changes from git:
uv run wp2vis build --address <WATCH_ADDR>

# 2. Run unit tests
uv run python -m unittest discover -s tests -v
```

## Flashing / Upgrading the Watch

To detect your watch's current stub version (e.g. `stub10`), pull the matching/latest `cmf-watch-sdk` firmware from git, build `target/fw-vis.bin` with Menu Visibility merged in, flash it over BLE OTA, and install `target/vis-ui.wp2app` to slot `0xFD` after reboot:

```bash
uv run wp2vis scan --show-address
uv run wp2vis upgrade --address <WATCH_ADDR>
```
wp2vis is non destructive to app-loader, flashing wp2vis patched fw will not remove apps or appsloader

Once the merged firmware is on the watch, future UI updates only need BLE (no OTA re-flash):

```bash
uv run wp2vis install --address <WATCH_ADDR> target/vis-ui.wp2app
```
