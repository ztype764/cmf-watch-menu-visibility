"""Build merged firmware by overlaying Menu Visibility onto a git ref of cmf-watch-sdk."""

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from . import firmware, package, paths

SDK_REPO_URL = "https://github.com/cmf-tech-community/cmf-watch-sdk"
OVERLAY_VIS_RS = paths.ROOT / "fw" / "vis-overlay" / "vis.rs"
BUILD_META_FILE = "build-meta.json"

_APPLIST_OLD = """\
pub extern "C" fn wp2_applist_layout(view: *mut u8) -> i32 {
    let rc = stock!(STOCK_LAYOUT, fn(*mut u8) -> i32)(view);
    if rc == 0 {
        unsafe { add_row(*(view.add(0x14) as *const *mut u8)) };
    }
    rc
}"""

_APPLIST_NEW = """\
const STOCK_GRID_LAYOUT: u32 = 0x1005F181;
const GRID_DESC: u32 = 0x101EB184;
const ACTIVE_APPLIST_DESC: usize = 0x38019660;
const OBJ_SET_POS: u32 = 0x1012926D;
const OBJ_SCROLL_TO_Y: u32 = 0x1012B381;

pub extern "C" fn wp2_applist_layout(view: *mut u8) -> i32 {
    let grid = unsafe { *(ACTIVE_APPLIST_DESC as *const u32) == GRID_DESC };
    let stock_fn = if grid { STOCK_GRID_LAYOUT } else { STOCK_LAYOUT };
    let rc = stock!(stock_fn, fn(*mut u8) -> i32)(view);
    if rc == 0 {
        crate::vis::ensure_stock_mask();
        let data = unsafe { *(view.add(0x14) as *const *mut u8) };
        unsafe {
            if grid {
                hide_grid(data);
            } else {
                add_row(data);
            }
        }
    }
    rc
}"""

_APPLIST_LABEL_OLD = 'static LABEL: TextRec = TextRec { text: b"Custom Apps\\0".as_ptr(), zero: 0 };'
_APPLIST_LABEL_NEW = (
    'static LABEL: TextRec = TextRec { text: b"Custom Apps\\0".as_ptr(), zero: 0 };\n'
    'static VIS_LABEL: TextRec = TextRec { text: b"Menu visibility\\0".as_ptr(), zero: 0 };'
)

_APPLIST_CHAIN_OLD = """\
unsafe fn add_row(data: *mut u8) {
    let cont = unsafe { *(data.add(4) as *const Obj) };
    if cont.is_null() || unsafe { *data.add(8) } != ROWS || stock!(OBJ_GET_CHILD_CNT, fn(Obj) -> u32)(cont) != ROWS as u32 {
        return;
    }
    let Some((block, dsc)) = icon_block() else { return };

    // The row stays the last child: the stock fisheye walks children 0..24 and must keep seeing the stock rows.
    let get_child = stock!(OBJ_GET_CHILD, fn(Obj, i32) -> Obj);
    let align_to = stock!(OBJ_ALIGN_TO, fn(Obj, Obj, u32, i32, i32) -> ());
    let add_flag = stock!(OBJ_ADD_FLAG, fn(Obj, u32) -> ());
    let set_size = stock!(OBJ_SET_SIZE, fn(Obj, i32, i32) -> ());
    let add_cb = stock!(OBJ_ADD_EVENT_CB, fn(Obj, extern "C" fn(*mut u8), u32, *mut u8) -> *mut u8);
    let row = stock!(OBJ_CREATE, fn(Obj) -> Obj)(cont);
    let img = if row.is_null() { row } else { stock!(VIMG_CREATE, fn(Obj) -> Obj)(row) };
    if img.is_null() {
        unsafe { heap::free(RES, block) };
        return;
    }
    add_cb(img, freed, DELETE, block);
    set_size(row, 0x18A, ICON as i32);
    add_cb(row, clicked, SHORT_CLICKED, core::ptr::null_mut());
    stock!(OBJ_ALIGN, fn(Obj, u32, i32, i32) -> ())(row, ALIGN_TOP_LEFT, 0x10, 0x50);
    add_flag(img, EVENT_BUBBLE);
    stock!(VIMG_SET_SRC, fn(Obj, *const ImgDsc) -> ())(img, dsc);
    let lab = stock!(VLABEL_CREATE, fn(Obj) -> Obj)(row);
    set_size(lab, 0x172 - ICON as i32, unsafe { *(data.add(0x214) as *const i32) });
    stock!(OBJ_ADD_STYLE, fn(Obj, *mut u8, u32) -> ())(lab, unsafe { data.add(0x200) }, 0);
    stock!(VLABEL_SET_LONG_MODE, fn(Obj, u32) -> ())(lab, 3);
    stock!(VLABEL_SET_TEXT, fn(Obj, *const TextRec) -> ())(lab, &LABEL);
    add_flag(lab, EVENT_BUBBLE);
    align_to(lab, img, OUT_RIGHT_MID, 0x18, 0);

    let mut prev = row;
    for i in 0..ROWS as i32 {
        let r = get_child(cont, i);
        align_to(r, prev, OUT_BOTTOM_LEFT, 0, 8);
        prev = r;
    }
    add_cb(cont, fisheye, SCROLL, row);
    stock!(EVENT_SEND, fn(Obj, u32, *mut u8) -> u32)(cont, SCROLL, core::ptr::null_mut());
}"""

_APPLIST_CHAIN_NEW = """\
#[inline(never)]
unsafe fn make_row(
    cont: Obj,
    data: *mut u8,
    label: &'static TextRec,
    view_id: usize,
    draw: fn(&mut [u8]),
) -> Option<Obj> {
    let (block, dsc) = image_block(ICON, |px| {
        draw(px);
        true
    })?;
    let add_flag = stock!(OBJ_ADD_FLAG, fn(Obj, u32) -> ());
    let set_size = stock!(OBJ_SET_SIZE, fn(Obj, i32, i32) -> ());
    let add_cb = stock!(OBJ_ADD_EVENT_CB, fn(Obj, extern "C" fn(*mut u8), u32, *mut u8) -> *mut u8);
    let row = stock!(OBJ_CREATE, fn(Obj) -> Obj)(cont);
    let img = if row.is_null() { row } else { stock!(VIMG_CREATE, fn(Obj) -> Obj)(row) };
    if img.is_null() {
        unsafe { heap::free(RES, block) };
        return None;
    }
    add_cb(img, freed, DELETE, block);
    set_size(row, 0x18A, ICON as i32);
    add_cb(row, clicked, SHORT_CLICKED, view_id as *mut u8);
    add_flag(img, EVENT_BUBBLE);
    stock!(VIMG_SET_SRC, fn(Obj, *const ImgDsc) -> ())(img, dsc);
    let lab = stock!(VLABEL_CREATE, fn(Obj) -> Obj)(row);
    set_size(lab, 0x172 - ICON as i32, unsafe { *(data.add(0x214) as *const i32) });
    stock!(OBJ_ADD_STYLE, fn(Obj, *mut u8, u32) -> ())(lab, unsafe { data.add(0x200) }, 0);
    stock!(VLABEL_SET_LONG_MODE, fn(Obj, u32) -> ())(lab, 3);
    stock!(VLABEL_SET_TEXT, fn(Obj, *const TextRec) -> ())(lab, label);
    add_flag(lab, EVENT_BUBBLE);
    stock!(OBJ_ALIGN_TO, fn(Obj, Obj, u32, i32, i32) -> ())(lab, img, OUT_RIGHT_MID, 0x18, 0);
    Some(row)
}

unsafe fn hide_grid(data: *mut u8) {
    let cont = unsafe { *(data.add(0x134) as *const Obj) };
    let vimgs = unsafe { *(data.add(0x130) as *const *mut Obj) };
    if cont.is_null() || vimgs.is_null() || unsafe { *data.add(0x138) } != ROWS {
        return;
    }
    let mut any = false;
    for i in 0..ROWS as u32 {
        any |= crate::vis::stock_hidden(i);
    }
    if !any {
        return;
    }
    let get_child = stock!(OBJ_GET_CHILD, fn(Obj, i32) -> Obj);
    let add_flag = stock!(OBJ_ADD_FLAG, fn(Obj, u32) -> ());
    let set_pos = stock!(OBJ_SET_POS, fn(Obj, i32, i32) -> ());
    let hdr = unsafe { *(data.add(4) as *const u32) };
    let w = ((hdr >> 10) & 0x7FF) as i32;
    let h = ((hdr >> 21) & 0x3FF) as i32;
    let h_step = h + 40;
    let x_left = unsafe { *(data.add(0x148) as *const i32) };
    let step_x = w + unsafe { *(data.add(0x14C) as *const i32) };
    let stagger = unsafe { *(data.add(0x158) as *const i32) };
    let mut dst = 0usize;
    let mut tail = ROWS as usize;
    for i in 0..ROWS as i32 {
        let c = get_child(cont, i);
        if crate::vis::stock_hidden(i as u32) {
            add_flag(c, 1);
            tail -= 1;
            unsafe { *vimgs.add(tail) = c };
        } else {
            let row = (dst / 3) as i32;
            let col = dst % 3;
            let x_col = if col == 1 { 0 } else if col == 0 { 1 } else { 2 };
            set_pos(c, x_left + x_col * step_x, row * h_step + if col != 0 { stagger } else { 0 });
            unsafe { *vimgs.add(dst) = c };
            dst += 1;
        }
    }
    unsafe { *(data.add(0x13C) as *mut u32) = dst as u32 };
    stock!(OBJ_SCROLL_TO_Y, fn(Obj, i32, u32) -> ())(cont, 0, 0);
    stock!(EVENT_SEND, fn(Obj, u32, *mut u8) -> u32)(cont, SCROLL, core::ptr::null_mut());
}

unsafe fn add_row(data: *mut u8) {
    let cont = unsafe { *(data.add(4) as *const Obj) };
    if cont.is_null() || unsafe { *data.add(8) } != ROWS || stock!(OBJ_GET_CHILD_CNT, fn(Obj) -> u32)(cont) != ROWS as u32 {
        return;
    }
    let Some(row) = (unsafe { make_row(cont, data, &LABEL, 0xF0, draw_icon) }) else { return };
    stock!(OBJ_ALIGN, fn(Obj, u32, i32, i32) -> ())(row, ALIGN_TOP_LEFT, 0x10, 0x50);

    // The row stays the last child: the stock fisheye walks children 0..24 and must keep seeing the stock rows.
    let get_child = stock!(OBJ_GET_CHILD, fn(Obj, i32) -> Obj);
    let align_to = stock!(OBJ_ALIGN_TO, fn(Obj, Obj, u32, i32, i32) -> ());
    let add_flag = stock!(OBJ_ADD_FLAG, fn(Obj, u32) -> ());
    let add_cb = stock!(OBJ_ADD_EVENT_CB, fn(Obj, extern "C" fn(*mut u8), u32, *mut u8) -> *mut u8);
    let mut prev = if let Some(vis_row) = unsafe { make_row(cont, data, &VIS_LABEL, usize::from(crate::vis::VIEW_ID), crate::vis::draw_icon) } {
        align_to(vis_row, row, OUT_BOTTOM_LEFT, 0, 8);
        add_cb(cont, fisheye, SCROLL, vis_row);
        vis_row
    } else {
        row
    };
    for i in 0..ROWS as i32 {
        let r = get_child(cont, i);
        if crate::vis::stock_hidden(i as u32) {
            add_flag(r, 1);
        } else {
            align_to(r, prev, OUT_BOTTOM_LEFT, 0, 8);
            prev = r;
        }
    }
    add_cb(cont, fisheye, SCROLL, row);
    stock!(EVENT_SEND, fn(Obj, u32, *mut u8) -> u32)(cont, SCROLL, core::ptr::null_mut());
}"""

