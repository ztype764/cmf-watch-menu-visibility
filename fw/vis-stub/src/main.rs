#![no_std]
#![no_main]

mod applist;
mod ble;
mod view;

use core::ffi::c_void;
use vis_core::layout::{stub_ram, vis_ram, StubRam, VisRam, STUB_MAGIC, STUB_VERSION};

#[repr(C)]
pub struct StubHeader {
    magic: [u8; 4],
    version: u32,
    boot: unsafe extern "C" fn(),
    ble: unsafe extern "C" fn(),
    view_proc: extern "C" fn(u32, u32, *mut c_void) -> i32,
    view_name: *const u8,
    applist_layout: extern "C" fn(*mut u8) -> i32,
}

unsafe impl Sync for StubHeader {}

#[unsafe(link_section = ".header")]
#[used]
static HEADER: StubHeader = StubHeader {
    magic: *b"WP2V",
    version: STUB_VERSION,
    boot: wp2_boot,
    ble: ble::wp2_ble_default,
    view_proc: view::wp2_view_proc,
    view_name: b"vis_view\0".as_ptr(),
    applist_layout: applist::wp2_applist_layout,
};

#[unsafe(naked)]
#[unsafe(no_mangle)]
unsafe extern "C" fn wp2_boot() {
    core::arch::naked_asm!(
        "push {{r0-r4, lr}}",
        "bl {init}",
        "pop {{r0-r4, lr}}",
        "b.w stock_heap_init",
        init = sym wp2_boot_c,
    )
}

extern "C" fn wp2_boot_c() {
    let ram = stub_ram();
    unsafe { core::ptr::write_bytes(ram as *mut StubRam, 0, 1) };
    let vram = vis_ram();
    unsafe { core::ptr::write_bytes(vram as *mut VisRam, 0, 1) };
    vram.magic = STUB_MAGIC;
}

#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    unsafe { core::arch::asm!("udf #0", options(noreturn)) }
}
