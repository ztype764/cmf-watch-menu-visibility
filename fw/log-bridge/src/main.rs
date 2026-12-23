#![cfg_attr(target_os = "none", no_std)]
#![cfg_attr(target_os = "none", no_main)]

#[cfg_attr(not(target_os = "none"), allow(dead_code))]
mod proto {
    use core::fmt::{self, Write};

    pub const MSG_MAX: usize = 128;
    pub const LOG_CAP: usize = 32;
    pub const LOG_LINE: usize = 124;

    pub struct Line<const N: usize> {
        pub buf: [u8; N],
        pub len: usize,
    }

    impl<const N: usize> Line<N> {
        pub const fn new() -> Self {
            Self { buf: [0; N], len: 0 }
        }

        pub fn bytes(&self) -> &[u8] {
            &self.buf[..self.len]
        }

        pub fn as_str(&self) -> &str {
            core::str::from_utf8(self.bytes()).unwrap_or("")
        }
    }

    impl<const N: usize> Write for Line<N> {
        fn write_str(&mut self, s: &str) -> fmt::Result {
            let avail = N.saturating_sub(self.len);
            let mut take = s.len().min(avail);
            while !s.is_char_boundary(take) {
                take -= 1;
            }
            self.buf[self.len..self.len + take].copy_from_slice(&s.as_bytes()[..take]);
            self.len += take;
            Ok(())
        }
    }

    pub struct LogRing {
        lines: [[u8; LOG_LINE]; LOG_CAP],
        lens: [u8; LOG_CAP],
        head: usize,
        count: usize,
        unsent: usize,
    }

    impl LogRing {
        pub const fn new() -> Self {
            Self {
                lines: [[0; LOG_LINE]; LOG_CAP],
                lens: [0; LOG_CAP],
                head: 0,
                count: 0,
                unsent: 0,
            }
        }

        pub fn clear(&mut self) {
            self.head = 0;
            self.count = 0;
            self.unsent = 0;
        }

        pub fn push(&mut self, msg: &[u8]) {
            let idx = (self.head + self.count) % LOG_CAP;
            if self.count == LOG_CAP {
                self.head = (self.head + 1) % LOG_CAP;
                self.unsent = self.unsent.min(LOG_CAP - 1);
            } else {
                self.count += 1;
            }
            let n = msg.len().min(LOG_LINE);
            self.lines[idx][..n].copy_from_slice(&msg[..n]);
            self.lens[idx] = n as u8;
            if self.unsent < self.count {
                self.unsent += 1;
            }
        }

        pub fn replay_all(&mut self) {
            self.unsent = self.count;
        }

        pub fn pending_count(&self) -> usize {
            self.unsent
        }

        pub fn peek_unsent(&self) -> Option<&[u8]> {
            if self.unsent == 0 {
                return None;
            }
            let off = self.count - self.unsent;
            let idx = (self.head + off) % LOG_CAP;
            Some(&self.lines[idx][..usize::from(self.lens[idx])])
        }

        pub fn pop_sent(&mut self) {
            if self.unsent > 0 {
                self.unsent -= 1;
            }
        }

        /// Recent line i (0 = newest)
        pub fn recent(&self, rev_idx: usize) -> Option<&str> {
            if rev_idx >= self.count {
                return None;
            }
            let off = self.count - 1 - rev_idx;
            let idx = (self.head + off) % LOG_CAP;
            let bytes = &self.lines[idx][..usize::from(self.lens[idx])];
            core::str::from_utf8(bytes).ok()
        }
    }

    #[derive(Clone, Copy, Debug, PartialEq)]
    pub enum Cmd {
        Ping,
        Dump,
        Clear,
        Gps(bool),
        Mode(u32),
        UxGet(u32),
        Unknown,
    }

    fn parse_u32(s: &str, radix: u32) -> Option<u32> {
        let s = s.trim();
        let (s, r) = if let Some(rest) = s.strip_prefix("0x").or_else(|| s.strip_prefix("0X")) {
            (rest, 16)
        } else {
            (s, radix)
        };
        if s.is_empty() {
            return None;
        }
        u32::from_str_radix(s, r).ok()
    }