_APPLIST_CLICKED_OLD = """\
extern "C" fn clicked(_e: *mut u8) {
    stock!(OPEN_VIEW, fn(u32, u32) -> i32)(0xF0, 0);
}

// Own artwork: a filled circle with a 2x2 grid of rounded squares, antialiased; distances in 1/16 px.
fn draw_icon(out: &mut [u8]) {
    const C: i32 = ICON as i32 * 8;
    const SQ: i32 = 17 * 16;
    const GAP: i32 = 6 * 16;
    const R: i32 = 5 * 16;
    for y in 0..ICON {
        for x in 0..ICON {
            let (px, py) = (x as i32 * 16 + 8 - C, y as i32 * 16 + 8 - C);
            let circle = cover(isqrt(px * px + py * py) - C);
            // each square's centre is (SQ + GAP) / 2 from the icon centre on both axes
            let (qx, qy) = (px.abs() - (SQ + GAP) / 2, py.abs() - (SQ + GAP) / 2);
            let (qx, qy) = (qx.abs() - (SQ / 2 - R), qy.abs() - (SQ / 2 - R));
            let glyph = cover(isqrt(qx.max(0).pow(2) + qy.max(0).pow(2)) + qx.max(qy).min(0) - R);
            let c = mix(CIRCLE, GLYPH, glyph);
            let i = (y * ICON + x) * 3;
            out[i..i + 3].copy_from_slice(&[c as u8, (c >> 8) as u8, (circle * 255 / 16) as u8]);
        }
    }
}"""

_APPLIST_CLICKED_NEW = """\
extern "C" fn clicked(e: *mut u8) {
    let id = stock!(EVENT_GET_USER_DATA, fn(*mut u8) -> u32)(e);
    stock!(OPEN_VIEW, fn(u32, u32) -> i32)(id, 0);
}

fn apps_glyph(px: i32, py: i32) -> i32 {
    const SQ: i32 = 17 * 16;
    const GAP: i32 = 6 * 16;
    const R: i32 = 5 * 16;
    let (qx, qy) = (px.abs() - (SQ + GAP) / 2, py.abs() - (SQ + GAP) / 2);
    let (qx, qy) = (qx.abs() - (SQ / 2 - R), qy.abs() - (SQ / 2 - R));
    isqrt(qx.max(0).pow(2) + qy.max(0).pow(2)) + qx.max(qy).min(0) - R
}

// Own artwork: a filled circle with a 2x2 grid of rounded squares, antialiased; distances in 1/16 px.
fn draw_icon(out: &mut [u8]) {
    circle_icon(out, apps_glyph);
}

pub(crate) fn circle_icon(out: &mut [u8], glyph_d: fn(i32, i32) -> i32) {
    const C: i32 = ICON as i32 * 8;
    let mut p = out.as_mut_ptr();
    for y in 0..ICON as i32 {
        for x in 0..ICON as i32 {
            let (px, py) = (x * 16 + 8 - C, y * 16 + 8 - C);
            let circle = cover(isqrt(px * px + py * py) - C);
            let glyph = cover(glyph_d(px, py));
            let c = mix(CIRCLE, GLYPH, glyph);
            unsafe {
                p.write(c as u8);
                p.add(1).write((c >> 8) as u8);
                p.add(2).write((circle * 255 / 16) as u8);
                p = p.add(3);
            }
        }
    }
}"""


@dataclass(frozen=True)
class BuildResult:
    sdk_ref: str
    sdk_commit: str
    stub_version: int
    app_bin: Path
    ota_bin: Path
    ui_pkg: Path
    loader_pkg: Path
    cached: bool = False


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def overlay_fingerprint() -> str:
    h = hashlib.sha256()
    watch_paths = [
        Path(__file__).resolve(),
        OVERLAY_VIS_RS,
        *sorted((paths.ROOT / "fw" / "vis-core" / "src").glob("*.rs")),
        *sorted((paths.ROOT / "fw" / "vis-ui" / "src").glob("*.rs")),
    ]
    for p in watch_paths:
        if p.is_file():
            h.update(p.name.encode("utf-8"))
            h.update(b"\0")
            h.update(p.read_bytes())
            h.update(b"\0")
    return h.hexdigest()


def find_cached_build(
    output_dir: Path | None = None,
    *,
    watch_stub: int | None = None,
    sdk_ref: str | None = None,
    weak: int = 350,
    motor: int = 1000,
    version_code: int | None = None,
    temp_only: bool = False,
    ui_version: int = 1,
) -> BuildResult | None:
    target_dir = (output_dir or paths.ROOT / "target").resolve()
    meta_path = target_dir / BUILD_META_FILE
    if not meta_path.is_file():
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if watch_stub is not None and meta.get("stub_version") != watch_stub:
        return None
    if sdk_ref is not None and meta.get("sdk_ref") != sdk_ref:
        return None
    if (
        meta.get("weak") != weak
        or meta.get("motor") != motor
        or meta.get("temp_only", False) != temp_only
        or meta.get("ui_version") != ui_version
        or meta.get("overlay_sha256") != overlay_fingerprint()
    ):
        return None
    if version_code is not None and meta.get("version_code") != version_code:
        return None
    app_bin = target_dir / "app-vis.bin"
    ota_bin = target_dir / "fw-vis.bin"
    ui_pkg = target_dir / "vis-ui.wp2app"
    loader_pkg = target_dir / "loader.wp2app"
    checks = (
        (app_bin, "app_vis_sha256"),
        (ota_bin, "fw_vis_sha256"),
        (ui_pkg, "vis_ui_sha256"),
        (loader_pkg, "loader_sha256"),
    )
    for file_path, key in checks:
        expected = meta.get(key)
        if not file_path.is_file() or not expected or _sha256_file(file_path) != expected:
            return None
    return BuildResult(
        sdk_ref=str(meta["sdk_ref"]),
        sdk_commit=str(meta["sdk_commit"]),
        stub_version=int(meta["stub_version"]),
        app_bin=app_bin,
        ota_bin=ota_bin,
        ui_pkg=ui_pkg,
        loader_pkg=loader_pkg,
        cached=True,
    )


def find_sdk(*, allow_clone: bool = True, repo_url: str = SDK_REPO_URL) -> Path:
    env = os.environ.get("CMF_WATCH_SDK")
    if env:
        path = Path(env).expanduser().resolve()
        if not (path / ".git").exists():
            raise FileNotFoundError(f"CMF_WATCH_SDK={path} is not a git repository")
        return path
    sibling = paths.ROOT.parent / "cmf-watch-sdk"
    if (sibling / ".git").exists():
        return sibling
    cached = paths.ROOT / "target" / "cmf-watch-sdk"
    if (cached / ".git").exists():
        return cached
    if not allow_clone:
        raise FileNotFoundError(f"cmf-watch-sdk checkout not found at {sibling}; set CMF_WATCH_SDK")
    cached.parent.mkdir(parents=True, exist_ok=True)
    _git(cached.parent, "clone", "--tags", repo_url, str(cached))
    return cached


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if res.returncode != 0 and ("schannel" in res.stderr or "SEC_E_UNTRUSTED_ROOT" in res.stderr):
        res = subprocess.run(["git", "-c", "http.sslBackend=openssl", *args], cwd=cwd,
                             capture_output=True, text=True)
    if res.returncode != 0:
        raise ValueError(f"git {' '.join(args)} failed: {res.stderr.strip() or res.stdout.strip()}")
    return res.stdout.strip()


def fetch_sdk(sdk_dir: Path, repo_url: str | None = None) -> None:
    _git(sdk_dir, "fetch", "--tags", repo_url or "origin")


