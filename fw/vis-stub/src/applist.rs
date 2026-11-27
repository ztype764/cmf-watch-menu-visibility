// "Menu visibility" row at the top of the stock app list (view 0x12) plus stock item visibility filtering.
use core::mem::transmute;
use vis_core::fs;
use vis_core::heap::{self, RES};
use vis_core::layout::{STOCK_HIDDEN_PATH, VISIBILITY_VIEW_ID};
use vis_core::load::sync_psram;
use vis_core::stock::VIEW_OPEN;

const STOCK_LAYOUT: u32 = 0x1005_EEE5;
const OBJ_CREATE: u32 = 0x1012_7CFD;
const OBJ_GET_CHILD: u32 = 0x1012_C3DD;
const OBJ_GET_CHILD_CNT: u32 = 0x1012_C4AD;
const OBJ_GET_Y: u32 = 0x1012_98B9;
const OBJ_GET_Y2: u32 = 0x1012_9B05;
const OBJ_GET_SCROLL_Y: u32 = 0x101C_6515;
const OBJ_SET_SIZE: u32 = 0x1012_94C9;
const OBJ_SET_X: u32 = 0x1012_90CD;
const OBJ_SET_OPA: u32 = 0x101C_74C5;
const OBJ_ALIGN: u32 = 0x101C_5DE5;
const OBJ_ALIGN_TO: u32 = 0x1012_A87D;
const OBJ_ADD_FLAG: u32 = 0x1012_8D39;
const OBJ_ADD_EVENT_CB: u32 = 0x1012_5A95;
const OBJ_ADD_STYLE: u32 = 0x1012_BB15;
const EVENT_SEND: u32 = 0x1012_59C5;
const EVENT_GET_USER_DATA: u32 = 0x101C_4CA7;
const VIMG_CREATE: u32 = 0x1005_A015;
const VIMG_SET_SRC: u32 = 0x1005_A02D;
const VIMG_SET_ZOOM: u32 = 0x1005_A2D1;
const VLABEL_CREATE: u32 = 0x1005_B579;
const VLABEL_SET_LONG_MODE: u32 = 0x101A_CBA5;
const VLABEL_SET_TEXT: u32 = 0x1005_B70D;

const ROWS: u8 = 25;
const SHORT_CLICKED: u32 = 4;
const SCROLL: u32 = 11;
const DELETE: u32 = 33;
const FLAG_HIDDEN: u32 = 1;
const EVENT_BUBBLE: u32 = 0x4000;
const ALIGN_TOP_LEFT: u32 = 1;
const OUT_BOTTOM_LEFT: u32 = 0xD;
const OUT_RIGHT_MID: u32 = 0x14;

const ICON: usize = 96;
const PIXELS: usize = ICON * ICON * 3;
const HEAD: usize = 64;
const BLOCK: usize = HEAD + PIXELS + size_of::<ImgDsc>();
const CIRCLE: u16 = 0x2966;
const GLYPH: u16 = 0xF79E;

type Obj = *mut u8;

#[repr(C)]
struct ImgDsc {
    header: u32,
    size: u32,
    data: *const u8,
}

#[repr(C)]
struct TextRec {
    text: *const u8,
    zero: u32,
}

unsafe impl Sync for TextRec {}

static LABEL: TextRec = TextRec { text: b"Menu visibility\0".as_ptr(), zero: 0 };

macro_rules! stock {
    ($addr:expr, fn($($t:ty),*) -> $r:ty) => {
        unsafe { transmute::<usize, extern "C" fn($($t),*) -> $r>($addr as usize) }
    };
}

pub extern "C" fn wp2_applist_layout(view: *mut u8) -> i32 {
    let rc = stock!(STOCK_LAYOUT, fn(*mut u8) -> i32)(view);
    if rc == 0 {
        ensure_stock_mask();
        unsafe { add_row(*(view.add(0x14) as *const *mut u8)) };
    }
    rc
}

fn ensure_stock_mask() {
    let ram = vis_core::layout::stub_ram();
    if ram.stock_mask_ready != 0 {
        return;
    }
    let mut file: fs::File = [0; 0x2C];
    let mut mask = [0u8; 4];
    if fs::open(&mut file, STOCK_HIDDEN_PATH, fs::READ) >= 0 {
        if fs::read_exact(&mut file, &mut mask) {
            ram.stock_hidden_mask = u32::from_le_bytes(mask);
        }
        fs::close(&mut file);
    }
    ram.stock_mask_ready = 1;
}

unsafe fn add_row(data: *mut u8) {
    let cont = unsafe { *(data.add(4) as *const Obj) };
    if cont.is_null() || unsafe { *data.add(8) } != ROWS || stock!(OBJ_GET_CHILD_CNT, fn(Obj) -> u32)(cont) != ROWS as u32 {
        return;
    }
    let Some((block, dsc)) = icon_block() else { return };

    // The added row stays the last child: the stock fisheye walks children 0..24.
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
        if stock_hidden(i as u32) {
            add_flag(r, FLAG_HIDDEN);
        } else {
            align_to(r, prev, OUT_BOTTOM_LEFT, 0, 8);
            prev = r;
        }
    }
    add_cb(cont, fisheye, SCROLL, row);
    stock!(EVENT_SEND, fn(Obj, u32, *mut u8) -> u32)(cont, SCROLL, core::ptr::null_mut());
}

