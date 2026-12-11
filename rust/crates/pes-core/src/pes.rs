//! PES v1 writer (full, non-truncated) and a structural parser.

use crate::model::{Command, Pattern};
use crate::pec::{encode_pec, pec_color_index, PEC_HEADER_LEN};

pub const PES_V1_MAGIC: &[u8; 8] = b"#PES0001";
pub const CEMB_ONE: &[u8; 7] = b"CEmbOne";
pub const CSEW_SEG: &[u8; 7] = b"CSewSeg";

fn put_u16(out: &mut Vec<u8>, value: u16) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn put_f32(out: &mut Vec<u8>, value: f32) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn put_string16(out: &mut Vec<u8>, text: &str) {
    put_u16(out, text.len() as u16);
    out.extend_from_slice(text.as_bytes());
}

fn patch_u16(out: &mut [u8], at: usize, value: u16) {
    let bytes = value.to_le_bytes();
    out[at] = bytes[0];
    out[at + 1] = bytes[1];
}

fn write_sewseg_header(out: &mut Vec<u8>, bounds: (i32, i32, i32, i32)) -> usize {
    let (l, t, r, b) = bounds;
    let width = (r - l).max(0);
    let height = (b - t).max(0);
    for _ in 0..8 {
        put_u16(out, 0);
    }
    let trans_x = 1000.0f32 - width as f32 / 2.0;
    let trans_y = 1000.0f32 + height as f32 / 2.0;
    put_f32(out, 1.0);
    put_f32(out, 0.0);
    put_f32(out, 0.0);
    put_f32(out, 1.0);
    put_f32(out, trans_x);
    put_f32(out, trans_y);
    put_u16(out, 1);
    put_u16(out, 0);
    put_u16(out, 0);
    put_u16(out, width as u16);
    put_u16(out, height as u16);
    out.extend_from_slice(&[0u8; 8]);
    let placeholder = out.len();
    put_u16(out, 0);
    placeholder
}

/// Emit CSewSeg sections. Returns the number of sections written.
fn write_segments(out: &mut Vec<u8>, pattern: &Pattern, bounds: (i32, i32, i32, i32)) -> u16 {
    let (l, _, _, b) = bounds;
    let adjust_x = l;
    let adjust_y = b;

    let mut sections: u16 = 0;
    let mut colorlog: Vec<(u16, u16)> = Vec::new();
    let mut previous_color: i32 = -1;
    let mut color_index = 0usize;
    let mut stitched_x = 0i32;
    let mut stitched_y = 0i32;
    let mut first = true;

    let thread_color = |index: usize| -> u16 {
        pattern
            .threads
            .get(index)
            .map(|t| pec_color_index(t.rgb) as u16)
            .unwrap_or(1)
    };

    let mut i = 0usize;
    while i < pattern.stitches.len() {
        let cmd = pattern.stitches[i].command;
        let start = i;
        while i < pattern.stitches.len() && pattern.stitches[i].command == cmd {
            i += 1;
        }
        let group = &pattern.stitches[start..i];
        match cmd {
            Command::ColorChange => {
                color_index += 1;
                continue;
            }
            Command::End => continue,
            Command::Jump => {
                let last = group[group.len() - 1];
                let points = vec![
                    (stitched_x - adjust_x, stitched_y - adjust_y),
                    (last.x - adjust_x, last.y - adjust_y),
                ];
                let code = thread_color(color_index);
                if !first {
                    put_u16(out, 0x8003);
                }
                put_u16(out, 1);
                put_u16(out, code);
                put_u16(out, points.len() as u16);
                for p in &points {
                    put_u16(out, p.0 as i16 as u16);
                    put_u16(out, p.1 as i16 as u16);
                }
                if previous_color != code as i32 {
                    colorlog.push((sections, code));
                    previous_color = code as i32;
                }
                sections += 1;
                first = false;
            }
            Command::Stitch => {
                let code = thread_color(color_index);
                if !first {
                    put_u16(out, 0x8003);
                }
                put_u16(out, 0);
                put_u16(out, code);
                put_u16(out, group.len() as u16);
                for s in group {
                    stitched_x = s.x;
                    stitched_y = s.y;
                    put_u16(out, (s.x - adjust_x) as i16 as u16);
                    put_u16(out, (s.y - adjust_y) as i16 as u16);
                }
                if previous_color != code as i32 {
                    colorlog.push((sections, code));
                    previous_color = code as i32;
                }
                sections += 1;
                first = false;
            }
        }
    }

    put_u16(out, colorlog.len() as u16);
    for (section, code) in &colorlog {
        put_u16(out, *section);
        put_u16(out, *code);
    }
    sections
}

