// JX402 1.0.0.73 addresses only. Functions carry the Thumb bit, data does not.
pub const UI_MEM_ALIGNED_ALLOC: u32 = 0x1018_82C5;
pub const UI_MEM_FREE: u32 = 0x1018_8381;
pub const PSRAM_CACHE_FLUSH_INVALIDATE: u32 = 0x101B_EE53;

pub const FS_FIND_MOUNT: u32 = 0x1010_6FA1;
pub const FS_OPEN: u32 = 0x1010_7031;
pub const FS_CLOSE: u32 = 0x1010_71E1;
pub const FS_READ: u32 = 0x1010_7239;
pub const FS_WRITE: u32 = 0x1010_7295;
pub const FS_UNLINK: u32 = 0x1010_764D;
pub const FS_RENAME: u32 = 0x1010_7705;

pub const VIEW_OPEN: u32 = 0x1018_98BD;
pub const VIEW_LAYOUT: u32 = 0x101D_72FF;
pub const VIEW_TABLE: u32 = 0x1000_04B8;
pub const VIEW_TABLE_END: u32 = 0x1000_13E8;

pub const LV_DISP_GET_SCR_ACT: u32 = 0x1012_55E1;
pub const LV_OBJ_CREATE: u32 = 0x1012_7CFD;
pub const LV_OBJ_CLEAR_FLAG: u32 = 0x1012_7E7D;
pub const LV_OBJ_ADD_FLAG: u32 = 0x1012_8D39;
pub const LV_OBJ_SET_POS: u32 = 0x1012_926D;
pub const LV_OBJ_SET_SIZE: u32 = 0x1012_94C9;
pub const LV_OBJ_DEL: u32 = 0x1012_C775;
pub const LV_OBJ_ADD_EVENT_CB: u32 = 0x1012_5A95;
pub const LV_EVENT_GET_USER_DATA: u32 = 0x101C_4CA7;
pub const LV_OBJ_SET_LOCAL_STYLE_PROP: u32 = 0x101C_6F9B;
pub const LV_OBJ_ALIGN: u32 = 0x101C_5DE5;

pub const JX_SCROLL_BAR_CREATE: u32 = 0x100D_93CD;
pub const JX_SCROLL_BAR_SET_SCROLL_OBJ: u32 = 0x100D_93E5;
pub const JX_SCROLL_BAR_SET_KNOB: u32 = 0x100D_94ED;

pub const LV_LABEL_CREATE: u32 = 0x1013_F5F1;
pub const LV_LABEL_SET_TEXT: u32 = 0x1014_00A5;
pub const LV_LABEL_SET_LONG_MODE: u32 = 0x1014_051D;
pub const LVGL_BITMAP_FONT_OPEN: u32 = 0x1018_5C31;
pub const LVGL_BITMAP_FONT_CLOSE: u32 = 0x1018_5D3D;
pub const LV_FONT_DEFAULT: u32 = 0x101F_B6BC;

pub const LV_STYLE_RADIUS: u32 = 0x0B;
pub const LV_STYLE_PAD_BOTTOM: u32 = 0x11;
pub const LV_STYLE_BG_COLOR: u32 = 0x20;
pub const LV_STYLE_BG_OPA: u32 = 0x21;
pub const LV_STYLE_TEXT_COLOR: u32 = 0x55;
pub const LV_STYLE_TEXT_FONT: u32 = 0x57;
pub const LV_STYLE_TEXT_ALIGN: u32 = 0x5B;

pub const AUTHKEY: u32 = 0x3800_29B6;
pub const SESSION_KEY: u32 = 0x3800_29A6;