def stub_version_at(sdk_dir: Path, ref: str) -> int:
    text = _git(sdk_dir, "show", f"{ref}:fw/wp2-core/src/layout.rs")
    m = re.search(r"pub\s+const\s+STUB_VERSION:\s*u32\s*=\s*(\d+)\s*;", text)
    if not m:
        raise ValueError(f"STUB_VERSION not found in {ref}:fw/wp2-core/src/layout.rs")
    return int(m.group(1))


def resolve_ref(sdk_dir: Path, *, sdk_ref: str | None = None, watch_stub: int | None = None,
                prefer_remote: bool = True) -> str:
    if sdk_ref:
        _git(sdk_dir, "rev-parse", "--verify", f"{sdk_ref}^{{commit}}")
        return sdk_ref
    main_ref = "origin/main" if prefer_remote and _ref_exists(sdk_dir, "origin/main") else "main"
    if watch_stub is None or watch_stub <= 1:
        return main_ref
    try:
        if stub_version_at(sdk_dir, main_ref) == watch_stub:
            return main_ref
    except ValueError:
        pass
    tag = f"stub-v{watch_stub}"
    if _ref_exists(sdk_dir, tag):
        return tag
    raise ValueError(f"no cmf-watch-sdk ref matches watch stub {watch_stub} (checked {main_ref} and {tag})")


def _ref_exists(sdk_dir: Path, ref: str) -> bool:
    res = subprocess.run(["git", "rev-parse", "--verify", f"{ref}^{{commit}}"], cwd=sdk_dir,
                         capture_output=True, text=True)
    return res.returncode == 0