    pub fn parse_cmd(raw: &[u8]) -> Cmd {
        let Ok(s) = core::str::from_utf8(raw) else {
            return Cmd::Unknown;
        };
        let s = s.trim();
        if s == "!ping" {
            Cmd::Ping
        } else if s == "!dump" {
            Cmd::Dump
        } else if s == "!clear" {
            Cmd::Clear
        } else if let Some(arg) = s.strip_prefix("!gps ") {
            match arg.trim() {
                "1" | "on" | "true" => Cmd::Gps(true),
                "0" | "off" | "false" => Cmd::Gps(false),
                _ => Cmd::Unknown,
            }
        } else if let Some(arg) = s.strip_prefix("!mode ") {
            match parse_u32(arg, 10) {
                Some(m) if m <= 5 => Cmd::Mode(m),
                _ => Cmd::Unknown,
            }
        } else if let Some(arg) = s.strip_prefix("!ux ") {
            match parse_u32(arg, 16) {
                Some(p) => Cmd::UxGet(p),
                None => Cmd::Unknown,
            }
        } else {
            Cmd::Unknown
        }
    }
}

#[cfg(target_os = "none")]
mod device {
    use crate::proto::{parse_cmd, Cmd, Line, LogRing, LOG_LINE, MSG_MAX};
    use core::fmt::Write;
    use core::ptr::addr_of_mut;
    use core::sync::atomic::{AtomicPtr, Ordering};

    const ABI: u16 = 1;
    pub const ABI_MINOR: u16 = 1;

    #[unsafe(no_mangle)]
    pub static WP2_ABI_MINOR: u16 = ABI_MINOR;

    const TOUCH_UP: u8 = 2;
    const CROWN: u8 = 3;
    const BUTTON: u8 = 4;
    const PAUSE: u8 = 5;
    const RESUME: u8 = 6;
    const MESSAGE: u8 = 7;
    const GPS: u8 = 11;

    const WEWEAR_CTX: u32 = 0x3801_A658;
    const SESSION_KEY: u32 = 0x3800_29A6;
    const AUTHKEY: u32 = 0x3804_8E08;
    const UX2SYS_SET: u32 = 0x100E_07B9;
    const UX2SYS_GET: u32 = 0x100E_082D;
    const PROP_PHONE_LINK: u32 = 0x31;
    const PROP_GPS_SNR: u32 = 0x62;
    const PROP_GPS_MODE: u32 = 0x63;
    const GPS_STATE: u32 = 0x3804_43F4;
    const GPS_INFO: u32 = 0x3801_6C40;
    const GPS_SNR_CNT: u32 = 0x3805_42C8;
    const GPS_P62_BUF: u32 = 0x3800_CD80;

    static GPS_ON: [u8; 6] = [0x13, 2, 0, 0, 2, 1];
    static GPS_OFF: [u8; 6] = [0x13, 2, 0, 0, 2, 0];
    static mut FIX_BUF: [u8; 24] = [0; 24];
    static mut UX_BUF: [u32; 40] = [0; 40];
    static mut RING: LogRing = LogRing::new();

    #[repr(C)]
    #[derive(Clone, Copy, Default)]
    pub struct Event {
        pub kind: u8,
        pub _pad: u8,
        pub x: i16,
        pub y: i16,
        pub delta: i16,
    }

