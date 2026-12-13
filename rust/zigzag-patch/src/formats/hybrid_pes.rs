//! Hybrid PES container support for the internal ZigZag fork.
//!
//! Drop this file into a ZigZag checkout as src/formats/hybrid_pes.rs, register it in
//! src/formats/mod.rs with:  pub mod hybrid_pes;
//! then wire the three call sites described in zigzag-patch/README.md.
//!
//! Layout (trailer mode):
//!   [12 byte PES header][PES section][PEC section][gzip payload][16 byte footer]
//! Layout (gap mode):
//!   [12 byte PES header][PES section][gzip payload][16 byte footer][PEC section]
//! Footer: payload_len u32 LE | payload_crc u32 LE | magic b"ZZSVG001"

use std::io::{Read, Write};
use std::sync::atomic::{AtomicBool, Ordering};

/// Set from the CLI's global --embed-svg switch.
static EMBED_SVG: AtomicBool = AtomicBool::new(false);

pub fn set_embed(on: bool) {
    EMBED_SVG.store(on, Ordering::Relaxed);
}

pub fn embed_enabled() -> bool {
    EMBED_SVG.load(Ordering::Relaxed)
}

pub const MAGIC: &[u8; 8] = b"ZZSVG001";
pub const FOOTER_LEN: usize = 16;
pub const MAX_PAYLOAD_BYTES: usize = 10 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum HybridMode {
    Trailer,
    Gap,
}

#[derive(Debug)]
pub enum HybridError {
    BadMagic,
    CrcMismatch { expected: u32, actual: u32 },
    InvalidLength(u32),
    Gzip(String),
    Io(String),
}

impl std::fmt::Display for HybridError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            HybridError::BadMagic => write!(f, "ZZSVG001 magic not found"),
            HybridError::CrcMismatch { expected, actual } => {
                write!(f, "CRC32 mismatch: expected {:#010x}, got {:#010x}", expected, actual)
            }
            HybridError::InvalidLength(n) => write!(f, "invalid embedded payload length {}", n),
            HybridError::Gzip(m) => write!(f, "gzip: {}", m),
            HybridError::Io(m) => write!(f, "io: {}", m),
        }
    }
}

impl std::error::Error for HybridError {}

fn pec_offset(bytes: &[u8]) -> u32 {
    u32::from_le_bytes([bytes[8], bytes[9], bytes[10], bytes[11]])
}

fn footer(payload_len: u32, crc: u32) -> [u8; FOOTER_LEN] {
    let mut buf = [0u8; FOOTER_LEN];
    buf[0..4].copy_from_slice(&payload_len.to_le_bytes());
    buf[4..8].copy_from_slice(&crc.to_le_bytes());
    buf[8..16].copy_from_slice(MAGIC);
    buf
}

/// Try to extract the embedded editable SVG from a .pes file.
/// Returns None when the file is a plain PES (no hybrid payload), so the caller
/// can silently fall back to the normal dead-stitch import path.
pub fn extract_embedded_svg(bytes: &[u8]) -> Option<Result<String, HybridError>> {
    if bytes.len() < 12 {
        return None;
    }
    // Trailer mode: the footer sits at the very end of the file.
    if bytes.len() >= FOOTER_LEN {
        let start = bytes.len() - FOOTER_LEN;
        if &bytes[start + 8..start + 16] == MAGIC {
            return Some(read_payload(bytes, start));
        }
    }
    // Gap mode: the footer sits immediately before the PEC section.
    let offset = pec_offset(bytes) as usize;
    if offset >= FOOTER_LEN && offset <= bytes.len() {
        let start = offset - FOOTER_LEN;
        if &bytes[start + 8..start + 16] == MAGIC {
            return Some(read_payload(bytes, start));
        }
    }
    None
}