/// Build a full, non-truncated PES v1 file: header, CEmbOne, CSewSeg and PEC.
pub fn write_pes_v1(pattern: &Pattern) -> Vec<u8> {
    let mut out: Vec<u8> = Vec::with_capacity(16384);
    out.extend_from_slice(PES_V1_MAGIC);
    let pec_placeholder = out.len();
    out.extend_from_slice(&[0u8; 4]);

    let bounds = pattern.bounds();
    match bounds {
        None => {
            put_u16(&mut out, 0x01);
            put_u16(&mut out, 0x01);
            put_u16(&mut out, 0x00);
            put_u16(&mut out, 0x0000);
            put_u16(&mut out, 0x0000);
        }
        Some(b) => {
            put_u16(&mut out, 0x01);
            put_u16(&mut out, 0x01);
            put_u16(&mut out, 0x01);
            put_u16(&mut out, 0xFFFF);
            put_u16(&mut out, 0x0000);

            put_string16(&mut out, "CEmbOne");
            let section_placeholder = write_sewseg_header(&mut out, b);
            put_u16(&mut out, 0xFFFF);
            put_u16(&mut out, 0x0000);
            put_string16(&mut out, "CSewSeg");
            let sections = write_segments(&mut out, pattern, b);
            patch_u16(&mut out, section_placeholder, sections);
            put_u16(&mut out, 0x0000);
            put_u16(&mut out, 0x0000);
        }
    }

    let pec_offset = out.len() as u32;
    out[pec_placeholder..pec_placeholder + 4].copy_from_slice(&pec_offset.to_le_bytes());
    out.extend_from_slice(&encode_pec(pattern));
    out
}

// ---------------------------------------------------------------------------
// Parser
// ---------------------------------------------------------------------------

#[derive(Debug, Clone, serde::Serialize)]
pub struct PesInfo {
    pub magic: String,
    pub version: u8,
    pub file_size: usize,
    pub pec_offset: usize,
    pub has_cemb_one: bool,
    pub has_csew_seg: bool,
    pub pec_color_count: usize,
    pub pec_width_mm: f64,
    pub pec_height_mm: f64,
    pub pec_stitch_count: usize,
    pub pec_color_changes: usize,
    pub has_end_marker: bool,
    pub thumbnail_bytes: usize,
}

#[derive(Debug)]
pub struct PesError(pub String);

impl std::fmt::Display for PesError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}", self.0)
    }
}

impl std::error::Error for PesError {}

fn read_u16(data: &[u8], at: usize) -> u16 {
    u16::from_le_bytes([data[at], data[at + 1]])
}

/// Decode PEC stitch bytes into (stitches, colour changes, saw_end).
fn scan_pec_stitches(data: &[u8]) -> (usize, usize, bool) {
    let mut i = 0usize;
    let mut stitches = 0usize;
    let mut changes = 0usize;
    let mut saw_end = false;
    let mut pending = true;
    while i < data.len() {
        let b = data[i];
        if b == 0xFF {
            saw_end = true;
            break;
        }
        if b == 0xFE && i + 1 < data.len() && data[i + 1] == 0xB0 {
            changes += 1;
            i += 3;
            continue;
        }
        if b & 0x80 != 0 {
            i += 2;
        } else {
            i += 1;
        }
        // A stitch is a (dx, dy) pair, so only every second value counts.
        pending = !pending;
        if !pending {
            stitches += 1;
        }
    }
    (stitches, changes, saw_end)
}