    #[repr(C)]
    pub struct Api {
        pub abi: u16,
        pub abi_minor: u16,
        pub width: u16,
        pub height: u16,
        pub fill_rect: extern "C" fn(x: i16, y: i16, w: u16, h: u16, rgb565: u16),
        pub draw_text: extern "C" fn(x: i16, y: i16, text: *const u8, len: usize, rgb565: u16),
        pub present: extern "C" fn(),
        pub next_event: extern "C" fn(event: *mut Event, timeout_ms: u32) -> bool,
        pub motor: extern "C" fn(duty_permille: u16, freq_hz: u16) -> i32,
        pub millis: extern "C" fn() -> u32,
        pub exit: extern "C" fn(code: i32) -> !,
        pub send_msg: extern "C" fn(data: *const u8, len: usize) -> i32,
        pub recv_msg: extern "C" fn(buf: *mut u8, cap: usize) -> i32,
        pub load_data: extern "C" fn(buf: *mut u8, cap: usize) -> i32,
        pub save_data: extern "C" fn(data: *const u8, len: usize) -> i32,
        pub get_time: extern "C" fn(out: *mut [u8; 12]) -> i32,
        pub get_battery: extern "C" fn() -> i32,
        pub screen_on: extern "C" fn(on: bool) -> i32,
        pub lv_submit: extern "C" fn(buf: *const u8, len: usize) -> i32,
        pub own_back: extern "C" fn(on: bool),
    }

    static API: AtomicPtr<Api> = AtomicPtr::new(core::ptr::null_mut());

    #[unsafe(no_mangle)]
    #[unsafe(link_section = ".entry")]
    pub extern "C" fn _start(api: &'static Api) -> i32 {
        if api.abi != ABI || api.abi_minor < unsafe { core::ptr::read_volatile(&WP2_ABI_MINOR) } {
            return -2;
        }
        API.store(api as *const Api as *mut Api, Ordering::Relaxed);
        app_main(api)
    }

    #[panic_handler]
    fn panic(_: &core::panic::PanicInfo) -> ! {
        if let Some(api) = unsafe { API.load(Ordering::Relaxed).as_ref() } {
            let msg = b"PANIC log-bridge";
            let _ = (api.send_msg)(msg.as_ptr(), msg.len());
            (api.exit)(-1);
        }
        loop {}
    }

    fn rd_u8(addr: u32) -> u8 {
        unsafe { (addr as *const u8).read_volatile() }
    }

    fn rd_u32(addr: u32) -> u32 {
        unsafe { (addr as *const u32).read_volatile() }
    }

    fn rd_u64(addr: u32) -> u64 {
        let mut lo = [0u8; 8];
        for (i, b) in lo.iter_mut().enumerate() {
            *b = rd_u8(addr + i as u32);
        }
        u64::from_le_bytes(lo)
    }

    fn nonzero16(addr: u32) -> u8 {
        for i in 0..16 {
            if rd_u8(addr + i) != 0 {
                return 1;
            }
        }
        0
    }

    fn gps_req(api: &Api, on: bool) -> i32 {
        if api.abi_minor < 2 {
            return -22;
        }
        let r = if on { &GPS_ON } else { &GPS_OFF };
        (api.lv_submit)(r.as_ptr(), r.len())
    }

    fn read_gps_fix(api: &Api) -> Option<(u8, u8, u16, u32, bool, bool, i32)> {
        if api.abi_minor < 2 {
            return None;
        }
        let buf = unsafe { &mut *addr_of_mut!(FIX_BUF) };
        buf[..4].copy_from_slice(&[0x18, 20, 0, 0]);
        if (api.lv_submit)(buf.as_ptr(), buf.len()) != 0 {
            return None;
        }
        let lat_nz = i32::from_le_bytes([buf[4], buf[5], buf[6], buf[7]]) != 0;
        let lon_nz = i32::from_le_bytes([buf[8], buf[9], buf[10], buf[11]]) != 0;
        let alt_dm = i32::from_le_bytes([buf[12], buf[13], buf[14], buf[15]]);
        let ms = u32::from_le_bytes([buf[16], buf[17], buf[18], buf[19]]);
        let fix = buf[20];
        let sats = buf[21];
        let ttff = u16::from_le_bytes([buf[22], buf[23]]);
        Some((fix, sats, ttff, ms, lat_nz, lon_nz, alt_dm))
    }

