use core::ffi::c_void;
use vis_core::heap::{self, RES};
use vis_core::layout::{stub_ram, StubRam, E_NOMEM, VISIBILITY_VIEW_ID};
use vis_core::load::load_ui;

const PRELOAD: u32 = 2;
const DELETE: u32 = 4;
const REFUSE: i32 = -2;

type Proc = extern "C" fn(u32, u32, *mut c_void) -> i32;

pub extern "C" fn wp2_view_proc(view_id: u32, msg: u32, data: *mut c_void) -> i32 {
    if view_id != u32::from(VISIBILITY_VIEW_ID) {
        return REFUSE;
    }
    let ram = stub_ram();
    if msg == PRELOAD {
        if ram.ui_state == 1 {
            ui_fn(ram)(view_id, DELETE, core::ptr::null_mut());
        }
        release(ram);
        match load_ui(&mut ram.load_file, &mut ram.load_scratch) {
            Ok((block, h)) => {
                ram.ui_block = block as u32;
                ram.ui_size = h.image_size;
                ram.ui_entry = h.entry;
                ram.ui_state = 1;
            }
            Err(e) => ram.ui_state = if e == E_NOMEM { 3 } else { 2 },
        }
    }
    if ram.ui_state != 1 {
        return REFUSE;
    }
    ram.ui_active = 1;
    let rc = ui_fn(ram)(view_id, msg, data);
    if msg == PRELOAD && rc < 0 {
        release(ram);
        ram.ui_state = 3;
        return REFUSE;
    }
    if msg == DELETE {
        release(ram);
        ram.ui_state = 0;
    }
    rc
}

fn ui_fn(ram: &StubRam) -> Proc {
    unsafe { core::mem::transmute(((ram.ui_block + ram.ui_entry) | 1) as usize) }
}

fn release(ram: &mut StubRam) {
    unsafe { heap::free(RES, ram.ui_block as *mut u8) };
    ram.ui_block = 0;
    ram.ui_active = 0;
}
