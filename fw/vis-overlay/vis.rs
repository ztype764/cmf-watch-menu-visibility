// Menu Visibility overlay for cmf-watch-sdk wp2-stub:
// - Shares 0x3871_FCC0..0x3871_FEC0 (last 512 bytes of the 4 KiB STUB_RAM reservation) as VisRam.
// - Registers BLE slot 0xFD (VIS_SLOT) for /NAND:/wp2vis/V.pkg so slot 0xFF (wp2-loader) stays untouched.
// - Dispatches view 0xF1 (VIEW_ID) via view.rs and filters the 25 stock app-list rows using /NAND:/wp2vis/.stock-hidden.
use wp2_core::fs::{self, File};
use wp2_core::layout::slot_path;

pub const VIS_RAM: u32 = 0x3871_FCC0;
pub const VIS_MAGIC: u32 = 0x5750_3256; // "WP2V"
pub const VIEW_ID: u16 = 0xF1;
pub const VIS_SLOT: u8 = 0xFA;
pub const OTA_KEY: u16 = 0x90A9;

pub const DIR: &[u8] = b"/NAND:/wp2vis\0";
pub const UI_PATH: &[u8] = b"/NAND:/wp2vis/V.pkg\0";
pub const STOCK_HIDDEN_PATH: &[u8] = b"/NAND:/wp2vis/.stock-hidden\0";

const ROWS: u32 = 25;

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

const _: () = assert!(
    wp2_core::layout::STUB_RAM as usize + core::mem::size_of::<wp2_core::layout::StubRam>() <= VIS_RAM as usize
);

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

#[inline(never)]
pub fn path_for(slot: u8, tmp: bool) -> [u8; 24] {
    if slot != VIS_SLOT {
        return slot_path(slot, tmp);
    }
    let mut out = [0u8; 24];
    unsafe { core::ptr::copy_nonoverlapping(UI_PATH.as_ptr(), out.as_mut_ptr(), UI_PATH.len()) };
    if tmp {
        out[16] = b't';
        out[17] = b'm';
        out[18] = b'p';
    }
    out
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

fn vis_glyph(px: i32, py: i32) -> i32 {
    let ay = (py.abs() - 12 * 16).abs().min(py.abs());
    let (mx, my) = ((px.abs() - 15 * 16).max(0), ay.max(0));
    let (qx, qy) = (px.abs() - 15 * 16, ay);
    crate::applist::isqrt(mx * mx + my * my) + qx.max(qy).min(0) - 3 * 16
}

pub fn draw_icon(out: &mut [u8]) {
    crate::applist::circle_icon(out, vis_glyph);
}