    fn ux_get(prop: u32) -> (i32, u32) {
        let buf = unsafe { &mut *addr_of_mut!(UX_BUF) };
        buf[0] = 0;
        let f: extern "C" fn(u32, *mut u32) -> i32 = unsafe { core::mem::transmute(UX2SYS_GET as usize) };
        let rc = f(prop, buf.as_mut_ptr());
        (rc, buf[0])
    }

    fn ux_set(prop: u32, val: u32) -> i32 {
        let f: extern "C" fn(u32, *const u32) -> i32 = unsafe { core::mem::transmute(UX2SYS_SET as usize) };
        f(prop, &val)
    }

    #[derive(Clone, Copy, PartialEq)]
    struct Snap {
        ms_s: u32,
        ctx_conn: u8,
        ak: u8,
        sk: u8,
        phone_rc: i32,
        phone_val: u32,
        st: [u8; 6],
        snr_cnt: u32,
        snr_nz: u8,
        snr_max: u8,
        raw_fix: u32,
        raw_sats: u32,
        raw_ttff: u32,
        lat_nz: u8,
        lon_nz: u8,
        p62_rc: i32,
        p62_val: u32,
        p62_buf0: u32,
    }

    fn snapshot(api: &Api) -> Snap {
        let ctx = rd_u32(WEWEAR_CTX);
        let ctx_conn = if ctx != 0 { rd_u8(ctx + 4) & 1 } else { 0 };
        let mut st = [0u8; 6];
        for (i, b) in st.iter_mut().enumerate() {
            *b = rd_u8(GPS_STATE + i as u32);
        }
        let mut snr_nz = 0u8;
        let mut snr_max = 0u8;
        for i in 0..0x31u32 {
            let v = rd_u8(GPS_INFO + i);
            if v != 0 {
                snr_nz = snr_nz.saturating_add(1);
                if v > snr_max {
                    snr_max = v;
                }
            }
        }
        let (phone_rc, phone_val) = ux_get(PROP_PHONE_LINK);
        let (p62_rc, p62_val) = ux_get(PROP_GPS_SNR);
        Snap {
            ms_s: (api.millis)() / 1000,
            ctx_conn,
            ak: nonzero16(AUTHKEY),
            sk: nonzero16(SESSION_KEY),
            phone_rc,
            phone_val,
            st,
            snr_cnt: rd_u32(GPS_SNR_CNT),
            snr_nz,
            snr_max,
            raw_fix: rd_u32(GPS_INFO + 0x4C),
            raw_sats: rd_u32(GPS_INFO + 0x50),
            raw_ttff: rd_u32(GPS_INFO + 0x54),
            lat_nz: u8::from(rd_u64(GPS_INFO + 0x38) != 0),
            lon_nz: u8::from(rd_u64(GPS_INFO + 0x40) != 0),
            p62_rc,
            p62_val,
            p62_buf0: rd_u32(GPS_P62_BUF),
        }
    }

    fn log_push(line: &Line<LOG_LINE>) {
        unsafe { (*addr_of_mut!(RING)).push(line.bytes()) };
    }

    fn flush(api: &Api) -> i32 {
        let ring = unsafe { &mut *addr_of_mut!(RING) };
        let mut last_rc = 0;
        while let Some(msg) = ring.peek_unsent() {
            let rc = (api.send_msg)(msg.as_ptr(), msg.len());
            last_rc = rc;
            if rc == 0 {
                ring.pop_sent();
            } else {
                break;
            }
        }
        last_rc
    }