pub fn parse_pes(data: &[u8]) -> Result<PesInfo, PesError> {
    if data.len() < 16 {
        return Err(PesError("file is too small to be a PES".into()));
    }
    let magic_bytes = &data[0..8];
    let magic = String::from_utf8_lossy(magic_bytes).to_string();
    if !magic.starts_with("#PES") {
        return Err(PesError(format!("bad PES signature: {:?}", magic)));
    }
    let version = magic_bytes[4..]
        .iter()
        .filter(|b| b.is_ascii_digit())
        .fold(0u8, |acc, b| {
            acc.saturating_mul(10).saturating_add(b - b'0')
        });
    let pec_offset = u32::from_le_bytes([data[8], data[9], data[10], data[11]]) as usize;
    if pec_offset < 12 || pec_offset >= data.len() {
        return Err(PesError(format!(
            "pec_offset {} is outside the file (size {})",
            pec_offset,
            data.len()
        )));
    }
    let pes_section = &data[12..pec_offset];
    let has_cemb_one = pes_section.windows(CEMB_ONE.len()).any(|w| w == CEMB_ONE);
    let has_csew_seg = pes_section.windows(CSEW_SEG.len()).any(|w| w == CSEW_SEG);

    let pec = &data[pec_offset..];
    if pec.len() < PEC_HEADER_LEN + 12 {
        return Err(PesError("PEC section is truncated".into()));
    }
    let pec_color_count = pec[48] as usize + 1;
    let block = &pec[PEC_HEADER_LEN..];
    if block.len() < 12 {
        return Err(PesError("PEC stitch block is truncated".into()));
    }
    // PEC stitch block: 2 (flags) + 3 (length) + 3 (marker) + 2 (width) + 2 (height)
    // + 2 (0x01E0) + 2 (0x01B0) = 16 bytes before the stitch stream.
    let width = read_u16(block, 8);
    let height = read_u16(block, 10);
    let body = &block[16..];
    let (stitch_count, color_changes, saw_end) = scan_pec_stitches(body);
    let thumb = 228 * (1 + pec_color_count);

    Ok(PesInfo {
        magic,
        version,
        file_size: data.len(),
        pec_offset,
        has_cemb_one,
        has_csew_seg,
        pec_color_count,
        pec_width_mm: width as f64 / 10.0,
        pec_height_mm: height as f64 / 10.0,
        pec_stitch_count: stitch_count,
        pec_color_changes: color_changes,
        has_end_marker: saw_end,
        thumbnail_bytes: thumb.min(body.len()),
    })
}

/// Count how many colour changes the PES CSewSeg section declares.
pub fn pes_section_color_log(data: &[u8]) -> Option<usize> {
    let pec_offset = u32::from_le_bytes([data[8], data[9], data[10], data[11]]) as usize;
    if pec_offset <= 12 || pec_offset > data.len() {
        return None;
    }
    let section = &data[12..pec_offset];
    let pos = section
        .windows(CSEW_SEG.len())
        .position(|w| w == CSEW_SEG)?;
    let mut i = pos + CSEW_SEG.len();
    let mut guard = 0usize;
    while i + 8 < section.len() && guard < 5_000_000 {
        guard += 1;
        let flag = read_u16(section, i);
        let _code = read_u16(section, i + 2);
        let count = read_u16(section, i + 4) as usize;
        i += 6 + count * 4;
        if i + 2 > section.len() {
            return None;
        }
        let next = read_u16(section, i);
        if next != 0x8003 {
            return Some(next as usize);
        }
        i += 2;
        let _ = flag;
    }
    None
}
