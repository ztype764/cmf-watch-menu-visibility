use crate::layout::UI_SIZE;

pub const HEADER_SIZE: usize = 0x40;
const MAGIC: &[u8; 4] = b"WP2A";
const CRC_SPAN: usize = 0x34;
pub const KIND_UI: u8 = 1;

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Header {
    pub kind: u8,
    pub abi: u16,
    pub abi_minor: u8,
    pub name: [u8; 24],
    pub version: u32,
    pub image_size: u32,
    pub entry: u32,
    pub reloc_count: u32,
    pub body_crc: u32,
}

#[derive(Debug, PartialEq)]
pub enum PkgError {
    Magic,
    HeaderCrc,
    Abi,
    Kind,
    Bounds,
    Name,
    Reloc,
}

fn word(raw: &[u8], off: usize) -> u32 {
    u32::from_le_bytes(raw[off..off + 4].try_into().unwrap())
}

pub fn parse_header(raw: &[u8; HEADER_SIZE]) -> Result<Header, PkgError> {
    if &raw[..4] != MAGIC || raw[0x38..].iter().any(|&b| b != 0) {
        return Err(PkgError::Magic);
    }
    if crc32(0, &raw[..CRC_SPAN]) != word(raw, CRC_SPAN) {
        return Err(PkgError::HeaderCrc);
    }
    let kind = raw[6];
    if kind != KIND_UI {
        return Err(PkgError::Kind);
    }
    let name: [u8; 24] = raw[8..0x20].try_into().unwrap();
    let len = name.iter().position(|&b| b == 0).unwrap_or(24);
    if len == 0 || len > 23 || name[len..].iter().any(|&b| b != 0) || core::str::from_utf8(&name[..len]).is_err() {
        return Err(PkgError::Name);
    }
    Ok(Header {
        kind,
        abi: u16::from_le_bytes([raw[4], raw[5]]),
        abi_minor: raw[7],
        name,
        version: word(raw, 0x20),
        image_size: word(raw, 0x24),
        entry: word(raw, 0x28),
        reloc_count: word(raw, 0x2C),
        body_crc: word(raw, 0x30),
    })
}

pub fn check_ui(h: &Header) -> Result<(), PkgError> {
    if h.kind != KIND_UI {
        return Err(PkgError::Kind);
    }
    if h.abi != 1 {
        return Err(PkgError::Abi);
    }
    if h.image_size > UI_SIZE || h.entry >= h.image_size || h.reloc_count > h.image_size / 4 {
        return Err(PkgError::Bounds);
    }
    Ok(())
}

pub fn relocate(image: &mut [u8], base: u32, relocs: &[u8], next: &mut usize) -> Result<(), PkgError> {
    if relocs.len() % 4 != 0 {
        return Err(PkgError::Reloc);
    }
    for r in relocs.chunks_exact(4) {
        let off = u32::from_le_bytes(r.try_into().unwrap()) as usize;
        if off < *next {
            return Err(PkgError::Reloc);
        }
        let end = off.checked_add(4).filter(|&e| e <= image.len()).ok_or(PkgError::Reloc)?;
        *next = off + 1;
        let w = u32::from_le_bytes(image[off..end].try_into().unwrap()).wrapping_add(base);
        image[off..end].copy_from_slice(&w.to_le_bytes());
    }
    Ok(())
}

pub fn crc32(init: u32, data: &[u8]) -> u32 {
    let mut c = !init;
    for &b in data {
        c ^= u32::from(b);
        for _ in 0..8 {
            c = (c >> 1) ^ (0xEDB8_8320 & (c & 1).wrapping_neg());
        }
    }
    !c
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn relocate_adds_base() {
        let mut img = [0x10, 0x00, 0x00, 0x00, 0x20, 0x00, 0x00, 0x00];
        let mut next = 0;
        relocate(&mut img, 0x3810_0000, &[0, 0, 0, 0, 4, 0, 0, 0], &mut next).unwrap();
        assert_eq!(u32::from_le_bytes(img[..4].try_into().unwrap()), 0x3810_0010);
        assert_eq!(u32::from_le_bytes(img[4..8].try_into().unwrap()), 0x3810_0020);
    }

    #[test]
    fn relocs_strictly_increase() {
        let mut img = [0u8; 8];
        let mut next = 0;
        assert_eq!(relocate(&mut img, 0x1000, &[4, 0, 0, 0, 4, 0, 0, 0], &mut next), Err(PkgError::Reloc));
    }
}