def _replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise ValueError(f"expected 1 occurrence in {path.name}, found {count}:\n{old[:80]}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _apply_modern_overlay(work: Path, stub_src: Path) -> None:
    # 1. lib.rs: export pub mod vis and initialize VisRam at boot
    _replace_once(stub_src / "lib.rs", "pub mod view;\n", "pub mod view;\npub mod vis;\n")
    _replace_once(
        stub_src / "lib.rs",
        "    ram.version_magic = wp2_core::layout::VERSION_MAGIC;\n",
        "    ram.version_magic = wp2_core::layout::VERSION_MAGIC;\n    vis::boot_init();\n",
    )

    # 2. view.rs: handle view 0xF1 (vis-ui at /NAND:/wp2vis/V.pkg) independently of loader state
    _replace_once(
        stub_src / "view.rs",
        "pub extern \"C\" fn wp2_view_proc(view_id: u32, msg: u32, data: *mut c_void) -> i32 {\n",
        "pub extern \"C\" fn wp2_view_proc(view_id: u32, msg: u32, data: *mut c_void) -> i32 {\n"
        "    if view_id == u32::from(crate::vis::VIEW_ID) {\n"
        "        return vis_view_proc(view_id, msg, data);\n"
        "    }\n",
    )
    _replace_once(
        stub_src / "view.rs",
        "fn loader(ram: &StubRam) -> Proc {\n",
        "fn vis_view_proc(view_id: u32, msg: u32, data: *mut c_void) -> i32 {\n"
        "    let ram = stub_ram();\n"
        "    let vram = crate::vis::vis_ram();\n"
        "    if msg == PRELOAD {\n"
        "        if vram.ui_state == 1 {\n"
        "            call_pkg(vram.ui_block, vram.ui_entry, view_id, DELETE, core::ptr::null_mut());\n"
        "        }\n"
        "        free_pkg(&mut vram.ui_block, &mut vram.ui_active);\n"
        "        vram.ui_state = match wp2_core::load::load_path(crate::vis::UI_PATH, LOADER_SLOT, &mut ram.load_file, &mut ram.load_scratch) {\n"
        "            Ok((block, h)) => {\n"
        "                vram.ui_block = block as u32;\n"
        "                vram.ui_size = h.image_size;\n"
        "                vram.ui_entry = h.entry;\n"
        "                1\n"
        "            }\n"
        "            Err(e) => if e == E_NOMEM { 3 } else { 2 },\n"
        "        };\n"
        "    }\n"
        "    if vram.ui_state != 1 {\n"
        "        return REFUSE;\n"
        "    }\n"
        "    vram.ui_active = 1;\n"
        "    let rc = call_pkg(vram.ui_block, vram.ui_entry, view_id, msg, data);\n"
        "    if msg == PRELOAD && rc < 0 {\n"
        "        free_pkg(&mut vram.ui_block, &mut vram.ui_active);\n"
        "        vram.ui_state = 3;\n"
        "        return REFUSE;\n"
        "    }\n"
        "    if msg == DELETE {\n"
        "        free_pkg(&mut vram.ui_block, &mut vram.ui_active);\n"
        "        vram.ui_state = 0;\n"
        "    }\n"
        "    rc\n"
        "}\n\n"
        "fn call_pkg(block: u32, entry: u32, view_id: u32, msg: u32, data: *mut c_void) -> i32 {\n"
        "    let f: Proc = unsafe { core::mem::transmute(((block + entry) | 1) as usize) };\n"
        "    f(view_id, msg, data)\n"
        "}\n\n"
        "fn free_pkg(block: &mut u32, active: &mut u8) {\n"
        "    unsafe { heap::free(RES, *block as *mut u8) };\n"
        "    *block = 0;\n"
        "    *active = 0;\n"
        "}\n\n"
        "fn loader(ram: &StubRam) -> Proc {\n",
    )

    # 2b. load.rs & proto.rs
    sdk_load = work / "fw" / "wp2-core" / "src" / "load.rs"
    _replace_once(
        sdk_load,
        "// Reads the package of `slot` into a fresh RES heap block and relocates it there.\n"
        "pub fn load(slot: u8, file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {\n"
        "    let path = slot_path(slot, false);\n"
        "    if fs::open(file, &path, fs::READ) < 0 {\n"
        "        return Err(E_IO);\n"
        "    }\n"
        "    let result = load_open(slot, file, scratch);\n"
        "    fs::close(file);\n"
        "    result\n"
        "}",
        "// Reads the package of `slot` into a fresh RES heap block and relocates it there.\n"
        "pub fn load(slot: u8, file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {\n"
        "    let path = slot_path(slot, false);\n"
        "    load_path(&path, slot, file, scratch)\n"
        "}\n\n"
        "pub fn load_path(path: &[u8], expect_slot: u8, file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {\n"
        "    if fs::open(file, path, fs::READ) < 0 {\n"
        "        return Err(E_IO);\n"
        "    }\n"
        "    let result = load_open(expect_slot, file, scratch);\n"
        "    fs::close(file);\n"
        "    result\n"
        "}",
    )
    sdk_proto = work / "fw" / "wp2-core" / "src" / "proto.rs"
    _replace_once(
        sdk_proto,
        "    if raw < slots || raw == LOADER_SLOT { Ok(raw) } else { Err(Status::BadRequest) }\n",
        "    if raw < slots || raw == LOADER_SLOT || raw == 0xFA { Ok(raw) } else { Err(Status::BadRequest) }\n",
    )

    # 3. applist.rs: List + Grid view menu visibility filtering & Menu visibility item
    applist = stub_src / "applist.rs"
    _replace_once(applist, _APPLIST_LABEL_OLD, _APPLIST_LABEL_NEW)
    _replace_once(
        applist,
        "unsafe fn add_row(data: *mut u8) {\n"
        "    let cont = container(data);\n"
        "    if cont.is_null() {\n"
        "        return;\n"
        "    }\n"
        "    let Some((block, dsc)) = icon_block() else { return };\n"
        "    // The row stays the last child: the stock fisheye walks children 0..24 and must keep seeing the stock rows.\n"
        "    let Some(row) = new_row(cont, data, block, dsc, &LABEL, clicked, core::ptr::null_mut()) else { return };\n"
        "    chain(cont, row, &[]);\n"
        "}",
        "unsafe fn add_row(data: *mut u8) {\n"
        "    crate::vis::ensure_stock_mask();\n"
        "    let cont = container(data);\n"
        "    if cont.is_null() {\n"
        "        return;\n"
        "    }\n"
        "    let Some((block, dsc)) = icon_block() else { return };\n"
        "    // The row stays the last child: the stock fisheye walks children 0..24 and must keep seeing the stock rows.\n"
        "    let Some(row) = new_row(cont, data, block, dsc, &LABEL, clicked, core::ptr::null_mut()) else { return };\n"
        "    let _ = image_block(ICON, |px| {\n"
        "        crate::vis::draw_icon(px);\n"
        "        true\n"
        "    })\n"
        "    .and_then(|(b, d)| new_row(cont, data, b, d, &VIS_LABEL, vis_clicked, core::ptr::null_mut()));\n"
        "    let mut hidden = [0u8; ROWS as usize];\n"
        "    let mut hn = 0;\n"
        "    let get_child = stock!(OBJ_GET_CHILD, fn(Obj, i32) -> Obj);\n"
        "    let add_flag = stock!(OBJ_ADD_FLAG, fn(Obj, u32) -> ());\n"
        "    for i in 0..ROWS {\n"
        "        if crate::vis::stock_hidden(u32::from(i)) {\n"
        "            add_flag(get_child(cont, i.into()), HIDDEN);\n"
        "            hidden[hn] = i;\n"
        "            hn += 1;\n"
        "        }\n"
        "    }\n"
        "    chain(cont, row, &hidden[..hn]);\n"
        "}",
    )
    _replace_once(
        applist,
        "pub extern \"C\" fn wp2_applist_grid(view: *mut u8) -> i32 {\n"
        "    let rc = grid_stock_layout(view);\n"
        "    if rc == 0 {\n"
        "        let data = unsafe { *(view.add(0x14) as *const *mut u8) };\n"
        "        let cont = grid_container(data);\n"
        "        if let Some(icon) = icon_block().and_then(|(block, dsc)| grid_icon(cont, block, dsc, clicked, core::ptr::null_mut())) {\n"
        "            grid(data, cont, &[icon], |_| true);\n"
        "        }\n"
        "    }\n"
        "    rc\n"
        "}",
        "pub extern \"C\" fn wp2_applist_grid(view: *mut u8) -> i32 {\n"
        "    let rc = grid_stock_layout(view);\n"
        "    if rc == 0 {\n"
        "        crate::vis::ensure_stock_mask();\n"
        "        let data = unsafe { *(view.add(0x14) as *const *mut u8) };\n"
        "        let cont = grid_container(data);\n"
        "        if !cont.is_null() {\n"
        "            let mut ours: [Obj; 2] = [core::ptr::null_mut(); 2];\n"
        "            let mut n = 0;\n"
        "            if let Some(icon) = icon_block().and_then(|(block, dsc)| grid_icon(cont, block, dsc, clicked, core::ptr::null_mut())) {\n"
        "                ours[n] = icon;\n"
        "                n += 1;\n"
        "            }\n"
        "            if let Some(vis_icon) = image_block(ICON, |px| {\n"
        "                crate::vis::draw_icon(px);\n"
        "                true\n"
        "            })\n"
        "            .and_then(|(block, dsc)| grid_icon(cont, block, dsc, vis_clicked, core::ptr::null_mut()))\n"
        "            {\n"
        "                ours[n] = vis_icon;\n"
        "                n += 1;\n"
        "            }\n"
        "            grid(data, cont, &ours[..n], |i| !crate::vis::stock_hidden(u32::from(i)));\n"
        "        }\n"
        "    }\n"
        "    rc\n"
        "}",
    )
    _replace_once(
        applist,
        _APPLIST_CLICKED_OLD.replace("0xF0", "LOADER_VIEW"),
        "extern \"C\" fn clicked(_e: *mut u8) {\n"
        "    stock!(OPEN_VIEW, fn(u32, u32) -> i32)(LOADER_VIEW, 0);\n"
        "}\n\n"
        "extern \"C\" fn vis_clicked(_e: *mut u8) {\n"
        "    stock!(OPEN_VIEW, fn(u32, u32) -> i32)(u32::from(crate::vis::VIEW_ID), 0);\n"
        "}\n"
        + _APPLIST_CLICKED_NEW.split("fn apps_glyph", 1)[1].replace(
            "(px: i32, py: i32) -> i32 {", "fn apps_glyph(px: i32, py: i32) -> i32 {"
        ),
    )
    _replace_once(applist, "fn isqrt(n: i32) -> i32 {", "pub(crate) fn isqrt(n: i32) -> i32 {")

    # 4. ble.rs: VIS_SLOT (0xFA) for /NAND:/wp2vis/V.pkg and OTA_KEY (0x90A9) over Channel K
    ble = stub_src / "ble.rs"
    ble_text = ble.read_text(encoding="utf-8")
    has_emoji_slot = "EMOJI_SLOT" in ble_text
    _replace_once(
        ble,
        "    if rc != 0 || c1 != 0xFFFF || !(INFO..=PUSH).contains(&c2) {\n",
        "    if rc != 0 || c1 != 0xFFFF || !(INFO..=crate::vis::OTA_KEY).contains(&c2) {\n",
    )
    _replace_once(
        ble,
        "fn busy(ram: &StubRam, slot: u8) -> bool {\n"
        "    if slot == LOADER_SLOT { ram.loader_active != 0 } else { slot == ram.running_slot }\n"
        "}",
        "fn busy(ram: &StubRam, slot: u8) -> bool {\n"
        "    if slot == crate::vis::VIS_SLOT {\n"
        "        crate::vis::vis_ram().ui_active != 0\n"
        "    } else if slot == LOADER_SLOT {\n"
        "        ram.loader_active != 0\n"
        "    } else {\n"
        "        slot == ram.running_slot\n"
        "    }\n"
        "}",
    )
    _replace_once(
        ble,
        "    match parse(c2, payload, crate::SLOTS) {\n",
        "    if c2 == crate::vis::OTA_KEY {\n"
        "        return if ram.chan_mode == 1 && payload.len() == 16 {\n"
        "            crate::vis::set_ota_session_key(payload);\n"
        "            status(out, Status::Ok)\n"
        "        } else {\n"
        "            status(out, Status::BadRequest)\n"
        "        };\n"
        "    }\n"
        "    match parse(c2, payload, crate::SLOTS) {\n",
    )
    if has_emoji_slot:
        _replace_once(
            ble,
            "        Ok(Request::Delete(slot)) => {\n"
            "            // stub 7: a page's app behind the face goes with its page (forget), as \"Remove page\" + Delete on the watch\n"
            "            let s = if busy(ram, slot) && (slot == LOADER_SLOT || !behind_face(ram)) {\n"
            "                Status::Busy\n"
            "            } else if slot == EMOJI_SLOT {\n"
            "                emoji_pending(None) // the stock file again from the next boot\n"
            "            } else if fs::unlink(&slot_path(slot, false)) < 0 {\n"
            "                Status::Io\n"
            "            } else {\n"
            "                cards::edit(&WP2, |f, c| cards::forget(f, c, slot));\n"
            "                drop_data(slot);\n"
            "                Status::Ok\n"
            "            };\n"
            "            status(out, s)\n"
            "        }",
            "        Ok(Request::Delete(slot)) => {\n"
            "            let vis = slot == crate::vis::VIS_SLOT;\n"
            "            let s = if busy(ram, slot) && (vis || slot == LOADER_SLOT || !behind_face(ram)) {\n"
            "                Status::Busy\n"
            "            } else if slot == EMOJI_SLOT {\n"
            "                emoji_pending(None)\n"
            "            } else if fs::unlink(&crate::vis::path_for(slot, false)) < 0 {\n"
            "                Status::Io\n"
            "            } else {\n"
            "                if !vis {\n"
            "                    cards::edit(&WP2, |f, c| cards::forget(f, c, slot));\n"
            "                    drop_data(slot);\n"
            "                }\n"
            "                Status::Ok\n"
            "            };\n"
            "            status(out, s)\n"
            "        }",
        )
    else:
        _replace_once(
            ble,
            "        Ok(Request::Delete(slot)) => {\n"
            "            // stub 7: a page's app behind the face goes with its page (forget), as \"Remove page\" + Delete on the watch\n"
            "            let s = if busy(ram, slot) && (slot == LOADER_SLOT || !behind_face(ram)) {\n"
            "                Status::Busy\n"
            "            } else if fs::unlink(&slot_path(slot, false)) < 0 {\n"
            "                Status::Io\n"
            "            } else {\n"
            "                cards::edit(&WP2, |f, c| cards::forget(f, c, slot));\n"
            "                drop_data(slot);\n"
            "                Status::Ok\n"
            "            };\n"
            "            status(out, s)\n"
            "        }",
            "        Ok(Request::Delete(slot)) => {\n"
            "            let vis = slot == crate::vis::VIS_SLOT;\n"
            "            let s = if busy(ram, slot) && (vis || slot == LOADER_SLOT || !behind_face(ram)) {\n"
            "                Status::Busy\n"
            "            } else if fs::unlink(&crate::vis::path_for(slot, false)) < 0 {\n"
            "                Status::Io\n"
            "            } else {\n"
            "                if !vis {\n"
            "                    cards::edit(&WP2, |f, c| cards::forget(f, c, slot));\n"
            "                    drop_data(slot);\n"
            "                }\n"
            "                Status::Ok\n"
            "            };\n"
            "            status(out, s)\n"
            "        }",
        )
    _replace_once(
        ble,
        "fn info(slot: u8, out: &mut [u8; MAX_REPLY]) -> usize {\n"
        "    let mut file: File = [0; 0x2C];\n"
        "    out[0] = Status::Ok as u8;\n"
        "    if fs::open(&mut file, &slot_path(slot, false), fs::READ) < 0 {\n",
        "fn info(slot: u8, out: &mut [u8; MAX_REPLY]) -> usize {\n"
        "    let mut file: File = [0; 0x2C];\n"
        "    out[0] = Status::Ok as u8;\n"
        "    if fs::open(&mut file, &crate::vis::path_for(slot, false), fs::READ) < 0 {\n",
    )
    _replace_once(
        ble,
        "        fs::unlink(&slot_path(ram.xfer_slot, true));\n",
        "        fs::unlink(&crate::vis::path_for(ram.xfer_slot, true));\n",
    )
    if has_emoji_slot:
        _replace_once(
            ble,
            "    if busy(ram, slot) && !behind_face(ram) {\n"
            "        return Status::Busy;\n"
            "    }\n"
            "    let limit = match slot { LOADER_SLOT => LOADER_SIZE, SHELL_SLOT => SHELL_SIZE, _ => APP_SIZE };\n"
            "    let bad = if slot == EMOJI_SLOT {\n"
            "        !(emoji::HEAD + emoji::ENTRY + emoji::GLYPH..=emoji::MAX_SIZE).contains(&size)\n"
            "    } else {\n"
            "        (size as usize) < HEADER_SIZE || size > HEADER_SIZE as u32 + 2 * limit\n"
            "    };\n"
            "    if bad {\n"
            "        return Status::BadRequest;\n"
            "    }\n"
            "    abort(ram);\n"
            "    let rc = fs::mkdir(DIR);\n"
            "    if rc < 0 && rc != EEXIST {\n"
            "        return Status::Io;\n"
            "    }\n"
            "    let tmp = slot_path(slot, true);\n",
            "    let vis = slot == crate::vis::VIS_SLOT;\n"
            "    if busy(ram, slot) && (vis || !behind_face(ram)) {\n"
            "        return Status::Busy;\n"
            "    }\n"
            "    let limit = if vis { LOADER_SIZE } else { match slot { LOADER_SLOT => LOADER_SIZE, SHELL_SLOT => SHELL_SIZE, _ => APP_SIZE } };\n"
            "    let bad = if slot == EMOJI_SLOT {\n"
            "        !(emoji::HEAD + emoji::ENTRY + emoji::GLYPH..=emoji::MAX_SIZE).contains(&size)\n"
            "    } else {\n"
            "        (size as usize) < HEADER_SIZE || size > HEADER_SIZE as u32 + 2 * limit\n"
            "    };\n"
            "    if bad {\n"
            "        return Status::BadRequest;\n"
            "    }\n"
            "    abort(ram);\n"
            "    let rc = fs::mkdir(if vis { crate::vis::DIR } else { DIR });\n"
            "    if rc < 0 && rc != EEXIST {\n"
            "        return Status::Io;\n"
            "    }\n"
            "    let tmp = crate::vis::path_for(slot, true);\n",
        )
        _replace_once(
            ble,
            "    let tmp = slot_path(slot, true);\n"
            "    let s = if slot == EMOJI_SLOT { verify_emoji(ram, &tmp) } else { verify(ram, &tmp) };\n"
            "    let s = match s {\n"
            "        Status::Ok if slot == EMOJI_SLOT => emoji_pending(Some(&tmp)),\n"
            "        Status::Ok => {\n"
            "            if name(&slot_path(slot, false)) != name(&tmp) {\n"
            "                drop_data(slot);\n"
            "            }\n"
            "            fs::unlink(&slot_path(slot, false));\n"
            "            if fs::rename(&tmp, &slot_path(slot, false)) < 0 { Status::Io } else { Status::Ok }\n"
            "        }\n"
            "        s => s,\n"
            "    };\n"
            "    if s != Status::Ok {\n"
            "        fs::unlink(&tmp);\n"
            "    } else if cfg!(feature = \"figos\") && slot == WASM_SLOT {\n"
            "        // a figOS app: figOS installs it now (its console's `pkg`, figOS boards/wp2/board.c), or at its next start\n"
            "        ram.inbox.push(ram.running_slot, b\"pkg\");\n"
            "    } else if busy(ram, slot) {\n"
            "        ram.reload = 1;\n"
            "    }\n",
            "    let vis = slot == crate::vis::VIS_SLOT;\n"
            "    let tmp = crate::vis::path_for(slot, true);\n"
            "    let dst = crate::vis::path_for(slot, false);\n"
            "    let s = if slot == EMOJI_SLOT { verify_emoji(ram, &tmp) } else { verify(ram, &tmp) };\n"
            "    let s = match s {\n"
            "        Status::Ok if slot == EMOJI_SLOT => emoji_pending(Some(&tmp)),\n"
            "        Status::Ok => {\n"
            "            if !vis && name(&dst) != name(&tmp) {\n"
            "                drop_data(slot);\n"
            "            }\n"
            "            fs::unlink(&dst);\n"
            "            if fs::rename(&tmp, &dst) < 0 { Status::Io } else { Status::Ok }\n"
            "        }\n"
            "        s => s,\n"
            "    };\n"
            "    if s != Status::Ok {\n"
            "        fs::unlink(&tmp);\n"
            "    } else if cfg!(feature = \"figos\") && slot == WASM_SLOT {\n"
            "        // a figOS app: figOS installs it now (its console's `pkg`, figOS boards/wp2/board.c), or at its next start\n"
            "        ram.inbox.push(ram.running_slot, b\"pkg\");\n"
            "    } else if !vis && busy(ram, slot) {\n"
            "        ram.reload = 1;\n"
            "    }\n",
        )
    else:
        _replace_once(
            ble,
            "    if busy(ram, slot) && !behind_face(ram) {\n"
            "        return Status::Busy;\n"
            "    }\n"
            "    let limit = match slot { LOADER_SLOT => LOADER_SIZE, SHELL_SLOT => SHELL_SIZE, _ => APP_SIZE };\n"
            "    if (size as usize) < HEADER_SIZE || size > HEADER_SIZE as u32 + 2 * limit {\n"
            "        return Status::BadRequest;\n"
            "    }\n"
            "    abort(ram);\n"
            "    let rc = fs::mkdir(DIR);\n"
            "    if rc < 0 && rc != EEXIST {\n"
            "        return Status::Io;\n"
            "    }\n"
            "    let tmp = slot_path(slot, true);\n",
            "    let vis = slot == crate::vis::VIS_SLOT;\n"
            "    if busy(ram, slot) && (vis || !behind_face(ram)) {\n"
            "        return Status::Busy;\n"
            "    }\n"
            "    let limit = if vis { LOADER_SIZE } else { match slot { LOADER_SLOT => LOADER_SIZE, SHELL_SLOT => SHELL_SIZE, _ => APP_SIZE } };\n"
            "    if (size as usize) < HEADER_SIZE || size > HEADER_SIZE as u32 + 2 * limit {\n"
            "        return Status::BadRequest;\n"
            "    }\n"
            "    abort(ram);\n"
            "    let rc = fs::mkdir(if vis { crate::vis::DIR } else { DIR });\n"
            "    if rc < 0 && rc != EEXIST {\n"
            "        return Status::Io;\n"
            "    }\n"
            "    let tmp = crate::vis::path_for(slot, true);\n",
        )
        _replace_once(
            ble,
            "    let tmp = slot_path(slot, true);\n"
            "    let s = match verify(ram, &tmp) {\n"
            "        Status::Ok => {\n"
            "            if name(&slot_path(slot, false)) != name(&tmp) {\n"
            "                drop_data(slot);\n"
            "            }\n"
            "            fs::unlink(&slot_path(slot, false));\n"
            "            if fs::rename(&tmp, &slot_path(slot, false)) < 0 { Status::Io } else { Status::Ok }\n"
            "        }\n"
            "        s => s,\n"
            "    };\n"
            "    if s != Status::Ok {\n"
            "        fs::unlink(&tmp);\n"
            "    } else if cfg!(feature = \"figos\") && slot == WASM_SLOT {\n"
            "        // a figOS app: figOS installs it now (its console's `pkg`, figOS boards/wp2/board.c), or at its next start\n"
            "        ram.inbox.push(ram.running_slot, b\"pkg\");\n"
            "    } else if busy(ram, slot) {\n"
            "        ram.reload = 1;\n"
            "    }\n",
            "    let vis = slot == crate::vis::VIS_SLOT;\n"
            "    let tmp = crate::vis::path_for(slot, true);\n"
            "    let dst = crate::vis::path_for(slot, false);\n"
            "    let s = match verify(ram, &tmp) {\n"
            "        Status::Ok => {\n"
            "            if !vis && name(&dst) != name(&tmp) {\n"
            "                drop_data(slot);\n"
            "            }\n"
            "            fs::unlink(&dst);\n"
            "            if fs::rename(&tmp, &dst) < 0 { Status::Io } else { Status::Ok }\n"
            "        }\n"
            "        s => s,\n"
            "    };\n"
            "    if s != Status::Ok {\n"
            "        fs::unlink(&tmp);\n"
            "    } else if cfg!(feature = \"figos\") && slot == WASM_SLOT {\n"
            "        // a figOS app: figOS installs it now (its console's `pkg`, figOS boards/wp2/board.c), or at its next start\n"
            "        ram.inbox.push(ram.running_slot, b\"pkg\");\n"
            "    } else if !vis && busy(ram, slot) {\n"
            "        ram.reload = 1;\n"
            "    }\n",
        )
    _replace_once(
        ble,
        "    let h = parse_header(&raw).ok().filter(|h| check_slot(h, ram.xfer_slot).is_ok());\n",
        "    let check_as = if ram.xfer_slot == crate::vis::VIS_SLOT { LOADER_SLOT } else { ram.xfer_slot };\n"
        "    let h = parse_header(&raw).ok().filter(|h| check_slot(h, check_as).is_ok());\n",
    )

    # 5. firmware.py: register view 0xF1 (VISIBILITY_VIEW_ID) in the relocated VIEW_TABLE
    sdk_fw = work / "src" / "wp2apps" / "firmware.py"
    _replace_once(
        sdk_fw,
        "VIEW_ID = 0xF0\n",
        "VIEW_ID = 0xF0\nVISIBILITY_VIEW_ID = 0xF1\n",
    )
    _replace_once(
        sdk_fw,
        "    for view_id in (VIEW_ID, *PAGE_VIEWS):\n",
        "    for view_id in (VIEW_ID, VISIBILITY_VIEW_ID, *PAGE_VIEWS):\n",
    )


def apply_overlay(work: Path) -> None:
    """Apply Menu Visibility onto an isolated cmf-watch-sdk worktree."""
    stub_src = work / "fw" / "wp2-stub" / "src"
    shutil.copyfile(OVERLAY_VIS_RS, stub_src / "vis.rs")

    # Modern SDK (stub >= 14): wp2-stub is a library + firmwares/fmc/wp2-stub binary, and paths.py still runs fwkit.
    if (stub_src / "lib.rs").is_file():
        _apply_modern_overlay(work, stub_src)
        sdk_paths = work / "src" / "wp2apps" / "paths.py"
        _replace_once(
            sdk_paths,
            "def fwkit(*args) -> str:\n"
            "    try:\n"
            '        return subprocess.run(["uv", "run", "--locked", "fwkit", *map(str, args)], cwd=ROOT, check=True,\n'
            "                              capture_output=True, text=True).stdout\n",
            "def fwkit(*args) -> str:\n"
            "    import shutil, sys\n"
            '    exe = Path(sys.executable).with_name("fwkit.exe" if sys.platform == "win32" else "fwkit")\n'
            '    cmd = [str(exe)] if exe.is_file() else ([shutil.which("fwkit")] if shutil.which("fwkit") else ["uv", "run", "--locked", "fwkit"])\n'
            "    try:\n"
            "        return subprocess.run([*cmd, *map(str, args)], cwd=ROOT, check=True,\n"
            "                              capture_output=True, text=True).stdout\n",
        )
        return

    # Legacy SDK (stub <= 13): single-binary fw/wp2-stub/src/main.rs layout.
    # 1. main.rs: declare mod vis and initialize VisRam at boot
    _replace_once(stub_src / "main.rs", "mod view;\n", "mod view;\nmod vis;\n")
    _replace_once(
        stub_src / "main.rs",
        "    ram.version_magic = wp2_core::layout::VERSION_MAGIC;\n",
        "    ram.version_magic = wp2_core::layout::VERSION_MAGIC;\n    vis::boot_init();\n",
    )

    # 2. view.rs: share PRELOAD/DELETE dispatch for view 0xF1 alongside loader/page views
    _replace_once(
        stub_src / "view.rs",
        "pub extern \"C\" fn wp2_view_proc(view_id: u32, msg: u32, data: *mut c_void) -> i32 {\n"
        "    let ram = stub_ram();\n"
        "    ram.trace[ram.trace_head as usize % ram.trace.len()] = (msg << 16) | view_id;\n"
        "    ram.trace_head = ram.trace_head.wrapping_add(1);\n"
        "    if msg != PRELOAD && ram.loader_state == 1 && u32::from(ram.loader_view) != view_id {\n"
        "        return 0; // a view whose instance another view took over\n"
        "    }\n"
        "    if msg == FOCUS || msg == DEFOCUS {\n"
        "        ram.loader_focus = (msg == FOCUS) as u8;\n"
        "    }\n"
        "    if msg == FOCUS && ram.reload != 0 && ram.loader_state == 1 {\n"
        "        // a new loader or page app arrived while this page was behind the face (ble.rs `end`): drop the old instance\n"
        "        // and load the new one as a PRELOAD would; its preload asks the stock for a fresh LAYOUT, which starts the app\n"
        "        if wp2_view_proc(view_id, PRELOAD, core::ptr::null_mut()) < 0 {\n"
        "            return REFUSE;\n"
        "        }\n"
        "    }\n"
        "    if msg == PRELOAD {\n"
        "        ram.reload = 0;\n"
        "        ram.loader_view = view_id as u16;\n"
        "        if ram.loader_state == 1 {\n"
        "            // a second PRELOAD without DELETE: let the old instance free its framebuffer first\n"
        "            loader(ram)(view_id, DELETE, core::ptr::null_mut());\n"
        "        }\n"
        "        release(ram);\n"
        "        match load(LOADER_SLOT, &mut ram.load_file, &mut ram.load_scratch) {\n"
        "            Ok((block, h)) => {\n"
        "                ram.loader_block = block as u32;\n"
        "                ram.loader_size = h.image_size;\n"
        "                ram.loader_entry = h.entry;\n"
        "                ram.loader_state = 1;\n"
        "            }\n"
        "            Err(e) => ram.loader_state = if e == E_NOMEM { 3 } else { 2 },\n"
        "        }\n"
        "    }\n"
        "    if ram.loader_state != 1 {\n"
        "        ram.launch = 0; // a widget tap must not start its app on a later, unrelated menu open\n"
        "        return REFUSE;\n"
        "    }\n"
        "    ram.loader_active = 1;\n"
        "    let rc = loader(ram)(view_id, msg, data);\n"
        "    if msg == PRELOAD && rc < 0 {\n"
        "        release(ram);\n"
        "        ram.loader_state = 3;\n"
        "        return REFUSE;\n"
        "    }\n"
        "    if msg == DELETE {\n"
        "        ram.loader_focus = 0;\n"
        "        release(ram);\n"
        "        ram.loader_state = 0;\n"
        "    }\n"
        "    rc\n"
        "}\n\n"
        "fn loader(ram: &StubRam) -> Proc {\n"
        "    unsafe { core::mem::transmute(((ram.loader_block + ram.loader_entry) | 1) as usize) }\n"
        "}\n\n"
        "fn release(ram: &mut StubRam) {\n"
        "    unsafe { heap::free(RES, ram.loader_block as *mut u8) };\n"
        "    ram.loader_block = 0;\n"
        "    ram.loader_active = 0;\n"
        "}",
        "pub extern \"C\" fn wp2_view_proc(view_id: u32, msg: u32, data: *mut c_void) -> i32 {\n"
        "    let ram = stub_ram();\n"
        "    let vis = view_id == u32::from(crate::vis::VIEW_ID);\n"
        "    if !vis {\n"
        "        ram.trace[ram.trace_head as usize % ram.trace.len()] = (msg << 16) | view_id;\n"
        "        ram.trace_head = ram.trace_head.wrapping_add(1);\n"
        "        if msg != PRELOAD && ram.loader_state == 1 && u32::from(ram.loader_view) != view_id {\n"
        "            return 0;\n"
        "        }\n"
        "        if msg == FOCUS || msg == DEFOCUS {\n"
        "            ram.loader_focus = (msg == FOCUS) as u8;\n"
        "        }\n"
        "        if msg == FOCUS && ram.reload != 0 && ram.loader_state == 1 {\n"
        "            if wp2_view_proc(view_id, PRELOAD, core::ptr::null_mut()) < 0 {\n"
        "                return REFUSE;\n"
        "            }\n"
        "        }\n"
        "    }\n"
        "    let vram = crate::vis::vis_ram();\n"
        "    if msg == PRELOAD {\n"
        "        if !vis {\n"
        "            ram.reload = 0;\n"
        "            ram.loader_view = view_id as u16;\n"
        "        }\n"
        "        let (cur_state, cur_blk, cur_ent) = if vis {\n"
        "            (vram.ui_state, vram.ui_block, vram.ui_entry)\n"
        "        } else {\n"
        "            (ram.loader_state, ram.loader_block, ram.loader_entry)\n"
        "        };\n"
        "        if cur_state == 1 {\n"
        "            call_pkg(cur_blk, cur_ent, view_id, DELETE, core::ptr::null_mut());\n"
        "        }\n"
        "        if vis {\n"
        "            free_pkg(&mut vram.ui_block, &mut vram.ui_active);\n"
        "        } else {\n"
        "            free_pkg(&mut ram.loader_block, &mut ram.loader_active);\n"
        "        }\n"
        "        let loaded = if vis {\n"
        "            wp2_core::load::load_path(crate::vis::UI_PATH, LOADER_SLOT, &mut ram.load_file, &mut ram.load_scratch)\n"
        "        } else {\n"
        "            load(LOADER_SLOT, &mut ram.load_file, &mut ram.load_scratch)\n"
        "        };\n"
        "        let st = match loaded {\n"
        "            Ok((block, h)) => {\n"
        "                if vis {\n"
        "                    vram.ui_block = block as u32;\n"
        "                    vram.ui_size = h.image_size;\n"
        "                    vram.ui_entry = h.entry;\n"
        "                } else {\n"
        "                    ram.loader_block = block as u32;\n"
        "                    ram.loader_size = h.image_size;\n"
        "                    ram.loader_entry = h.entry;\n"
        "                }\n"
        "                1\n"
        "            }\n"
        "            Err(e) => if e == E_NOMEM { 3 } else { 2 },\n"
        "        };\n"
        "        if vis { vram.ui_state = st; } else { ram.loader_state = st; }\n"
        "    }\n"
        "    let (state, active, blk, ent) = if vis {\n"
        "        (&mut vram.ui_state, &mut vram.ui_active, &mut vram.ui_block, vram.ui_entry)\n"
        "    } else {\n"
        "        (&mut ram.loader_state, &mut ram.loader_active, &mut ram.loader_block, ram.loader_entry)\n"
        "    };\n"
        "    if *state != 1 {\n"
        "        if !vis {\n"
        "            ram.launch = 0;\n"
        "        }\n"
        "        return REFUSE;\n"
        "    }\n"
        "    *active = 1;\n"
        "    let rc = call_pkg(*blk, ent, view_id, msg, data);\n"
        "    if msg == PRELOAD && rc < 0 {\n"
        "        free_pkg(blk, active);\n"
        "        *state = 3;\n"
        "        return REFUSE;\n"
        "    }\n"
        "    if msg == DELETE {\n"
        "        if !vis {\n"
        "            ram.loader_focus = 0;\n"
        "        }\n"
        "        free_pkg(blk, active);\n"
        "        *state = 0;\n"
        "    }\n"
        "    rc\n"
        "}\n\n"
        "fn call_pkg(block: u32, entry: u32, view_id: u32, msg: u32, data: *mut c_void) -> i32 {\n"
        "    let f: Proc = unsafe { core::mem::transmute(((block + entry) | 1) as usize) };\n"
        "    f(view_id, msg, data)\n"
        "}\n\n"
        "fn free_pkg(block: &mut u32, active: &mut u8) {\n"
        "    unsafe { heap::free(RES, *block as *mut u8) };\n"
        "    *block = 0;\n"
        "    *active = 0;\n"
        "}",
    )

    # 2b. wp2-core/src/load.rs: share package loader with vis::view_proc
    sdk_load = work / "fw" / "wp2-core" / "src" / "load.rs"
    _replace_once(
        sdk_load,
        "// Reads the package of `slot` into a fresh RES heap block and relocates it there.\n"
        "pub fn load(slot: u8, file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {\n"
        "    let path = slot_path(slot, false);\n"
        "    if fs::open(file, &path, fs::READ) < 0 {\n"
        "        return Err(E_IO);\n"
        "    }\n"
        "    let result = load_open(slot, file, scratch);\n"
        "    fs::close(file);\n"
        "    result\n"
        "}",
        "// Reads the package of `slot` into a fresh RES heap block and relocates it there.\n"
        "pub fn load(slot: u8, file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {\n"
        "    let path = slot_path(slot, false);\n"
        "    load_path(&path, slot, file, scratch)\n"
        "}\n\n"
        "pub fn load_path(path: &[u8], expect_slot: u8, file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {\n"
        "    if fs::open(file, path, fs::READ) < 0 {\n"
        "        return Err(E_IO);\n"
        "    }\n"
        "    let result = load_open(expect_slot, file, scratch);\n"
        "    fs::close(file);\n"
        "    result\n"
        "}",
    )

    # 2c. wp2-core/src/proto.rs: allow VIS_SLOT (0xFA) directly in parse() to save ble.rs code size
    sdk_proto = work / "fw" / "wp2-core" / "src" / "proto.rs"
    _replace_once(
        sdk_proto,
        "    if raw < SLOTS || raw == LOADER_SLOT { Ok(raw) } else { Err(Status::BadRequest) }\n",
        "    if raw < SLOTS || raw == LOADER_SLOT || raw == 0xFA { Ok(raw) } else { Err(Status::BadRequest) }\n",
    )

    # 3. applist.rs: add Menu visibility row, share row/icon helpers, and filter hidden stock rows
    applist = stub_src / "applist.rs"
    _replace_once(applist, _APPLIST_OLD, _APPLIST_NEW)
    _replace_once(applist, _APPLIST_LABEL_OLD, _APPLIST_LABEL_NEW)
    _replace_once(applist, _APPLIST_CHAIN_OLD, _APPLIST_CHAIN_NEW)
    _replace_once(applist, _APPLIST_CLICKED_OLD, _APPLIST_CLICKED_NEW)
    _replace_once(applist, "fn isqrt(n: i32) -> i32 {", "pub(crate) fn isqrt(n: i32) -> i32 {")

    # 4. ble.rs: add VIS_SLOT (0xFD) for /NAND:/wp2vis/V.pkg and OTA_KEY (0x90A9) over Channel K
    ble = stub_src / "ble.rs"
    _replace_once(
        ble,
        "    if rc != 0 || c1 != 0xFFFF || !(INFO..=PUSH).contains(&c2) {\n",
        "    if rc != 0 || c1 != 0xFFFF || !(INFO..=crate::vis::OTA_KEY).contains(&c2) {\n",
    )
    _replace_once(
        ble,
        "fn busy(ram: &StubRam, slot: u8) -> bool {\n"
        "    if slot == LOADER_SLOT { ram.loader_active != 0 } else { slot == ram.running_slot }\n"
        "}",
        "fn busy(ram: &StubRam, slot: u8) -> bool {\n"
        "    if slot == crate::vis::VIS_SLOT {\n"
        "        crate::vis::vis_ram().ui_active != 0\n"
        "    } else if slot == LOADER_SLOT {\n"
        "        ram.loader_active != 0\n"
        "    } else {\n"
        "        slot == ram.running_slot\n"
        "    }\n"
        "}",
    )
    _replace_once(
        ble,
        "    match parse(c2, payload) {\n",
        "    if c2 == crate::vis::OTA_KEY {\n"
        "        return if ram.chan_mode == 1 && payload.len() == 16 {\n"
        "            crate::vis::set_ota_session_key(payload);\n"
        "            status(out, Status::Ok)\n"
        "        } else {\n"
        "            status(out, Status::BadRequest)\n"
        "        };\n"
        "    }\n"
        "    match parse(c2, payload) {\n",
    )
    _replace_once(
        ble,
        "        Ok(Request::Delete(slot)) => {\n"
        "            // stub 7: a page's app behind the face goes with its page (forget), as \"Remove page\" + Delete on the watch\n"
        "            let s = if busy(ram, slot) && (slot == LOADER_SLOT || !behind_face(ram)) {\n"
        "                Status::Busy\n"
        "            } else if fs::unlink(&slot_path(slot, false)) < 0 {\n"
        "                Status::Io\n"
        "            } else {\n"
        "                forget(slot);\n"
        "                drop_data(slot);\n"
        "                Status::Ok\n"
        "            };\n"
        "            status(out, s)\n"
        "        }",
        "        Ok(Request::Delete(slot)) => {\n"
        "            let vis = slot == crate::vis::VIS_SLOT;\n"
        "            let s = if busy(ram, slot) && (vis || slot == LOADER_SLOT || !behind_face(ram)) {\n"
        "                Status::Busy\n"
        "            } else if fs::unlink(&crate::vis::path_for(slot, false)) < 0 {\n"
        "                Status::Io\n"
        "            } else {\n"
        "                if !vis {\n"
        "                    forget(slot);\n"
        "                    drop_data(slot);\n"
        "                }\n"
        "                Status::Ok\n"
        "            };\n"
        "            status(out, s)\n"
        "        }",
    )
    _replace_once(
        ble,
        "fn info(slot: u8, out: &mut [u8; MAX_REPLY]) -> usize {\n"
        "    let mut file: File = [0; 0x2C];\n"
        "    out[0] = Status::Ok as u8;\n"
        "    if fs::open(&mut file, &slot_path(slot, false), fs::READ) < 0 {\n",
        "fn info(slot: u8, out: &mut [u8; MAX_REPLY]) -> usize {\n"
        "    let mut file: File = [0; 0x2C];\n"
        "    out[0] = Status::Ok as u8;\n"
        "    if fs::open(&mut file, &crate::vis::path_for(slot, false), fs::READ) < 0 {\n",
    )
    _replace_once(
        ble,
        "        fs::unlink(&slot_path(ram.xfer_slot, true));\n",
        "        fs::unlink(&crate::vis::path_for(ram.xfer_slot, true));\n",
    )
    _replace_once(
        ble,
        "    if busy(ram, slot) && !behind_face(ram) {\n"
        "        return Status::Busy;\n"
        "    }\n"
        "    let limit = if slot == LOADER_SLOT { LOADER_SIZE } else { APP_SIZE };\n"
        "    if (size as usize) < HEADER_SIZE || size > HEADER_SIZE as u32 + 2 * limit {\n"
        "        return Status::BadRequest;\n"
        "    }\n"
        "    abort(ram);\n"
        "    let rc = fs::mkdir(DIR);\n"
        "    if rc < 0 && rc != EEXIST {\n"
        "        return Status::Io;\n"
        "    }\n"
        "    let tmp = slot_path(slot, true);\n",
        "    let vis = slot == crate::vis::VIS_SLOT;\n"
        "    if busy(ram, slot) && (vis || !behind_face(ram)) {\n"
        "        return Status::Busy;\n"
        "    }\n"
        "    let limit = if slot == LOADER_SLOT || vis { LOADER_SIZE } else { APP_SIZE };\n"
        "    if (size as usize) < HEADER_SIZE || size > HEADER_SIZE as u32 + 2 * limit {\n"
        "        return Status::BadRequest;\n"
        "    }\n"
        "    abort(ram);\n"
        "    let rc = fs::mkdir(if vis { crate::vis::DIR } else { DIR });\n"
        "    if rc < 0 && rc != EEXIST {\n"
        "        return Status::Io;\n"
        "    }\n"
        "    let tmp = crate::vis::path_for(slot, true);\n",
    )
    _replace_once(
        ble,
        "    let tmp = slot_path(slot, true);\n"
        "    let s = match verify(ram, &tmp) {\n"
        "        Status::Ok => {\n"
        "            if name(&slot_path(slot, false)) != name(&tmp) {\n"
        "                drop_data(slot);\n"
        "            }\n"
        "            fs::unlink(&slot_path(slot, false));\n"
        "            if fs::rename(&tmp, &slot_path(slot, false)) < 0 { Status::Io } else { Status::Ok }\n"
        "        }\n"
        "        s => s,\n"
        "    };\n"
        "    if s != Status::Ok {\n"
        "        fs::unlink(&tmp);\n"
        "    } else if busy(ram, slot) {\n"
        "        ram.reload = 1;\n"
        "    }\n",
        "    let vis = slot == crate::vis::VIS_SLOT;\n"
        "    let tmp = crate::vis::path_for(slot, true);\n"
        "    let dst = crate::vis::path_for(slot, false);\n"
        "    let s = match verify(ram, &tmp) {\n"
        "        Status::Ok => {\n"
        "            if !vis && name(&dst) != name(&tmp) {\n"
        "                drop_data(slot);\n"
        "            }\n"
        "            fs::unlink(&dst);\n"
        "            if fs::rename(&tmp, &dst) < 0 { Status::Io } else { Status::Ok }\n"
        "        }\n"
        "        s => s,\n"
        "    };\n"
        "    if s != Status::Ok {\n"
        "        fs::unlink(&tmp);\n"
        "    } else if !vis && busy(ram, slot) {\n"
        "        ram.reload = 1;\n"
        "    }\n",
    )
    _replace_once(
        ble,
        "    let h = parse_header(&raw).ok().filter(|h| check_slot(h, ram.xfer_slot).is_ok());\n",
        "    let check_as = if ram.xfer_slot == crate::vis::VIS_SLOT { LOADER_SLOT } else { ram.xfer_slot };\n"
        "    let h = parse_header(&raw).ok().filter(|h| check_slot(h, check_as).is_ok());\n",
    )

    # 5. firmware.py: register view 0xF1 (VISIBILITY_VIEW_ID) in the relocated VIEW_TABLE
    #    and hook Waterfall ("Grid" menu style) alongside List view.
    sdk_fw = work / "src" / "wp2apps" / "firmware.py"
    _replace_once(
        sdk_fw,
        "VIEW_ID = 0xF0\n",
        "VIEW_ID = 0xF0\nVISIBILITY_VIEW_ID = 0xF1\n"
        "APPLIST_GRID_LAYOUT = 0x101EB190\nSTOCK_GRID_LAYOUT = 0x1005F181\n",
    )
    _replace_once(
        sdk_fw,
        "    for view_id in (VIEW_ID, *PAGE_VIEWS):\n",
        "    for view_id in (VIEW_ID, VISIBILITY_VIEW_ID, *PAGE_VIEWS):\n",
    )
    _replace_once(
        sdk_fw,
        '    if applist:\n        put(out, APPLIST_LAYOUT, struct.pack("<I", STOCK_APPLIST_LAYOUT), struct.pack("<I", applist))\n',
        '    if applist:\n'
        '        put(out, APPLIST_LAYOUT, struct.pack("<I", STOCK_APPLIST_LAYOUT), struct.pack("<I", applist))\n'
        '        put(out, APPLIST_GRID_LAYOUT, struct.pack("<I", STOCK_GRID_LAYOUT), struct.pack("<I", applist))\n',
    )

    # 6. paths.py: reuse the active venv's fwkit directly instead of creating a nested uv env in the worktree
    sdk_paths = work / "src" / "wp2apps" / "paths.py"
    _replace_once(
        sdk_paths,
        "def fwkit(*args) -> str:\n"
        "    try:\n"
        '        return subprocess.run(["uv", "run", "--locked", "fwkit", *map(str, args)], cwd=ROOT, check=True,\n'
        "                              capture_output=True, text=True).stdout\n",
        "def fwkit(*args) -> str:\n"
        "    import shutil, sys\n"
        '    exe = Path(sys.executable).with_name("fwkit.exe" if sys.platform == "win32" else "fwkit")\n'
        '    cmd = [str(exe)] if exe.is_file() else ([shutil.which("fwkit")] if shutil.which("fwkit") else ["uv", "run", "--locked", "fwkit"])\n'
        "    try:\n"
        "        return subprocess.run([*cmd, *map(str, args)], cwd=ROOT, check=True,\n"
        "                              capture_output=True, text=True).stdout\n",
    )


def _cargo_cmd_and_env() -> tuple[list[str], dict[str, str]]:
    env = os.environ.copy()
    if os.name == "nt":
        extra = [p for p in (r"C:\msys64\mingw64\bin", r"C:\msys64\ucrt64\bin",
                             r"C:\Tools\LLVM-19.1.7\bin", r"C:\Tools\xpack-arm\bin") if Path(p).is_dir()]
        if extra:
            env["PATH"] = os.pathsep.join(extra) + os.pathsep + env.get("PATH", "")
        if shutil.which("link.exe") is None and any(Path(p).is_dir() for p in (r"C:\msys64\mingw64\bin", r"C:\msys64\ucrt64\bin")):
            return ["cargo", "+stable-x86_64-pc-windows-gnu"], env
    return ["cargo"], env


def _find_objcopy(env: dict[str, str]) -> str:
    for name in ("llvm-objcopy", "arm-none-eabi-objcopy", "rust-objcopy"):
        hit = shutil.which(name, path=env.get("PATH"))
        if hit:
            return hit
    raise FileNotFoundError("llvm-objcopy or arm-none-eabi-objcopy not found on PATH")


def _run(cmd: list[str], *, cwd: Path, env: dict[str, str]) -> None:
    res = subprocess.run(cmd, cwd=cwd, env=env, stdout=sys.stderr)
    if res.returncode != 0:
        raise ValueError(f"command failed ({res.returncode}): {' '.join(cmd)}")


def _build_fw_pkg(
    crate: str,
    target_dir: Path,
    *,
    pkg_name: str,
    version: int,
    kind: int,
    abi_minor: int,
) -> Path:
    cargo, env = _cargo_cmd_and_env()
    objcopy = _find_objcopy(env)
    fw_dir = paths.ROOT / "fw"
    _run([*cargo, "build", "--release", "-p", crate], cwd=fw_dir, env=env)
    elf = fw_dir / "target" / "thumbv7em-none-eabi" / "release" / crate
    raw_bin = target_dir / f"{crate}.bin"
    pkg_out = target_dir / f"{crate}.wp2app"
    _run([objcopy, "-O", "binary", "--set-section-flags", ".data=alloc,load,contents", str(elf), str(raw_bin)],
         cwd=paths.ROOT, env=env)
    image = raw_bin.read_bytes()
    elf_bytes = elf.read_bytes()
    entry = package.check_elf(image, elf_bytes)
    data = package.pack(image, name=pkg_name, version=version, entry=entry,
                        relocs=package.relocations(elf_bytes), abi_minor=abi_minor, kind=kind)
    pkg_out.write_bytes(data)
    return pkg_out


def build_vis_ui(target_dir: Path, *, version: int = 1) -> Path:
    return _build_fw_pkg("vis-ui", target_dir, pkg_name="menu-visibility", version=version,
                         kind=package.KIND_UI, abi_minor=package.ABI_MINOR)


def build_log_bridge(target_dir: Path | None = None, *, version: int = 1) -> Path:
    target = (target_dir or paths.ROOT / "target").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return _build_fw_pkg("log-bridge", target, pkg_name="log-bridge", version=version,
                         kind=package.KIND_APP, abi_minor=1)


def build_merged(
    *,
    output_dir: Path | None = None,
    sdk_ref: str | None = None,
    watch_stub: int | None = None,
    repo_url: str = SDK_REPO_URL,
    fetch: bool = True,
    weak: int = 350,
    motor: int = 1000,
    version_code: int | None = None,
    temp_only: bool = False,
    ui_version: int = 1,
) -> BuildResult:
    target_dir = (output_dir or paths.ROOT / "target").resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    sdk_dir = find_sdk(repo_url=repo_url)
    if fetch:
        fetch_sdk(sdk_dir)
    ref = resolve_ref(sdk_dir, sdk_ref=sdk_ref, watch_stub=watch_stub)
    commit = _git(sdk_dir, "rev-parse", ref)
    stub_ver = stub_version_at(sdk_dir, commit)

    cargo, env = _cargo_cmd_and_env()
    objcopy = _find_objcopy(env)
    env["CMF_WATCH_UTILS"] = str(paths.cmf_watch_utils())

    ui_pkg = build_vis_ui(target_dir, version=ui_version)

    subprocess.run(["git", "worktree", "prune"], cwd=sdk_dir, capture_output=True, text=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        work = Path(tmp) / "sdk"
        _git(sdk_dir, "worktree", "add", "--detach", str(work), commit)
        try:
            apply_overlay(work)
            # Reuse the SDK's existing Cargo target cache when available to keep builds fast
            shared_target = sdk_dir / "fw" / "target"
            if shared_target.is_dir():
                env["CARGO_TARGET_DIR"] = str(shared_target)
            sdk_fw = work / "fw"
            fmc_stub_toml = work / "firmwares" / "fmc" / "wp2-stub" / "Cargo.toml"
            stub_pkg = "fmc-wp2-stub" if fmc_stub_toml.is_file() else "wp2-stub"
            _run([*cargo, "build", "--release", "-p", stub_pkg, "-p", "wp2-loader"], cwd=sdk_fw, env=env)
            release_out = (shared_target if shared_target.is_dir() else sdk_fw / "target") / "thumbv7em-none-eabi" / "release"

            stub_bin = target_dir / "wp2-stub-vis.bin"
            loader_bin = target_dir / "loader.bin"
            loader_pkg = target_dir / "loader.wp2app"
            app_bin = target_dir / "app-vis.bin"
            ota_bin = target_dir / "fw-vis.bin"

            _run([objcopy, "-O", "binary", str(release_out / stub_pkg), str(stub_bin)], cwd=work, env=env)
            _run([objcopy, "-O", "binary", "--set-section-flags", ".data=alloc,load,contents",
                  str(release_out / "wp2-loader"), str(loader_bin)], cwd=work, env=env)

            # Use the patched SDK Python package (`wp2apps`) directly from `work/src`
            py_env = env.copy()
            py_env["PYTHONPATH"] = str(work / "src") + os.pathsep + py_env.get("PYTHONPATH", "")
            py = os.sys.executable

            loader_pkg.unlink(missing_ok=True)
            _run([py, "-m", "wp2apps.cli", "pack", str(loader_bin), "--elf", str(release_out / "wp2-loader"),
                  "--kind", "loader", "--name", "loader", "--version", "1", "--output", str(loader_pkg)],
                 cwd=work, env=py_env)

            app_bin.unlink(missing_ok=True)
            _run([py, "-m", "wp2apps.cli", "firmware", "--stub", str(stub_bin),
                  "--motor", str(motor), "--weak", str(weak), "--output", str(app_bin)],
                 cwd=work, env=py_env)

            ota_bin.unlink(missing_ok=True)
            ota_cmd = [py, "-m", "wp2apps.cli", "ota-image", "--app", str(app_bin), "--output", str(ota_bin)]
            if version_code is not None:
                ota_cmd += ["--version-code", hex(version_code)]
            if temp_only:
                ota_cmd.append("--temp-only")
            _run(ota_cmd, cwd=work, env=py_env)
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(work)], cwd=sdk_dir,
                           capture_output=True, text=True)
            subprocess.run(["git", "worktree", "prune"], cwd=sdk_dir, capture_output=True, text=True)

    meta = {
        "sdk_ref": ref,
        "sdk_commit": commit,
        "stub_version": stub_ver,
        "weak": weak,
        "motor": motor,
        "version_code": version_code,
        "temp_only": temp_only,
        "ui_version": ui_version,
        "overlay_sha256": overlay_fingerprint(),
        "app_vis_sha256": _sha256_file(app_bin),
        "fw_vis_sha256": _sha256_file(ota_bin),
        "vis_ui_sha256": _sha256_file(ui_pkg),
        "loader_sha256": _sha256_file(loader_pkg),
    }
    (target_dir / BUILD_META_FILE).write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    return BuildResult(
        sdk_ref=ref,
        sdk_commit=commit,
        stub_version=stub_ver,
        app_bin=app_bin,
        ota_bin=ota_bin,
        ui_pkg=ui_pkg,
        loader_pkg=loader_pkg,
        cached=False,
    )