    fn emit_snap(api: &Api, s: &Snap, gps_rc: i32, evt_cnt: u32, tag: &str) {
        let mut l = Line::<LOG_LINE>::new();
        let _ = write!(
            l,
            "{} t={} st=[{},{},{},{},{},{}] rc={} evt={}",
            tag, s.ms_s, s.st[0], s.st[1], s.st[2], s.st[3], s.st[4], s.st[5], gps_rc, evt_cnt
        );
        log_push(&l);

        l = Line::new();
        let _ = write!(
            l,
            "BLE t={} conn={} ak={} sk={} ph={}:{} p62={}:{:#x} buf={:#x}",
            s.ms_s, s.ctx_conn, s.ak, s.sk, s.phone_rc, s.phone_val, s.p62_rc, s.p62_val, s.p62_buf0
        );
        log_push(&l);

        l = Line::new();
        let _ = write!(
            l,
            "INFO t={} fix={} sat={} ttff={} snr={}/{}/{} lat={} lon={}",
            s.ms_s, s.raw_fix, s.raw_sats, s.raw_ttff, s.snr_cnt, s.snr_nz, s.snr_max, s.lat_nz, s.lon_nz
        );
        log_push(&l);

        l = Line::new();
        match read_gps_fix(api) {
            Some((f, sat, ttff, ms, lat_nz, lon_nz, alt)) => {
                let _ = write!(
                    l,
                    "FIX t={} ms={} f={} sat={} ttff={} alt={} l={}/{}",
                    s.ms_s, ms, f, sat, ttff, alt, u8::from(lat_nz), u8::from(lon_nz)
                );
            }
            None => {
                let _ = write!(l, "FIX t={} None", s.ms_s);
            }
        }
        log_push(&l);
    }

