//! Hybrid PES container: a full PES/PEC file with a gzip-compressed editable SVG payload.
//!
//! Layout (trailer mode):
//!   [12 byte PES header][PES section][PEC section][payload][16 byte footer]
//! Layout (gap mode):
//!   [12 byte PES header][PES section][payload][16 byte footer][PEC section]
//! with the pec_offset field patched so readers still land on the PEC.
//!
//! The footer is always: payload_len u32 LE, payload_crc u32 LE, magic b"ZZSVG001".

use std::io::{Read, Write};

pub const MAGIC: &[u8; 8] = b"ZZSVG001";
pub const FOOTER_LEN: usize = 16;
pub const MAX_PAYLOAD_BYTES: usize = 10 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    Trailer,
    Gap,
}

impl Mode {
    pub fn parse(text: &str) -> Option<Mode> {
        match text.trim().to_ascii_lowercase().as_str() {
            "trailer" | "a" | "append" => Some(Mode::Trailer),
            "gap" | "b" | "insert" => Some(Mode::Gap),
            _ => None,
        }
    }
    pub fn as_str(&self) -> &'static str {
        match self {
            Mode::Trailer => "trailer",
            Mode::Gap => "gap",
        }
    }
}

#[derive(Debug)]
pub enum HybridError {
    TooShort(String),
    TooLarge(usize),
    BadMagic([u8; 8]),
    CrcMismatch { expected: u32, actual: u32 },
    Gzip(String),
    Utf8(String),
    BadOffset(u32),
}

impl std::fmt::Display for HybridError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            HybridError::TooShort(m) => write!(f, "file too short: {}", m),
            HybridError::TooLarge(n) => write!(f, "payload of {} bytes exceeds the 10 MB limit", n),
            HybridError::BadMagic(m) => {
                write!(f, "hybrid magic mismatch: {:?}", String::from_utf8_lossy(m))
            }
            HybridError::CrcMismatch { expected, actual } => {
                write!(
                    f,
                    "CRC32 mismatch: expected {:#010x}, got {:#010x}",
                    expected, actual
                )
            }
            HybridError::Gzip(m) => write!(f, "gzip decode failed: {}", m),
            HybridError::Utf8(m) => write!(f, "payload is not UTF-8: {}", m),
            HybridError::BadOffset(o) => write!(f, "pec_offset {} is invalid", o),
        }
    }
}

impl std::error::Error for HybridError {}

#[derive(Debug, Clone)]
pub struct Payload {
    pub svg: String,
    pub compressed_len: usize,
    pub crc32: u32,
    pub mode: Mode,
}

fn pec_offset(data: &[u8]) -> u32 {
    u32::from_le_bytes([data[8], data[9], data[10], data[11]])
}

fn gzip_compress(text: &str) -> Result<Vec<u8>, HybridError> {
    let mut encoder = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::new(6));
    encoder
        .write_all(text.as_bytes())
        .map_err(|e| HybridError::Gzip(e.to_string()))?;
    encoder
        .finish()
        .map_err(|e| HybridError::Gzip(e.to_string()))
}

fn gzip_decompress(payload: &[u8]) -> Result<String, HybridError> {
    let mut decoder = flate2::read::GzDecoder::new(payload);
    let mut out = String::new();
    decoder
        .read_to_string(&mut out)
        .map_err(|e| HybridError::Gzip(e.to_string()))?;
    Ok(out)
}

fn footer(payload_len: u32, crc: u32) -> [u8; FOOTER_LEN] {
    let mut buf = [0u8; FOOTER_LEN];
    buf[0..4].copy_from_slice(&payload_len.to_le_bytes());
    buf[4..8].copy_from_slice(&crc.to_le_bytes());
    buf[8..16].copy_from_slice(MAGIC);
    buf
}

