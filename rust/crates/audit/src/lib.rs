//! Gate 1..Gate 5 audits for Hybrid PES deliverables.
//!
//! Gate 1: PES / PE-Design binary compliance
//! Gate 2: ZigZag / Inkscape native SVG editability
//! Gate 3: Hybrid PES container packaging and CRC consistency
//! (Gate 4 is the rendered visual audit in tools/hybrid-pipeline/visual_audit.py)
//! Gate 5: Adversarial boundary and fault tolerance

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
    let mut pending: Option<(i32, bool)> = None;
    let mut max_move = 0i32;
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
        // Long form carries a JUMP (0x10) or TRIM (0x20) flag: a frame move, not a stitch.
        let is_move = b & 0x80 != 0 && (b & 0x30) != 0;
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
            None => pending = Some((value, is_move)),
            Some((dx, dx_move)) => {
                let step = dx.abs().max(value.abs());
                if dx_move || is_move {
                    // A jump only has to be a move the frame can make in one go.
                    if step > max_move {
                        max_move = step;
                    }
                } else if step > max_step {
                    max_step = step;
                }
                count += 1;
                pending = None;
            }
        }
    }
    let _ = max_move;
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
    // v1 and v6 are both fully readable by PE-DESIGN NEXT. v6 is the shipping
    // format because only a v6 object enables the stitch-level editing commands
    // (split / divide by colour / convert to block); v1 stays accepted so older
    // files and third-party writers keep passing.
    if !matches!(info.magic.as_str(), "#PES0001" | "#PES0060" | "#PES0090") {
        errors.push(format!(
            "unexpected PES header {} (expected #PES0001, #PES0060 or #PES0090)",
            info.magic
        ));
    } else if info.magic == "#PES0001" {
        warnings.push("v1 header: PE-Design opens it but keeps stitch editing disabled".into());
    }
    if info.pec_offset <= 12 || info.pec_offset >= data.len() {
        errors.push(format!(
            "pec_offset {} out of range (file size {})",
            info.pec_offset,
            data.len()
        ));
    }
    // #PES0090 (PES v9) 的原生对象容器允许没有 CEmbOne/CSewSeg：
    // 官方 PE-DESIGN NEXT 42 个 v9 样本里 24 个没有这对记录，旧闸门会把它们全判 FAIL。
    // 但 CSewSeg 必须与 CEmbOne 成对（官方 35/35 含 CSewSeg 的文件都紧跟 CEmbOne）。
    if info.magic != "#PES0090" {
        if !info.has_cemb_one {
            errors.push(
                "missing CEmbOne block (truncated PES will fail in Brother PE-Design)".into(),
            );
        }
        if !info.has_csew_seg {
            errors.push(
                "missing CSewSeg block (truncated PES will fail in Brother PE-Design)".into(),
            );
        }
    } else if info.has_csew_seg && !info.has_cemb_one {
        errors.push("CSewSeg present without CEmbOne (v9 stitch container must be paired)".into());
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
    if !matches!(info.version, 1 | 60 | 90) {
        warnings.push(format!(
            "PES version {} detected; only #PES0001 (1), #PES0060 (60) and #PES0090 (90) were verified against PE-DESIGN NEXT",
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
    let mm = format!("mm{}", '"');
    if !svg.contains("width=") || !svg.contains(&mm) {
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
    // A dead-stitch import is a stroke-only polyline drawn along the needle path.
    // Filled regions are real shapes however polygonal, so they only get a warning.
    // Support both SVG presentation attributes (fill="...") and CSS inline styles (style="fill:...").
    let mut dead_stitch = 0usize;
    let mut heavy = 0usize;
    let mut with_params = 0usize;
    let none_fill_attr = format!("fill={}none{}", '"', '"');
    let none_stroke_attr = format!("stroke={}none{}", '"', '"');
    for chunk in svg.split("<path").skip(1) {
        let tag = chunk.split('>').next().unwrap_or("");
        let has_fill_attr = tag.contains("fill=") && !tag.contains(&none_fill_attr);
        let has_fill_css =
            tag.contains("fill:") && !tag.contains("fill:none") && !tag.contains("fill: none");
        let filled = has_fill_attr || has_fill_css;
        let has_stroke_attr = tag.contains("stroke=") && !tag.contains(&none_stroke_attr);
        let has_stroke_css = tag.contains("stroke:")
            && !tag.contains("stroke:none")
            && !tag.contains("stroke: none");
        let l_count = tag.matches('L').count();
        if filled
            || has_stroke_attr
            || has_stroke_css
            || tag.contains("fill=")
            || tag.contains("stroke=")
        {
            with_params += 1;
        }
        if !filled && l_count > 300 && !tag.contains('C') && !tag.contains('Q') {
            dead_stitch += 1;
        } else if l_count > 3000 {
            heavy += 1;
        }
    }
    if dead_stitch > 0 {
        errors.push(format!(
            "{} stroke-only polyline(s) look like a dead-stitch import",
            dead_stitch
        ));
    }
    if with_params == 0 {
        errors.push("no path carries a fill or stroke".into());
    }
    if heavy > 0 {
        warnings.push(format!(
            "{} path(s) carry over 3000 points; simplify before saving",
            heavy
        ));
    }
    gate(
        "gate2",
        "ZigZag native SVG editability",
        errors,
        warnings,
        serde_json::json!({
            "path_count": path_count,
            "dead_stitch_paths": dead_stitch,
            "heavy_paths": heavy,
            "svg_len": svg.len()
        }),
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
