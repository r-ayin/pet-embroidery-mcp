//! Gate 1..Gate 5 audits for Hybrid PES deliverables.

use pes_core::pec::PEC_HEADER_LEN;
use pes_core::{parse_pes, Command, Pattern};
use serde::Serialize;

#[derive(Debug, Clone, Serialize)]
pub struct Gate {
    pub id: String,
    pub name: String,
    pub passed: bool,
    pub errors: Vec<String>,
    pub warnings: Vec<String>,
    pub info: serde_json::Value,
}

#[derive(Debug, Clone, Serialize)]
pub struct Report {
    pub passed: bool,
    pub gates: Vec<Gate>,
}

fn gate(
    id: &str,
    name: &str,
    errors: Vec<String>,
    warnings: Vec<String>,
    info: serde_json::Value,
) -> Gate {
    Gate {
        id: id.into(),
        name: name.into(),
        passed: errors.is_empty(),
        errors,
        warnings,
        info,
    }
}

/// Decode the PEC stitch stream: returns (max step in 0.1mm, saw end marker, stitch count).
fn pec_step_stats(data: &[u8]) -> (i32, bool, usize) {
    let pec_offset = u32::from_le_bytes([data[8], data[9], data[10], data[11]]) as usize;
    if pec_offset + PEC_HEADER_LEN + 16 > data.len() {
        return (0, false, 0);
    }
    let body = &data[pec_offset + PEC_HEADER_LEN + 16..];
    let mut i = 0usize;
    let mut max_step = 0i32;
    let mut count = 0usize;
    let mut saw_end = false;
    let mut pending: Option<i32> = None;
    while i < body.len() {
        let b = body[i];
        if b == 0xFF {
            saw_end = true;
            break;
        }
        if b == 0xFE && i + 1 < body.len() && body[i + 1] == 0xB0 {
            i += 3;
            pending = None;
            continue;
        }
        let value: i32;
        if b & 0x80 != 0 {
            if i + 1 >= body.len() {
                break;
            }
            let raw = (((b as i32) << 8) | body[i + 1] as i32) & 0x0FFF;
            value = if raw > 2047 { raw - 4096 } else { raw };
            i += 2;
        } else {
            value = if b > 63 { b as i32 - 128 } else { b as i32 };
            i += 1;
        }
        match pending {
            None => pending = Some(value),
            Some(dx) => {
                let step = dx.abs().max(value.abs());
                if step > max_step {
                    max_step = step;
                }
                count += 1;
                pending = None;
            }
        }
    }
    (max_step, saw_end, count)
}

fn gate1(data: &[u8], hoop_mm: (f64, f64)) -> Gate {
    let mut errors = Vec::new();
    let mut warnings = Vec::new();
    let info = match parse_pes(data) {
        Ok(info) => info,
        Err(err) => {
            return gate(
                "gate1",
                "PES / PE-Design binary compliance",
                vec![err.to_string()],
                warnings,
                serde_json::json!({}),
            )
        }
    };
    if info.magic != "#PES0001" {
        errors.push(format!(
            "header must be #PES0001 for maximum PE-Design compatibility, got {}",
            info.magic
        ));
    }
    if info.pec_offset <= 12 || info.pec_offset >= data.len() {
        errors.push(format!(
            "pec_offset {} out of range (file size {})",
            info.pec_offset,
            data.len()
        ));
    }
    if !info.has_cemb_one {
        errors.push("missing CEmbOne block (truncated PES will fail in Brother PE-Design)".into());
    }
    if !info.has_csew_seg {
        errors.push("missing CSewSeg block (truncated PES will fail in Brother PE-Design)".into());
    }
    if info.pec_color_count == 0 || info.pec_color_count > 64 {
        errors.push(format!(
            "PEC colour count {} outside 1..=64",
            info.pec_color_count
        ));
    }
    if !info.has_end_marker {
        errors.push("missing 0xFF end-of-stitch marker in the PEC section".into());
    }
    let (max_step, _, count) = pec_step_stats(data);
    if max_step > 121 {
        errors.push(format!(
            "single stitch step of {:.1} mm exceeds the 12.1 mm limit",
            max_step as f64 / 10.0
        ));
    }
    if count == 0 {
        errors.push("PEC section contains no stitches".into());
    }
    if info.pec_width_mm > hoop_mm.0 || info.pec_height_mm > hoop_mm.1 {
        errors.push(format!(
            "design {:.1}x{:.1} mm exceeds the target hoop {:.1}x{:.1} mm",
            info.pec_width_mm, info.pec_height_mm, hoop_mm.0, hoop_mm.1
        ));
    }
    if info.version != 1 {
        warnings.push(format!(
            "PES version {} detected; v1 is the compatibility baseline",
            info.version
        ));
    }
    gate(
        "gate1",
        "PES / PE-Design binary compliance",
        errors,
        warnings,
        serde_json::to_value(&info).unwrap_or(serde_json::json!({})),
    )
}

