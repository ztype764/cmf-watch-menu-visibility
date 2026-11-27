pub const STOCK_ROWS: usize = 25;

const STOCK_NAMES: [&[u8]; STOCK_ROWS] = [
    b"Exercise",
    b"Exercise Records",
    b"Heart Rate",
    b"Blood Oxygen",
    b"Active Score",
    b"Activity",
    b"Sleep",
    b"Stress",
    b"Cycles",
    b"World clock",
    b"Reminder",
    b"Phone Call",
    b"Music",
    b"Camera Remote",
    b"Weather",
    b"Breathing",
    b"Voice Assistant",
    b"Stopwatch",
    b"Timers",
    b"Alarms",
    b"Calculator",
    b"Calendar",
    b"Flashlight",
    b"Find My Phone",
    b"Settings",
];

pub type Text = [u8; 26];

pub fn stock_name(index: usize) -> Text {
    let mut out = [0u8; 26];
    if let Some(s) = STOCK_NAMES.get(index) {
        let n = s.len().min(out.len() - 1);
        out[..n].copy_from_slice(&s[..n]);
    }
    out
}

pub fn stock_hidden(mask: u32, index: u32) -> bool {
    index < STOCK_ROWS as u32 && mask & (1u32 << index) != 0
}

pub fn set_stock_hidden(mask: u32, index: u32, on: bool) -> u32 {
    if index >= STOCK_ROWS as u32 {
        return mask;
    }
    if on { mask | (1u32 << index) } else { mask & !(1u32 << index) }
}

#[cfg(target_os = "none")]
pub fn load_stock_hidden() -> u32 {
    use vis_core::{fs, layout};
    let ram = layout::stub_ram();
    if ram.stock_mask_ready != 0 {
        return ram.stock_hidden_mask;
    }
    let mut file: fs::File = [0; 0x2C];
    let mut mask = [0u8; 4];
    if fs::open(&mut file, layout::STOCK_HIDDEN_PATH, fs::READ) >= 0 {
        let _ = fs::read_exact(&mut file, &mut mask);
        fs::close(&mut file);
    }
    let val = u32::from_le_bytes(mask);
    ram.stock_hidden_mask = val;
    ram.stock_mask_ready = 1;
    val
}

#[cfg(target_os = "none")]
pub fn save_stock_hidden(index: u32, on: bool) -> bool {
    use vis_core::{fs, layout};
    let mask = set_stock_hidden(load_stock_hidden(), index, on);
    let _ = fs::mkdir(layout::DIR);
    let mut file: fs::File = [0; 0x2C];
    if fs::open(&mut file, layout::STOCK_HIDDEN_PATH, fs::CREATE | fs::WRITE) < 0 {
        return false;
    }
    let ok = fs::write(&mut file, &mask.to_le_bytes()) == 4;
    let closed = fs::close(&mut file) >= 0;
    if ok && closed {
        let ram = layout::stub_ram();
        ram.stock_hidden_mask = mask;
        ram.stock_mask_ready = 1;
        true
    } else {
        false
    }
}

pub const TITLE_Y: i32 = 56;
pub const TOP: i32 = 120;
pub const PITCH: i32 = 128;
pub const ROW_H: i32 = 120;
pub const COL_X: i32 = 16;
pub const COL_W: i32 = 434;
#[cfg(target_os = "none")]
pub const RADIUS: i32 = 44;
#[cfg(target_os = "none")]
pub const PAD_R: i32 = 28;
pub const PAD_BOTTOM: i32 = 466 - TITLE_Y - ROW_H;

#[cfg(test)]
pub fn content_height(rows: usize) -> i32 {
    TOP + PITCH * (rows.max(1) as i32 - 1) + ROW_H + PAD_BOTTOM
}

#[cfg(target_os = "none")]
pub mod lv {
    use super::*;
    use core::ffi::c_void;
    use core::mem::transmute;
    use core::ptr::{addr_of_mut, null_mut};
    use vis_core::stock::*;

    pub type Obj = *mut c_void;
    pub type Cb = extern "C" fn(*mut c_void);

    const FLAG_CLICKABLE: u32 = 2;
    const FLAG_SCROLLABLE: u32 = 1 << 4;
    const FLAG_KNOB: u32 = 1 << 30;
    const CLICKED: u32 = 7;
    const STATE_PRESSED: u32 = 0x20;
    const LONG_DOT: u32 = 1;
    const ALIGN_CENTER: u32 = 2;
    const ALIGN_CENTER_OBJ: u32 = 9;
    const CIRCLE: u32 = 0x7FFF;

    const BLACK: u32 = 0x0000;
    const WHITE: u32 = 0xFFFF;
    const RED: u32 = 0xFA23;
    const ROW_BG: u32 = 0x2966;
    const ROW_PRESSED: u32 = 0x4229;
    const LETTER_BG: u32 = 0x52AB;