    fn mode_name(m: u8) -> &'static str {
        match m {
            0 => "OFF",
            1 => "Normal",
            2 => "EPO-DL",
            3 => "FW-DL",
            4 => "Mode4",
            5 => "Mode5",
            _ => "Unk",
        }
    }

    fn rc_text(rc: i32) -> &'static str {
        match rc {
            0 => "OK",
            -1 => "NoPerm",
            -11 => "Busy",
            -22 => "OldLoader",
            -107 => "NoBLE",
            _ => "Err",
        }
    }

    fn draw_screen(api: &Api, s: &Snap, on: bool, gps_rc: i32, evt_cnt: u32, send_rc: i32) {
        (api.fill_rect)(0, 0, api.width, api.height, 0x0000);

        let mut l = Line::<32>::new();
        let _ = write!(l, "GPS LOG BRIDGE (v1.{})", api.abi_minor);
        let t = l.as_str();
        (api.draw_text)(52, 42, t.as_ptr(), t.len(), 0x07FF);

        l = Line::new();
        let host = if send_rc == 0 { "Host:OK" } else if send_rc == -107 { "Host:Wait" } else { "Host:Err" };
        let phone = if s.phone_rc == 0 && s.phone_val != 0 { "Phone:UP" } else { "Phone:DOWN" };
        let _ = write!(l, "{host}  {phone}");
        let t = l.as_str();
        (api.draw_text)(40, 68, t.as_ptr(), t.len(), if send_rc == 0 { 0x07E0 } else { 0xFFE0 });

        l = Line::new();
        let keys = match (s.ak != 0, s.sk != 0) {
            (true, true) => "Pair:OK  Sess:OK",
            (true, false) => "Pair:OK  Sess:NONE",
            (false, _) => "Pair:NONE (Re-pair)",
        };
        let _ = write!(l, "{keys} BLE:{}", if s.ctx_conn != 0 { "ON" } else { "OFF" });
        let t = l.as_str();
        (api.draw_text)(40, 94, t.as_ptr(), t.len(), if s.ak != 0 { 0xFFFF } else { 0xF800 });

        l = Line::new();
        let _ = write!(
            l,
            "GPS:{} {} ({})",
            if on { "ReqON" } else { "ReqOFF" },
            rc_text(gps_rc),
            gps_rc
        );
        let t = l.as_str();
        (api.draw_text)(40, 120, t.as_ptr(), t.len(), if gps_rc == 0 { 0xFFFF } else { 0xF800 });

        l = Line::new();
        let _ = write!(
            l,
            "HW:{} Act:{} Spc:{}",
            mode_name(s.st[1]),
            mode_name(s.st[2]),
            mode_name(s.st[3])
        );
        let t = l.as_str();
        (api.draw_text)(40, 146, t.as_ptr(), t.len(), if s.st[2] != 0 { 0x07E0 } else { 0xFD20 });

        l = Line::new();
        if s.raw_fix > 0 {
            let _ = write!(l, "FIX:LOCKED {} sat {}s", s.raw_sats, s.raw_ttff);
        } else {
            let _ = write!(l, "FIX:NONE snr={}/{}", s.snr_cnt, s.snr_max);
        }
        let t = l.as_str();
        (api.draw_text)(40, 172, t.as_ptr(), t.len(), if s.raw_fix > 0 { 0x07E0 } else { 0xFD20 });

        l = Line::new();
        let _ = write!(l, "Evt:{} t={}s Tap:GPS Btn:Exit", evt_cnt, s.ms_s);
        let t = l.as_str();
        (api.draw_text)(36, 198, t.as_ptr(), t.len(), 0x8410);

        let ring = unsafe { &*addr_of_mut!(RING) };
        for row in 0..7usize {
            if let Some(txt) = ring.recent(row) {
                let show = if txt.len() > 24 { &txt[..24] } else { txt };
                (api.draw_text)(36, 226 + row as i16 * 22, show.as_ptr(), show.len(), 0xCE59);
            }
        }
        (api.present)();
    }

    fn app_main(api: &'static Api) -> i32 {
        (api.screen_on)(true);
        let mut gps_on = true;
        let mut gps_rc = gps_req(api, true);
        let mut evt_cnt = 0u32;

        let mut boot = Line::<LOG_LINE>::new();
        let _ = write!(
            boot,
            "BOOT abi={}.{} gps_rc={} ctx_addr={:#x}",
            api.abi,
            api.abi_minor,
            gps_rc,
            rd_u32(WEWEAR_CTX)
        );
        log_push(&boot);

        let mut prev = snapshot(api);
        emit_snap(api, &prev, gps_rc, evt_cnt, "INIT");
        let mut send_rc = flush(api);
        draw_screen(api, &prev, gps_on, gps_rc, evt_cnt, send_rc);

        let mut last_beat = prev.ms_s;
        let mut msg_buf = [0u8; MSG_MAX];
        loop {
            let mut ev = Event::default();
            let got = (api.next_event)(&mut ev, 1000);
            if got {
                match ev.kind {
                    BUTTON => return 0,
                    TOUCH_UP => {
                        gps_on = !gps_on;
                        gps_rc = gps_req(api, gps_on);
                        let mut l = Line::<LOG_LINE>::new();
                        let _ = write!(l, "TOUCH gps={} rc={}", u8::from(gps_on), gps_rc);
                        log_push(&l);
                    }
                    CROWN => {
                        let s = snapshot(api);
                        emit_snap(api, &s, gps_rc, evt_cnt, "CROWN");
                    }
                    GPS => {
                        evt_cnt = evt_cnt.wrapping_add(1);
                        if evt_cnt <= 3 || ev.x > 0 || evt_cnt % 10 == 0 {
                            let mut l = Line::<LOG_LINE>::new();
                            let _ = write!(l, "GPS_EVT #{} x={} y={}", evt_cnt, ev.x, ev.y);
                            log_push(&l);
                        }
                    }
                    PAUSE | RESUME => {
                        let mut l = Line::<LOG_LINE>::new();
                        let _ = write!(l, "LIFECYCLE kind={}", ev.kind);
                        log_push(&l);
                    }
                    MESSAGE => {}
                    _ => {}
                }
            }

            loop {
                let n = (api.recv_msg)(msg_buf.as_mut_ptr(), msg_buf.len());
                if n <= 0 {
                    break;
                }
                let raw = &msg_buf[..n as usize];
                match parse_cmd(raw) {
                    Cmd::Ping => {
                        let s = snapshot(api);
                        emit_snap(api, &s, gps_rc, evt_cnt, "PING");
                    }
                    Cmd::Dump => unsafe { (*addr_of_mut!(RING)).replay_all() },
                    Cmd::Clear => unsafe { (*addr_of_mut!(RING)).clear() },
                    Cmd::Gps(on) => {
                        gps_on = on;
                        gps_rc = gps_req(api, on);
                        let mut l = Line::<LOG_LINE>::new();
                        let _ = write!(l, "CMD_GPS on={} rc={}", u8::from(on), gps_rc);
                        log_push(&l);
                    }
                    Cmd::Mode(m) => {
                        let rc = ux_set(PROP_GPS_MODE, m);
                        let s = snapshot(api);
                        let mut l = Line::<LOG_LINE>::new();
                        let _ = write!(
                            l,
                            "CMD_MODE m={} ux_rc={} st=[{},{},{},{},{}]",
                            m, rc, s.st[0], s.st[1], s.st[2], s.st[3], s.st[4]
                        );
                        log_push(&l);
                    }
                    Cmd::UxGet(p) => {
                        let (rc, v) = ux_get(p);
                        let mut l = Line::<LOG_LINE>::new();
                        let _ = write!(l, "CMD_UX p={:#x} rc={} val={:#x}({})", p, rc, v, v);
                        log_push(&l);
                    }
                    Cmd::Unknown => {
                        let mut l = Line::<LOG_LINE>::new();
                        let _ = write!(l, "CMD_UNK {}", core::str::from_utf8(raw).unwrap_or("?"));
                        log_push(&l);
                    }
                }
            }

            let cur = snapshot(api);
            let state_changed = cur.st != prev.st
                || cur.ctx_conn != prev.ctx_conn
                || cur.raw_fix != prev.raw_fix
                || cur.raw_sats != prev.raw_sats
                || cur.snr_cnt != prev.snr_cnt
                || cur.snr_max != prev.snr_max
                || cur.phone_val != prev.phone_val;
            if state_changed {
                emit_snap(api, &cur, gps_rc, evt_cnt, "CHG");
                last_beat = cur.ms_s;
            } else if cur.ms_s.wrapping_sub(last_beat) >= 5 {
                emit_snap(api, &cur, gps_rc, evt_cnt, "TICK");
                last_beat = cur.ms_s;
            }
            prev = cur;
            send_rc = flush(api);
            draw_screen(api, &cur, gps_on, gps_rc, evt_cnt, send_rc);
        }
    }
}