fn gate2(svg: &str) -> Gate {
    let mut errors = Vec::new();
    let mut warnings = Vec::new();
    if !svg.contains("<svg") {
        errors.push("embedded payload is not an SVG document".into());
    }
    let has_mm = svg.contains("width=\"") && svg.contains("mm\"");
    if !has_mm {
        errors.push("SVG root width/height must use physical mm units".into());
    }
    if !svg.contains("viewBox=") {
        errors.push("SVG root is missing a viewBox attribute".into());
    }
    let path_count = svg.matches("<path").count();
    if path_count == 0 {
        errors.push("SVG contains zero <path> elements".into());
    }
    if path_count > 400 {
        warnings.push(format!(
            "excessive path count ({}): possible unsimplified mask",
            path_count
        ));
    }
    let mut dead_stitch = 0usize;
    for chunk in svg.split("<path").skip(1) {
        let body = chunk.split('>').next().unwrap_or("");
        let l_count = body.matches('L').count();
        if l_count > 400 && !body.contains('C') && !body.contains('Q') {
            dead_stitch += 1;
        }
    }
    if dead_stitch > 0 {
        errors.push(format!(
            "{} path(s) look like dead-stitch polylines",
            dead_stitch
        ));
    }
    if !svg.contains("fill=\"") && !svg.contains("stroke=\"") {
        errors.push("no fill or stroke presentation attributes found".into());
    }
    gate(
        "gate2",
        "ZigZag native SVG editability",
        errors,
        warnings,
        serde_json::json!({ "path_count": path_count, "dead_stitch_paths": dead_stitch, "svg_len": svg.len() }),
    )
}

fn gate3(data: &[u8]) -> Gate {
    let mut errors = Vec::new();
    let warnings = Vec::new();
    let mut info = serde_json::json!({});
    match hybrid::unpack(data) {
        None => errors.push("no ZZSVG001 payload found in the container".into()),
        Some(Err(err)) => errors.push(err.to_string()),
        Some(Ok(payload)) => {
            info = serde_json::json!({
                "mode": payload.mode.as_str(),
                "payload_len": payload.compressed_len,
                "crc32": format!("{:#010x}", payload.crc32),
                "svg_len": payload.svg.len(),
            });
            if !payload.svg.contains("<svg") {
                errors.push("decoded payload is not SVG".into());
            }
        }
    }
    gate(
        "gate3",
        "Hybrid PES packaging and consistency",
        errors,
        warnings,
        info,
    )
}

fn gate5(data: &[u8]) -> Gate {
    let mut errors = Vec::new();
    let mut warnings = Vec::new();
    // Truncated / corrupted inputs must degrade, never panic.
    let probes: Vec<(&str, Vec<u8>)> = vec![
        ("empty", Vec::new()),
        ("header only", data.iter().take(12).cloned().collect()),
        (
            "truncated half",
            data.iter().take(data.len() / 2).cloned().collect(),
        ),
        ("bad magic", {
            let mut copy = data.to_vec();
            if copy.len() > 8 {
                copy[0] = b'X';
            }
            copy
        }),
        ("corrupt trailer", {
            let mut copy = data.to_vec();
            if copy.len() > 1 {
                let last = copy.len() - 1;
                copy[last] ^= 0xFF;
            }
            copy
        }),
    ];
    for (label, probe) in probes {
        let parsed = std::panic::catch_unwind(|| parse_pes(&probe).is_ok());
        match parsed {
            Ok(_) => {}
            Err(_) => errors.push(format!("panic while parsing the {} probe", label)),
        }
        let unpacked = std::panic::catch_unwind(|| hybrid::unpack(&probe).is_none() || true);
        if unpacked.is_err() {
            errors.push(format!("panic while unpacking the {} probe", label));
        }
    }
    if hybrid::unpack(data).is_none() {
        warnings.push("no payload: plain PES input still parses in Manual mode".into());
    }
    gate(
        "gate5",
        "Adversarial boundary and fault tolerance",
        errors,
        warnings,
        serde_json::json!({ "probes": 5 }),
    )
}

/// Full audit. The SVG gate only runs when a payload is present.
pub fn audit(data: &[u8], hoop_mm: (f64, f64)) -> Report {
    let mut gates = vec![gate1(data, hoop_mm)];
    let payload = hybrid::unpack(data);
    match &payload {
        Some(Ok(p)) => gates.push(gate2(&p.svg)),
        _ => gates.push(gate(
            "gate2",
            "ZigZag native SVG editability",
            vec!["no embedded SVG payload to audit".into()],
            Vec::new(),
            serde_json::json!({}),
        )),
    }
    gates.push(gate3(data));
    gates.push(gate5(data));
    let passed = gates.iter().all(|g| g.passed);
    Report { passed, gates }
}

/// Convert a pattern to a PES file and audit it in one step.
pub fn build_and_audit(
    pattern: &Pattern,
    svg: &str,
    mode: hybrid::Mode,
    hoop_mm: (f64, f64),
) -> (Vec<u8>, Report) {
    let raw = pes_core::write_pes_v1(pattern);
    let packed = hybrid::pack(&raw, svg, mode).unwrap_or(raw);
    let report = audit(&packed, hoop_mm);
    (packed, report)
}

/// Convenience: does this pattern look sane for machine output?
pub fn pattern_summary(pattern: &Pattern) -> serde_json::Value {
    let (w, h) = pattern.size_mm();
    serde_json::json!({
        "stitches": pattern.stitch_count(),
        "color_changes": pattern.color_change_count(),
        "colors": pattern.threads.len(),
        "width_mm": w,
        "height_mm": h,
        "jumps": pattern.stitches.iter().filter(|s| s.command == Command::Jump).count(),
    })
}
