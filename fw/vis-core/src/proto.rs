use crate::layout::{STUB_SLOT, UI_SLOT};

pub const MAX_DATA: usize = 128;
pub const INFO: u16 = 0x90A0;
pub const BEGIN: u16 = 0x90A1;
pub const DATA: u16 = 0x90A2;
pub const END: u16 = 0x90A3;
pub const DELETE: u16 = 0x90A4;

#[derive(Clone, Copy, Debug, PartialEq)]
#[repr(u8)]
pub enum Status {
    Ok = 0,
    BadRequest = 1,
    Io = 2,
    Sequence = 3,
    Crc = 4,
    Busy = 5,
    Invalid = 6,
}

#[derive(Debug, PartialEq)]
pub enum Request<'a> {
    UiInfo,
    StubVersion,
    Begin { size: u32, crc: u32 },
    Data { offset: u32, bytes: &'a [u8] },
    End,
    Delete,
}

fn word(raw: &[u8], off: usize) -> u32 {
    u32::from_le_bytes(raw[off..off + 4].try_into().unwrap())
}

pub fn parse(c2: u16, payload: &[u8]) -> Result<Request<'_>, Status> {
    match (c2, payload.len()) {
        (INFO, 1) if payload[0] == STUB_SLOT => Ok(Request::StubVersion),
        (INFO, 1) if payload[0] == UI_SLOT => Ok(Request::UiInfo),
        (BEGIN, 9) if payload[0] == UI_SLOT => Ok(Request::Begin { size: word(payload, 1), crc: word(payload, 5) }),
        (DATA, 5..=0x84) => Ok(Request::Data { offset: word(payload, 0), bytes: &payload[4..] }),
        (END, 1) => Ok(Request::End),
        (DELETE, 1) if payload[0] == UI_SLOT => Ok(Request::Delete),
        _ => Err(Status::BadRequest),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parse_requests() {
        assert_eq!(parse(INFO, &[STUB_SLOT]), Ok(Request::StubVersion));
        assert_eq!(parse(INFO, &[UI_SLOT]), Ok(Request::UiInfo));
        assert_eq!(parse(INFO, &[0]), Err(Status::BadRequest));
        assert_eq!(parse(BEGIN, &[UI_SLOT, 0x10, 0, 0, 0, 1, 2, 3, 4]), Ok(Request::Begin { size: 16, crc: 0x0403_0201 }));
        assert_eq!(parse(BEGIN, &[0; 9]), Err(Status::BadRequest));
        assert_eq!(parse(DATA, &[4, 0, 0, 0, 9]), Ok(Request::Data { offset: 4, bytes: &[9] }));
        assert_eq!(parse(END, &[0]), Ok(Request::End));
        assert_eq!(parse(DELETE, &[UI_SLOT]), Ok(Request::Delete));
    }
}