/// Wrap a standard PES file with an editable SVG payload.
pub fn pack(raw_pes: &[u8], svg: &str, mode: Mode) -> Result<Vec<u8>, HybridError> {
    if raw_pes.len() < 12 {
        return Err(HybridError::TooShort("not a PES file".into()));
    }
    let compressed = gzip_compress(svg)?;
    if compressed.len() > MAX_PAYLOAD_BYTES {
        return Err(HybridError::TooLarge(compressed.len()));
    }
    let crc = crc32fast::hash(&compressed);
    let foot = footer(compressed.len() as u32, crc);

    match mode {
        Mode::Trailer => {
            let mut out = raw_pes.to_vec();
            out.extend_from_slice(&compressed);
            out.extend_from_slice(&foot);
            Ok(out)
        }
        Mode::Gap => {
            let offset = pec_offset(raw_pes) as usize;
            if offset < 12 || offset > raw_pes.len() {
                return Err(HybridError::BadOffset(offset as u32));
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

fn read_footer_at(data: &[u8], start: usize) -> Result<Payload, HybridError> {
    if start + FOOTER_LEN > data.len() {
        return Err(HybridError::TooShort(
            "no room for the hybrid footer".into(),
        ));
    }
    let payload_len = u32::from_le_bytes([
        data[start],
        data[start + 1],
        data[start + 2],
        data[start + 3],
    ]) as usize;
    let crc = u32::from_le_bytes([
        data[start + 4],
        data[start + 5],
        data[start + 6],
        data[start + 7],
    ]);
    let mut magic = [0u8; 8];
    magic.copy_from_slice(&data[start + 8..start + 16]);
    if &magic != MAGIC {
        return Err(HybridError::BadMagic(magic));
    }
    if payload_len == 0 || payload_len > MAX_PAYLOAD_BYTES {
        return Err(HybridError::TooLarge(payload_len));
    }
    if start < payload_len {
        return Err(HybridError::TooShort(
            "payload extends before the file start".into(),
        ));
    }
    let payload = &data[start - payload_len..start];
    let actual = crc32fast::hash(payload);
    if actual != crc {
        return Err(HybridError::CrcMismatch {
            expected: crc,
            actual,
        });
    }
    let svg = gzip_decompress(payload)?;
    Ok(Payload {
        svg,
        compressed_len: payload_len,
        crc32: crc,
        mode: Mode::Trailer,
    })
}

/// Try to read an embedded payload. Returns None for a plain PES file.
pub fn unpack(data: &[u8]) -> Option<Result<Payload, HybridError>> {
    // Trailer first: footer sits at the very end of the file.
    if data.len() >= FOOTER_LEN {
        let start = data.len() - FOOTER_LEN;
        if &data[start + 8..start + 16] == MAGIC {
            return Some(read_footer_at(data, start).map(|mut p| {
                p.mode = Mode::Trailer;
                p
            }));
        }
    }
    // Gap: footer sits immediately before the PEC section.
    if data.len() >= 12 {
        let offset = pec_offset(data) as usize;
        if offset >= FOOTER_LEN && offset <= data.len() {
            let start = offset - FOOTER_LEN;
            if start + FOOTER_LEN <= data.len() && &data[start + 8..start + 16] == MAGIC {
                return Some(read_footer_at(data, start).map(|mut p| {
                    p.mode = Mode::Gap;
                    p
                }));
            }
        }
    }
    None
}

#[derive(Debug, Clone, serde::Serialize)]
pub struct VerifyReport {
    pub has_payload: bool,
    pub mode: String,
    pub payload_len: usize,
    pub crc_ok: bool,
    pub svg_len: usize,
    pub errors: Vec<String>,
}

pub fn verify(data: &[u8]) -> VerifyReport {
    let mut errors = Vec::new();
    match unpack(data) {
        None => VerifyReport {
            has_payload: false,
            mode: "none".into(),
            payload_len: 0,
            crc_ok: false,
            svg_len: 0,
            errors: vec!["no hybrid payload found".into()],
        },
        Some(Err(err)) => {
            errors.push(err.to_string());
            VerifyReport {
                has_payload: true,
                mode: "unknown".into(),
                payload_len: 0,
                crc_ok: false,
                svg_len: 0,
                errors,
            }
        }
        Some(Ok(payload)) => {
            if !payload.svg.contains("<svg") {
                errors.push("payload does not look like an SVG document".into());
            }
            VerifyReport {
                has_payload: true,
                mode: payload.mode.as_str().into(),
                payload_len: payload.compressed_len,
                crc_ok: true,
                svg_len: payload.svg.len(),
                errors,
            }
        }
    }
}