#[cfg(not(target_os = "none"))]
fn main() {}

#[cfg(test)]
mod tests {
    use super::proto::{parse_cmd, Cmd, Line, LogRing};
    use core::fmt::Write;

    #[test]
    fn parse_commands() {
        assert_eq!(parse_cmd(b"!ping"), Cmd::Ping);
        assert_eq!(parse_cmd(b"!dump"), Cmd::Dump);
        assert_eq!(parse_cmd(b"!gps 1"), Cmd::Gps(true));
        assert_eq!(parse_cmd(b"!gps off"), Cmd::Gps(false));
        assert_eq!(parse_cmd(b"!mode 4"), Cmd::Mode(4));
        assert_eq!(parse_cmd(b"!ux 0x62"), Cmd::UxGet(0x62));
        assert_eq!(parse_cmd(b"!ux 31"), Cmd::UxGet(0x31));
        assert_eq!(parse_cmd(b"!mode 9"), Cmd::Unknown);
    }

    #[test]
    fn ring_buffers_and_replays() {
        let mut r = LogRing::new();
        for i in 0..40 {
            let mut l = Line::<32>::new();
            let _ = write!(l, "line-{i}");
            r.push(l.bytes());
        }
        assert_eq!(r.recent(0), Some("line-39"));
        while r.peek_unsent().is_some() {
            r.pop_sent();
        }
        assert_eq!(r.pending_count(), 0);
        r.replay_all();
        assert!(r.pending_count() > 0);
        assert_eq!(r.peek_unsent(), Some(b"line-8".as_slice()));
    }
}
