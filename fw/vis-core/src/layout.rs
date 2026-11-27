pub const STUB_RAM: u32 = 0x3871_EEC0;
pub const STUB_RAM_SIZE: usize = 0x1000;
pub const VIS_RAM: u32 = 0x3871_FCC0;
pub const VIS_RAM_SIZE: usize = 0x200;
pub const STUB_MAGIC: u32 = 0x5750_3256; // "WP2V"
pub const STUB_VERSION: u32 = 1;
pub const UI_SIZE: u32 = 0x1_0000;
pub const VIS_SLOT: u8 = 0xFD;
pub const UI_SLOT: u8 = 0xFF;
pub const STUB_SLOT: u8 = 0xFE;
pub const VISIBILITY_VIEW_ID: u16 = 0xF1;
pub const E_IO: i32 = -5;
pub const E_NOMEM: i32 = -12;
pub const E_BAD: i32 = -22;

pub const DIR: &[u8] = b"/NAND:/wp2vis\0";
pub const UI_PATH: &[u8] = b"/NAND:/wp2vis/V.pkg\0";
pub const UI_TMP_PATH: &[u8] = b"/NAND:/wp2vis/V.tmp\0";
pub const STOCK_HIDDEN_PATH: &[u8] = b"/NAND:/wp2vis/.stock-hidden\0";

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

#[repr(C)]
pub struct StubRam {
    pub xfer_state: u8,
    pub _pad1: [u8; 3],
    pub xfer_size: u32,
    pub xfer_crc: u32,
    pub xfer_written: u32,
    pub file: [u8; 0x2C],
    pub load_file: [u8; 0x2C],
    pub reply: [u8; 256],
    pub scratch: [u8; 512],
    pub load_scratch: [u8; 512],
}

pub fn vis_ram() -> &'static mut VisRam {
    unsafe { &mut *(VIS_RAM as *mut VisRam) }
}

pub fn stub_ram() -> &'static mut StubRam {
    unsafe { &mut *(STUB_RAM as *mut StubRam) }
}

pub fn ui_path(tmp: bool) -> &'static [u8] {
    if tmp { UI_TMP_PATH } else { UI_PATH }
}

#[cfg(test)]
mod tests {
    use super::*;
    use core::mem::offset_of;

    #[test]
    fn stub_ram_layout_fits() {
        assert_eq!(offset_of!(VisRam, magic), 0);
        assert_eq!(offset_of!(VisRam, ui_state), 4);
        assert_eq!(offset_of!(VisRam, ui_active), 5);
        assert_eq!(offset_of!(VisRam, stock_mask_ready), 6);
        assert_eq!(offset_of!(VisRam, stock_hidden_mask), 20);
        assert!(core::mem::size_of::<VisRam>() <= VIS_RAM_SIZE);
        assert!(core::mem::size_of::<StubRam>() <= 0xE00);
        assert!(VIS_RAM + VIS_RAM_SIZE as u32 <= STUB_RAM + STUB_RAM_SIZE as u32);
    }
}
