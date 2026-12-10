// Menu Visibility overlay for cmf-watch-sdk wp2-stub:
// - Shares 0x3871_FCC0..0x3871_FEC0 (last 512 bytes of the 4 KiB STUB_RAM reservation) as VisRam.
// - Registers BLE slot 0xFD (VIS_SLOT) for /NAND:/wp2vis/V.pkg so slot 0xFF (wp2-loader) stays untouched.
// - Handles view 0xF1 (VIEW_ID) and filters the 25 stock app-list rows using /NAND:/wp2vis/.stock-hidden.
use core::ffi::c_void;
use wp2_core::fs::{self, File};
use wp2_core::heap::{self, RES};
use wp2_core::layout::{slot_path, stub_ram, E_BAD, E_IO, E_NOMEM, LOADER_SLOT};
use wp2_core::load::sync_psram;
use wp2_core::pkg::{check_slot, crc32, parse_header, relocate, Header, HEADER_SIZE};

pub const VIS_RAM: u32 = 0x3871_FCC0;
pub const VIS_MAGIC: u32 = 0x5750_3256; // "WP2V"
pub const VIEW_ID: u16 = 0xF1;
pub const VIS_SLOT: u8 = 0xFD;
pub const OTA_KEY: u16 = 0x90A9;

pub const DIR: &[u8] = b"/NAND:/wp2vis\0";
pub const UI_PATH: &[u8] = b"/NAND:/wp2vis/V.pkg\0";
pub const UI_TMP_PATH: &[u8] = b"/NAND:/wp2vis/V.tmp\0";
pub const STOCK_HIDDEN_PATH: &[u8] = b"/NAND:/wp2vis/.stock-hidden\0";

const PRELOAD: u32 = 2;
const DELETE: u32 = 4;
const REFUSE: i32 = -2;
const ROWS: u32 = 25;
const ICON: usize = 96;
const CIRCLE: u16 = 0x2966;
const GLYPH: u16 = 0xF79E;

#[repr(C)]
pub struct VisRam {
    pub magic: u32,
    pub ui_state: u8,
    pub ui_active: u8,
    pub stock_mask_ready: u8,
    pub _pad0: u8,
    pub ui_block: u32,
    pub ui_size: u32,
    pub ui_entry: u32,
    pub stock_hidden_mask: u32,
    pub alloc_limit: u32,
}

type Proc = extern "C" fn(u32, u32, *mut c_void) -> i32;

pub fn vis_ram() -> &'static mut VisRam {
    unsafe { &mut *(VIS_RAM as *mut VisRam) }
}

pub fn boot_init() {
    let v = vis_ram();
    unsafe { core::ptr::write_bytes(v as *mut VisRam, 0, 1) };
    v.magic = VIS_MAGIC;
}

pub fn set_ota_session_key(key: &[u8]) {
    unsafe { core::ptr::copy_nonoverlapping(key.as_ptr(), wp2_core::stock::SESSION_KEY as *mut u8, 16) };
}

pub fn ui_path(tmp: bool) -> &'static [u8] {
    if tmp { UI_TMP_PATH } else { UI_PATH }
}

pub fn path_for(slot: u8, tmp: bool) -> [u8; 24] {
    if slot == VIS_SLOT {
        let mut out = [0u8; 24];
        let src = ui_path(tmp);
        out[..src.len()].copy_from_slice(src);
        out
    } else {
        slot_path(slot, tmp)
    }
}

pub fn ensure_stock_mask() {
    let v = vis_ram();
    if v.stock_mask_ready != 0 {
        return;
    }
    let mut file: File = [0; 0x2C];
    let mut mask = [0u8; 4];
    if fs::open(&mut file, STOCK_HIDDEN_PATH, fs::READ) >= 0 {
        if fs::read_exact(&mut file, &mut mask) {
            v.stock_hidden_mask = u32::from_le_bytes(mask);
        }
        fs::close(&mut file);
    }
    v.stock_mask_ready = 1;
}

pub fn stock_hidden(index: u32) -> bool {
    index < ROWS && vis_ram().stock_hidden_mask & (1u32 << index) != 0
}

pub fn view_proc(view_id: u32, msg: u32, data: *mut c_void) -> i32 {
    let ram = stub_ram();
    let vram = vis_ram();
    if msg == PRELOAD {
        if vram.ui_state == 1 {
            ui_fn(vram)(view_id, DELETE, core::ptr::null_mut());
        }
        release(vram);
        match load_ui(&mut ram.load_file, &mut ram.load_scratch) {
            Ok((block, h)) => {
                vram.ui_block = block as u32;
                vram.ui_size = h.image_size;
                vram.ui_entry = h.entry;
                vram.ui_state = 1;
            }
            Err(e) => vram.ui_state = if e == E_NOMEM { 3 } else { 2 },
        }
    }
    if vram.ui_state != 1 {
        return REFUSE;
    }
    vram.ui_active = 1;
    let rc = ui_fn(vram)(view_id, msg, data);
    if msg == PRELOAD && rc < 0 {
        release(vram);
        vram.ui_state = 3;
        return REFUSE;
    }
    if msg == DELETE {
        release(vram);
        vram.ui_state = 0;
    }
    rc
}

fn ui_fn(ram: &VisRam) -> Proc {
    unsafe { core::mem::transmute(((ram.ui_block + ram.ui_entry) | 1) as usize) }
}

fn release(ram: &mut VisRam) {
    unsafe { heap::free(RES, ram.ui_block as *mut u8) };
    ram.ui_block = 0;
    ram.ui_active = 0;
}

fn load_ui(file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {
    if fs::open(file, UI_PATH, fs::READ) < 0 {
        return Err(E_IO);
    }
    let result = load_open(file, scratch);
    fs::close(file);
    result
}

fn load_open(file: &mut File, scratch: &mut [u8]) -> Result<(*mut u8, Header), i32> {
    let raw: &mut [u8; HEADER_SIZE] = (&mut scratch[..HEADER_SIZE]).try_into().map_err(|_| E_BAD)?;
    if !fs::read_exact(file, raw) {
        return Err(E_IO);
    }
    let header = parse_header(raw).map_err(|_| E_BAD)?;
    check_slot(&header, LOADER_SLOT).map_err(|_| E_BAD)?;
    let block = heap::alloc(RES, header.image_size, 8);
    if block.is_null() {
        return Err(E_NOMEM);
    }
    let image = unsafe { core::slice::from_raw_parts_mut(block, header.image_size as usize) };
    match fill(file, image, scratch, &header) {
        Ok(()) => {
            sync_psram(block, header.image_size);
            Ok((block, header))
        }
        Err(e) => {
            unsafe { heap::free(RES, block) };
            Err(e)
        }
    }
}

fn fill(file: &mut File, image: &mut [u8], scratch: &mut [u8], header: &Header) -> Result<(), i32> {
    if !fs::read_exact(file, image) {
        return Err(E_IO);
    }
    let mut crc = crc32(0, image);
    let base = image.as_ptr() as u32;
    let step = scratch.len() & !3;
    let mut left = 4 * header.reloc_count as usize;
    let mut next = 0;
    while left > 0 {
        let chunk = &mut scratch[..left.min(step)];
        if !fs::read_exact(file, chunk) {
            return Err(E_IO);
        }
        crc = crc32(crc, chunk);
        relocate(image, base, chunk, &mut next).map_err(|_| E_BAD)?;
        left -= chunk.len();
    }
    if crc != header.body_crc { Err(E_BAD) } else { Ok(()) }
}

pub fn draw_icon(out: &mut [u8]) {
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