    const VIS_PAD_L: i32 = 28;
    const SW_W: i32 = 76;
    const SW_H: i32 = 42;
    const KNOB_D: i32 = 34;
    const KNOB_PAD: i32 = 4;
    const VIS_NAME_W: i32 = COL_W - VIS_PAD_L - PAD_R - SW_W - 12;

    const FONT_PATH: &[u8] = b"/NAND:A/font32M.font\0";

    macro_rules! stock {
        ($addr:expr, fn($($t:ty),*)) => {
            stock!($addr, fn($($t),*) -> ())
        };
        ($addr:expr, fn($($t:ty),*) -> $r:ty) => {
            unsafe { transmute::<usize, extern "C" fn($($t),*) -> $r>($addr as usize) }
        };
    }

    struct Ui {
        cont: Obj,
        font: [u32; 8],
        font_open: bool,
        bar: Obj,
        switches: [Obj; STOCK_ROWS],
        knobs: [Obj; STOCK_ROWS],
    }

    static mut UI: Ui = Ui {
        cont: null_mut(),
        font: [0; 8],
        font_open: false,
        bar: null_mut(),
        switches: [null_mut(); STOCK_ROWS],
        knobs: [null_mut(); STOCK_ROWS],
    };

    fn ui() -> &'static mut Ui {
        unsafe { &mut *addr_of_mut!(UI) }
    }

    fn style(obj: Obj, prop: u32, value: u32, selector: u32) {
        stock!(LV_OBJ_SET_LOCAL_STYLE_PROP, fn(Obj, u32, u32, u32))(obj, prop, value, selector)
    }

    fn place(obj: Obj, x: i32, y: i32, w: i32, h: i32) -> Obj {
        stock!(LV_OBJ_SET_POS, fn(Obj, i32, i32))(obj, x, y);
        stock!(LV_OBJ_SET_SIZE, fn(Obj, i32, i32))(obj, w, h);
        obj
    }

    fn panel(parent: Obj, x: i32, y: i32, w: i32, h: i32, color: u32) -> Obj {
        let o = place(stock!(LV_OBJ_CREATE, fn(Obj) -> Obj)(parent), x, y, w, h);
        style(o, LV_STYLE_BG_COLOR, color, 0);
        style(o, LV_STYLE_BG_OPA, 0xFF, 0);
        o
    }

    fn label(parent: Obj, x: i32, y: i32, w: i32, h: i32, text: &Text) -> Obj {
        let l = stock!(LV_LABEL_CREATE, fn(Obj) -> Obj)(parent);
        stock!(LV_LABEL_SET_LONG_MODE, fn(Obj, u32))(l, LONG_DOT);
        stock!(LV_LABEL_SET_TEXT, fn(Obj, *const u8))(l, text.as_ptr());
        place(l, x, y, w, h)
    }

    fn text(s: &[u8]) -> Text {
        let mut t = [0; 26];
        t[..s.len()].copy_from_slice(s);
        t
    }

    fn switch_style(hidden: bool) -> (u32, i32) {
        if hidden {
            (LETTER_BG, KNOB_PAD)
        } else {
            (RED, SW_W - KNOB_D - KNOB_PAD)
        }
    }

    pub fn row_of(e: *mut c_void) -> usize {
        stock!(LV_EVENT_GET_USER_DATA, fn(*mut c_void) -> usize)(e)
    }

    pub fn set_visibility_row(row: usize, hidden: bool) {
        let u = ui();
        let (Some(&sw), Some(&knob)) = (u.switches.get(row), u.knobs.get(row)) else { return };
        if sw.is_null() || knob.is_null() {
            return;
        }
        let (track_color, knob_x) = switch_style(hidden);
        style(sw, LV_STYLE_BG_COLOR, track_color, 0);
        stock!(LV_OBJ_SET_POS, fn(Obj, i32, i32))(knob, knob_x, (SW_H - KNOB_D) / 2);
    }

    pub fn build_visibility(scr: Obj, click: Cb) {
        let u = ui();
        u.font_open = stock!(LVGL_BITMAP_FONT_OPEN, fn(*mut u32, *const u8) -> i32)(u.font.as_mut_ptr(), FONT_PATH.as_ptr()) == 0;
        let font = if u.font_open { u.font.as_mut_ptr() as u32 } else { LV_FONT_DEFAULT };
        let lh = unsafe { *(font as *const i32).add(2) }.clamp(1, ROW_H);
        let ty = (ROW_H - lh) / 2;
        let cont = panel(scr, 0, 0, 466, 466, BLACK);
        style(cont, LV_STYLE_PAD_BOTTOM, PAD_BOTTOM as u32, 0);
        style(cont, LV_STYLE_TEXT_FONT, font, 0);
        style(cont, LV_STYLE_TEXT_COLOR, WHITE, 0);
        let title = label(cont, 0, TITLE_Y, 466, lh, &text(b"Menu visibility"));
        style(title, LV_STYLE_TEXT_ALIGN, ALIGN_CENTER, 0);
        style(title, LV_STYLE_TEXT_COLOR, RED, 0);
        let mask = load_stock_hidden();
        for i in 0..STOCK_ROWS {
            let hidden = stock_hidden(mask, i as u32);
            let row = panel(cont, COL_X, TOP + PITCH * i as i32, COL_W, ROW_H, ROW_BG);
            style(row, LV_STYLE_RADIUS, RADIUS as u32, 0);
            style(row, LV_STYLE_BG_COLOR, ROW_PRESSED, STATE_PRESSED);
            stock!(LV_OBJ_ADD_EVENT_CB, fn(Obj, Cb, u32, usize) -> *mut c_void)(row, click, CLICKED, i);
            let name_lbl = label(row, VIS_PAD_L, ty, VIS_NAME_W, lh, &stock_name(i));
            stock!(LV_OBJ_CLEAR_FLAG, fn(Obj, u32))(name_lbl, FLAG_CLICKABLE | FLAG_SCROLLABLE);
            let (track_color, knob_x) = switch_style(hidden);
            let sw = panel(row, COL_W - PAD_R - SW_W, (ROW_H - SW_H) / 2, SW_W, SW_H, track_color);
            style(sw, LV_STYLE_RADIUS, CIRCLE, 0);
            stock!(LV_OBJ_CLEAR_FLAG, fn(Obj, u32))(sw, FLAG_CLICKABLE | FLAG_SCROLLABLE);
            let knob = panel(sw, knob_x, (SW_H - KNOB_D) / 2, KNOB_D, KNOB_D, WHITE);
            style(knob, LV_STYLE_RADIUS, CIRCLE, 0);
            stock!(LV_OBJ_CLEAR_FLAG, fn(Obj, u32))(knob, FLAG_CLICKABLE | FLAG_SCROLLABLE);
            u.switches[i] = sw;
            u.knobs[i] = knob;
        }
        let bar = stock!(JX_SCROLL_BAR_CREATE, fn(Obj) -> Obj)(scr);
        stock!(LV_OBJ_SET_SIZE, fn(Obj, i32, i32))(bar, 462, 462);
        stock!(JX_SCROLL_BAR_SET_SCROLL_OBJ, fn(Obj, Obj))(bar, cont);
        stock!(JX_SCROLL_BAR_SET_KNOB, fn(Obj, bool))(bar, true);
        stock!(LV_OBJ_ALIGN, fn(Obj, u32, i32, i32))(bar, ALIGN_CENTER_OBJ, 0, 0);
        u.cont = cont;
        u.bar = bar;
    }

    pub fn delete() {
        let u = ui();
        if !u.cont.is_null() {
            stock!(LV_OBJ_CLEAR_FLAG, fn(Obj, u32))(u.cont, FLAG_KNOB);
            stock!(LV_OBJ_DEL, fn(Obj))(u.cont);
            stock!(LV_OBJ_DEL, fn(Obj))(u.bar);
        }
        if u.font_open {
            stock!(LVGL_BITMAP_FONT_CLOSE, fn(*mut u32))(u.font.as_mut_ptr());
        }
        u.cont = null_mut();
        u.bar = null_mut();
        u.switches = [null_mut(); STOCK_ROWS];
        u.knobs = [null_mut(); STOCK_ROWS];
        u.font_open = false;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cstr(t: &Text) -> &[u8] {
        &t[..t.iter().position(|&b| b == 0).unwrap()]
    }

    #[test]
    fn stock_hidden_mask_roundtrip() {
        let mut mask = 0;
        mask = set_stock_hidden(mask, 1, true);
        mask = set_stock_hidden(mask, 24, true);
        assert!(stock_hidden(mask, 1));
        assert!(stock_hidden(mask, 24));
        assert!(!stock_hidden(mask, 2));
        mask = set_stock_hidden(mask, 1, false);
        assert!(!stock_hidden(mask, 1));
        assert_eq!(set_stock_hidden(mask, 25, true), mask);
        assert_eq!(cstr(&stock_name(0)), b"Exercise");
        assert_eq!(cstr(&stock_name(8)), b"Cycles");
        assert_eq!(cstr(&stock_name(24)), b"Settings");
    }

    #[test]
    fn list_always_scrolls() {
        assert!(content_height(STOCK_ROWS) > 466);
        assert_eq!(COL_X + COL_W, 450);
    }
}
