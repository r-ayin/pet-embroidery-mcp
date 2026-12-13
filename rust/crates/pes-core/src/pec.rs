//! PEC section encoder: 512 byte header, stitch block, 48x38 thumbnails.

use crate::model::{Command, Pattern};
use crate::palette::{PEC_PALETTE, THUMB_TEMPLATE};

pub const PEC_HEADER_LEN: usize = 512;
pub const PEC_ICON_WIDTH: usize = 48;
pub const PEC_ICON_HEIGHT: usize = 38;
pub const PEC_ICON_BYTES: usize = 6 * 38;

const JUMP_CODE: u16 = 0b0001_0000;
const TRIM_CODE: u16 = 0b0010_0000;

/// Nearest Brother PEC palette index (1-based) for a colour.
pub fn pec_color_index(rgb: (u8, u8, u8)) -> u8 {
    let (r, g, b) = (rgb.0 as i32, rgb.1 as i32, rgb.2 as i32);
    let mut best = 0usize;
    let mut best_d = i32::MAX;
    for (i, (pr, pg, pb)) in PEC_PALETTE.iter().enumerate() {
        let dr = r - *pr as i32;
        let dg = g - *pg as i32;
        let db = b - *pb as i32;
        let d = dr * dr + dg * dg + db * db;
        if d < best_d {
            best_d = d;
            best = i;
        }
    }
    (best + 1) as u8
}

fn write_value(out: &mut Vec<u8>, value: i32, long: bool, flag: u16) {
    if !long && (-64..=63).contains(&value) {
        out.push((value & 0x7F) as u8);
    } else {
        let v = ((value & 0x0FFF) as u16) | 0x8000 | (flag << 8);
        out.push((v >> 8) as u8);
        out.push((v & 0xFF) as u8);
    }
}

fn write_stitch(out: &mut Vec<u8>, dx: i32, dy: i32) {
    write_value(out, dx, false, 0);
    write_value(out, dy, false, 0);
}

fn write_jump(out: &mut Vec<u8>, dx: i32, dy: i32) {
    write_value(out, dx, true, JUMP_CODE);
    write_value(out, dy, true, JUMP_CODE);
}

fn write_trimjump(out: &mut Vec<u8>, dx: i32, dy: i32) {
    write_value(out, dx, true, TRIM_CODE);
    write_value(out, dy, true, TRIM_CODE);
}

fn encode_stitches(pattern: &Pattern, out: &mut Vec<u8>) {
    let mut color_two = true;
    let mut jumping = true;
    let mut init = true;
    let mut xx = 0i32;
    let mut yy = 0i32;
    let mut terminated = false;
    for stitch in &pattern.stitches {
        let dx = stitch.x - xx;
        let dy = stitch.y - yy;
        xx += dx;
        yy += dy;
        match stitch.command {
            Command::Stitch => {
                if jumping {
                    if dx != 0 || dy != 0 {
                        write_stitch(out, 0, 0);
                    }
                    jumping = false;
                }
                write_stitch(out, dx, dy);
            }
            Command::Jump => {
                jumping = true;
                if init {
                    write_jump(out, dx, dy);
                } else {
                    write_trimjump(out, dx, dy);
                }
            }
            Command::ColorChange => {
                if jumping {
                    write_stitch(out, 0, 0);
                    jumping = false;
                }
                out.push(0xFE);
                out.push(0xB0);
                out.push(if color_two { 0x02 } else { 0x01 });
                color_two = !color_two;
            }
            Command::End => {
                out.push(0xFF);
                terminated = true;
                break;
            }
        }
        init = false;
    }
    // An empty or unterminated design still needs the 0xFF end marker, otherwise
    // machines and PE-Design reject the PEC block.
    if !terminated {
        out.push(0xFF);
    }
}

fn set_pixel(buf: &mut [u8], x: i32, y: i32) {
    if x < 0 || y < 0 || x >= PEC_ICON_WIDTH as i32 || y >= PEC_ICON_HEIGHT as i32 {
        return;
    }
    let index = y as usize * 6 + (x as usize) / 8;
    if index < buf.len() {
        buf[index] |= 0x80 >> ((x as usize) % 8);
    }
}

fn draw_line(buf: &mut [u8], x0: i32, y0: i32, x1: i32, y1: i32) {
    let (mut x0, mut y0) = (x0, y0);
    let dx = (x1 - x0).abs();
    let sx = if x0 < x1 { 1 } else { -1 };
    let dy = -(y1 - y0).abs();
    let sy = if y0 < y1 { 1 } else { -1 };
    let mut err = dx + dy;
    loop {
        set_pixel(buf, x0, y0);
        if x0 == x1 && y0 == y1 {
            break;
        }
        let e2 = 2 * err;
        if e2 >= dy {
            err += dy;
            x0 += sx;
        }
        if e2 <= dx {
            err += dx;
            y0 += sy;
        }
    }
}