fn read_payload(bytes: &[u8], start: usize) -> Result<String, HybridError> {
    let payload_len = u32::from_le_bytes([bytes[start], bytes[start + 1], bytes[start + 2], bytes[start + 3]]);
    let crc = u32::from_le_bytes([bytes[start + 4], bytes[start + 5], bytes[start + 6], bytes[start + 7]]);
    if payload_len == 0 || payload_len as usize > MAX_PAYLOAD_BYTES {
        return Err(HybridError::InvalidLength(payload_len));
    }
    let begin = start
        .checked_sub(payload_len as usize)
        .ok_or(HybridError::InvalidLength(payload_len))?;
    let payload = &bytes[begin..start];
    let actual = crc32fast::hash(payload);
    if actual != crc {
        return Err(HybridError::CrcMismatch { expected: crc, actual });
    }
    let mut decoder = flate2::read::GzDecoder::new(payload);
    let mut svg = String::new();
    decoder
        .read_to_string(&mut svg)
        .map_err(|e| HybridError::Gzip(e.to_string()))?;
    Ok(svg)
}

/// Wrap a standard PES byte stream with the editable SVG payload.
pub fn embed_svg_into_pes(raw_pes: &[u8], svg: &str, mode: HybridMode) -> Result<Vec<u8>, HybridError> {
    if raw_pes.len() < 12 {
        return Err(HybridError::InvalidLength(0));
    }
    let mut encoder = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::new(6));
    encoder
        .write_all(svg.as_bytes())
        .map_err(|e| HybridError::Gzip(e.to_string()))?;
    let compressed = encoder.finish().map_err(|e| HybridError::Gzip(e.to_string()))?;
    if compressed.len() > MAX_PAYLOAD_BYTES {
        return Err(HybridError::InvalidLength(compressed.len() as u32));
    }
    let crc = crc32fast::hash(&compressed);
    let foot = footer(compressed.len() as u32, crc);

    match mode {
        HybridMode::Trailer => {
            let mut out = raw_pes.to_vec();
            out.extend_from_slice(&compressed);
            out.extend_from_slice(&foot);
            Ok(out)
        }
        HybridMode::Gap => {
            let offset = pec_offset(raw_pes) as usize;
            if offset < 12 || offset > raw_pes.len() {
                return Err(HybridError::InvalidLength(offset as u32));
            }
            let new_offset = offset + compressed.len() + FOOTER_LEN;
            let mut out = Vec::with_capacity(raw_pes.len() + compressed.len() + FOOTER_LEN);
            out.extend_from_slice(&raw_pes[0..8]);
            out.extend_from_slice(&(new_offset as u32).to_le_bytes());
            out.extend_from_slice(&raw_pes[12..offset]);
            out.extend_from_slice(&compressed);
            out.extend_from_slice(&foot);
            out.extend_from_slice(&raw_pes[offset..]);
            Ok(out)
        }
    }
}

/// True when the bytes already carry a hybrid payload.
pub fn is_hybrid_pes(bytes: &[u8]) -> bool {
    matches!(extract_embedded_svg(bytes), Some(Ok(_)))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn fake_pes() -> Vec<u8> {
        let mut out = Vec::new();
        out.extend_from_slice(b"#PES0001");
        out.extend_from_slice(&20u32.to_le_bytes());
        out.extend_from_slice(&[0u8; 8]); // pretend PES section
        out.extend_from_slice(&[0xAAu8; 64]); // pretend PEC section
        out
    }

    #[test]
    fn round_trip_trailer_and_gap() {
        let raw = fake_pes();
        for mode in [HybridMode::Trailer, HybridMode::Gap] {
            let packed = embed_svg_into_pes(&raw, "<svg id=\"a\"/>", mode).unwrap();
            let svg = extract_embedded_svg(&packed).unwrap().unwrap();
            assert_eq!(svg, "<svg id=\"a\"/>");
        }
    }

    #[test]
    fn plain_pes_returns_none() {
        assert!(extract_embedded_svg(&fake_pes()).is_none());
    }

    #[test]
    fn corruption_is_reported() {
        let raw = fake_pes();
        let mut packed = embed_svg_into_pes(&raw, "<svg/>", HybridMode::Trailer).unwrap();
        // Flip a byte inside the compressed payload (before the 16-byte footer)
        // so the ZZSVG001 magic remains intact and the CRC32 check triggers.
        let payload_byte = packed.len() - FOOTER_LEN - 1;
        packed[payload_byte] ^= 0xFF;
        assert!(extract_embedded_svg(&packed).unwrap().is_err());
    }
}
