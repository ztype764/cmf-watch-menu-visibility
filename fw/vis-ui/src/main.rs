#![cfg_attr(target_os = "none", no_std)]
#![cfg_attr(target_os = "none", no_main)]

mod menu;

#[cfg(target_os = "none")]
mod target {
    use crate::menu;
    use core::ffi::c_void;
    use vis_core::stock::{LV_DISP_GET_SCR_ACT, VIEW_LAYOUT};

    const PRELOAD: u32 = 2;
    const LAYOUT: u32 = 3;
    const DELETE: u32 = 4;

    #[unsafe(no_mangle)]
    #[unsafe(link_section = ".entry")]
    pub extern "C" fn ui_main(view_id: u32, msg: u32, data: *mut c_void) -> i32 {
        match msg {
            PRELOAD => {
                let view_layout: extern "C" fn(u32) -> i32 =
                    unsafe { core::mem::transmute(VIEW_LAYOUT as usize) };
                view_layout(view_id)
            }
            LAYOUT => {
                let get_scr: extern "C" fn(*mut c_void) -> menu::lv::Obj =
                    unsafe { core::mem::transmute(LV_DISP_GET_SCR_ACT as usize) };
                let scr = get_scr(unsafe { *(data as *const *mut c_void) });
                menu::lv::build_visibility(scr, row_cb);
                0
            }
            DELETE => {
                menu::lv::delete();
                0
            }
            _ => 0,
        }
    }

    extern "C" fn row_cb(e: *mut c_void) {
        let row = menu::lv::row_of(e);
        if row < menu::STOCK_ROWS {
            let mask = menu::load_stock_hidden();
            let next_hidden = !menu::stock_hidden(mask, row as u32);
            if menu::save_stock_hidden(row as u32, next_hidden) {
                menu::lv::set_visibility_row(row, next_hidden);
            }
        }
    }

    #[panic_handler]
    fn panic(_: &core::panic::PanicInfo) -> ! {
        unsafe { core::arch::asm!("udf #0", options(noreturn)) }
    }
}

#[cfg(not(target_os = "none"))]
fn main() {}