fn draw_thumbnail(buf: &mut [u8], bounds: (i32, i32, i32, i32), points: &[(i32, i32)]) {
    if points.len() < 2 {
        return;
    }
    let (l, t, r, b) = bounds;
    let w = (r - l).max(1) as f64;
    let h = (b - t).max(1) as f64;
    let sx = (PEC_ICON_WIDTH as f64 - 8.0) / w;
    let sy = (PEC_ICON_HEIGHT as f64 - 6.0) / h;
    let map = |p: &(i32, i32)| -> (i32, i32) {
        (
            4 + (((p.0 - l) as f64) * sx).round() as i32,
            3 + (((p.1 - t) as f64) * sy).round() as i32,
        )
    };
    let mut prev = map(&points[0]);
    for p in &points[1..] {
        let cur = map(p);
        draw_line(buf, prev.0, prev.1, cur.0, cur.1);
        prev = cur;
    }
}

fn blank_thumbnail() -> Vec<u8> {
    THUMB_TEMPLATE.to_vec()
}

/// Split stitches into colour blocks at every colour change.
pub fn color_blocks(pattern: &Pattern) -> Vec<Vec<(i32, i32)>> {
    let mut blocks: Vec<Vec<(i32, i32)>> = Vec::new();
    let mut current: Vec<(i32, i32)> = Vec::new();
    for s in &pattern.stitches {
        match s.command {
            Command::ColorChange | Command::End => {
                if !current.is_empty() {
                    blocks.push(std::mem::take(&mut current));
                }
            }
            Command::Stitch | Command::Jump => current.push((s.x, s.y)),
        }
    }
    if !current.is_empty() {
        blocks.push(current);
    }
    blocks
}

/// Encode the PEC section exactly as Brother machines expect it.
pub fn encode_pec(pattern: &Pattern) -> Vec<u8> {
    let mut out: Vec<u8> = Vec::with_capacity(8192);
    let count = pattern.threads.len().min(256);

    // ---- 512 byte header -------------------------------------------------
    out.extend_from_slice(b"LA:");
    let mut name_field = [b' '; 16];
    for (i, byte) in pattern.name.as_bytes().iter().take(8).enumerate() {
        name_field[i] = *byte;
    }
    out.extend_from_slice(&name_field);
    out.push(b'\r');
    out.extend_from_slice(&[0x20u8; 12]);
    out.extend_from_slice(&[0xFF, 0x00]);
    out.push(6);
    out.push(PEC_ICON_HEIGHT as u8);

    if count == 0 {
        out.extend_from_slice(&[
            0x20, 0x20, 0x20, 0x20, 0x64, 0x20, 0x00, 0x20, 0x00, 0x20, 0x20, 0x20, 0xFF,
        ]);
        out.extend(std::iter::repeat_n(0x20u8, 463));
    } else {
        out.extend_from_slice(&[0x20u8; 12]);
        out.push((count - 1) as u8);
        for thread in pattern.threads.iter().take(count) {
            out.push(pec_color_index(thread.rgb));
        }
        out.extend(std::iter::repeat_n(0x20u8, 463usize.saturating_sub(count)));
    }

    // ---- stitch block ----------------------------------------------------
    let block_start = out.len();
    out.extend_from_slice(&[0x00, 0x00]);
    out.extend_from_slice(&[0x00, 0x00, 0x00]);
    out.extend_from_slice(&[0x31, 0xFF, 0xF0]);
    let (width, height) = match pattern.bounds() {
        Some((l, t, r, b)) => ((r - l).max(0), (b - t).max(0)),
        None => (0, 0),
    };
    out.extend_from_slice(&(width as u16).to_le_bytes());
    out.extend_from_slice(&(height as u16).to_le_bytes());
    out.extend_from_slice(&0x01E0u16.to_le_bytes());
    out.extend_from_slice(&0x01B0u16.to_le_bytes());
    encode_stitches(pattern, &mut out);
    let block_len = (out.len() - block_start) as u32;
    out[block_start + 2] = (block_len & 0xFF) as u8;
    out[block_start + 3] = ((block_len >> 8) & 0xFF) as u8;
    out[block_start + 4] = ((block_len >> 16) & 0xFF) as u8;

    // ---- thumbnails ------------------------------------------------------
    let bounds = pattern.bounds().unwrap_or((0, 0, 1, 1));
    let blocks = color_blocks(pattern);
    let mut overview = blank_thumbnail();
    for block in &blocks {
        draw_thumbnail(&mut overview, bounds, block);
    }
    out.extend_from_slice(&overview);
    // Emit one per-colour thumbnail matching the header colour count so PE-Design
    // never sees truncated thumbnail bytes when a thread has zero stitches.
    let thumb_count = if count > 0 { count } else { blocks.len() };
    for idx in 0..thumb_count {
        let mut buf = blank_thumbnail();
        if let Some(block) = blocks.get(idx) {
            draw_thumbnail(&mut buf, bounds, block);
        }
        out.extend_from_slice(&buf);
    }

    out
}