fn icon_block() -> Option<(*mut u8, *const ImgDsc)> {
    let block = heap::alloc(RES, BLOCK as u32, 0x40);
    if block.is_null() {
        return None;
    }
    let (pixels, dsc) = unsafe { (block.add(HEAD), block.add(HEAD + PIXELS) as *mut ImgDsc) };
    unsafe {
        let head = core::slice::from_raw_parts_mut(block as *mut u32, HEAD / 4);
        head.fill(0);
        (head[2], head[4], head[5], head[6], head[8]) = ((HEAD + PIXELS) as u32, ICON as u32, ICON as u32, 3, pixels as u32);
        draw_icon(core::slice::from_raw_parts_mut(pixels, PIXELS));
        dsc.write(ImgDsc { header: 5 | (ICON as u32) << 10 | (ICON as u32) << 21, size: PIXELS as u32, data: pixels });
    }
    sync_psram(block, BLOCK as u32);
    Some((block, dsc))
}

extern "C" fn fisheye(e: *mut u8) {
    let row = stock!(EVENT_GET_USER_DATA, fn(*mut u8) -> Obj)(e);
    let cont = unsafe { *(row.add(4) as *const Obj) };
    let get_child = stock!(OBJ_GET_CHILD, fn(Obj, i32) -> Obj);
    let mid = (stock!(OBJ_GET_Y, fn(Obj) -> i32)(row) + stock!(OBJ_GET_Y2, fn(Obj) -> i32)(row)) >> 1;
    let d = (mid - 233 - stock!(OBJ_GET_SCROLL_Y, fn(Obj) -> i32)(cont)).abs();
    let Some((x, zoom, opa)) = shape(d) else { return };
    stock!(VIMG_SET_ZOOM, fn(Obj, u32) -> ())(get_child(row, 0), zoom);
    stock!(OBJ_SET_OPA, fn(Obj, u32, u32) -> ())(get_child(row, 1), opa, 0);
    stock!(OBJ_SET_X, fn(Obj, i32) -> ())(row, x);
}

fn stock_hidden(index: u32) -> bool {
    let ram = vis_core::layout::stub_ram();
    index < ROWS as u32 && ram.stock_hidden_mask & (1u32 << index) != 0
}

fn shape(d: i32) -> Option<(i32, u32, u32)> {
    match d {
        0..104 => Some((d * 4 / 13 + 16, 0x100, 0xFF)),
        104..281 => Some(((d - 104) * 25 / 48 + 48, (256 - (90 * d - 9360) / 177) as u32, (255 - (180 * d - 18720) / 177) as u32)),
        _ => None,
    }
}

extern "C" fn freed(e: *mut u8) {
    let block = stock!(EVENT_GET_USER_DATA, fn(*mut u8) -> *mut u8)(e);
    unsafe { heap::free(RES, block) };
}

extern "C" fn clicked(_e: *mut u8) {
    stock!(VIEW_OPEN, fn(u32, u32) -> i32)(u32::from(VISIBILITY_VIEW_ID), 0);
}

fn draw_icon(out: &mut [u8]) {
    const C: i32 = ICON as i32 * 8;
    for y in 0..ICON {
        for x in 0..ICON {
            let (px, py) = (x as i32 * 16 + 8 - C, y as i32 * 16 + 8 - C);
            let circle = cover(isqrt(px * px + py * py) - C);
            let ay = (py.abs() - 12 * 16).abs().min(py.abs());
            let (qx, qy) = (px.abs() - 15 * 16, ay);
            let d = isqrt(qx.max(0).pow(2) + qy.max(0).pow(2)) + qx.max(qy).min(0) - 3 * 16;
            let glyph = cover(d);
            let c = mix(CIRCLE, GLYPH, glyph);
            let i = (y * ICON + x) * 3;
            out[i..i + 3].copy_from_slice(&[c as u8, (c >> 8) as u8, (circle * 255 / 16) as u8]);
        }
    }
}

fn cover(d: i32) -> i32 {
    (8 - d).clamp(0, 16)
}

fn mix(a: u16, b: u16, t: i32) -> u16 {
    let ch = |shift: u32, mask: i32| {
        let (ca, cb) = ((a >> shift) as i32 & mask, (b >> shift) as i32 & mask);
        (((ca * (16 - t) + cb * t + 8) / 16) as u16) << shift
    };
    ch(11, 31) | ch(5, 63) | ch(0, 31)
}

fn isqrt(n: i32) -> i32 {
    let mut x = n as u32;
    let mut r = 0u32;
    let mut bit = 1u32 << 30;
    while bit > x {
        bit >>= 2;
    }
    while bit != 0 {
        if x >= r + bit {
            x -= r + bit;
            r = (r >> 1) + bit;
        } else {
            r >>= 1;
        }
        bit >>= 2;
    }
    r as i32
}
