//! pet-embroidery: Hybrid PES build, pack, unpack, verify and audit CLI.

use std::path::PathBuf;
use std::process::ExitCode;

use pes_core::{Pattern, Stitch, Thread};

const USAGE: &str = "pet-embroidery <command> [options]

Commands:
  info <file.pes>                      Print PES structure information
  pack --pes <raw.pes> --svg <s.svg> -o <out.pes> [--mode trailer|gap]
                                       Wrap a standard PES with an editable SVG payload
  unpack <file.pes> [-o <out.svg>]     Extract the embedded editable SVG
  verify <file.pes>                    Check the hybrid payload and CRC
  audit <file.pes> [--hoop 130x180] [--json]
                                       Run Gate 1/2/3/5 audits
  build --svg <s.svg> -o <out.pes> [--mode trailer|gap] [--hoop 130x180]
                                       Wrap an existing SVG into a demo PES (uses a generated stitch pattern)
  demo -o <out.pes> [--mode trailer|gap]
                                       Generate a self-contained sample Hybrid PES
";

fn fail(message: impl AsRef<str>) -> ExitCode {
    eprintln!("error: {}", message.as_ref());
    ExitCode::from(1)
}

fn arg_value(args: &[String], flag: &str) -> Option<String> {
    args.iter()
        .position(|a| a == flag)
        .and_then(|i| args.get(i + 1))
        .cloned()
}

fn parse_hoop(text: &str) -> (f64, f64) {
    let mut parts = text.split('x');
    let w = parts
        .next()
        .and_then(|v| v.trim().parse::<f64>().ok())
        .unwrap_or(130.0);
    let h = parts
        .next()
        .and_then(|v| v.trim().parse::<f64>().ok())
        .unwrap_or(180.0);
    (w, h)
}

fn read(path: &PathBuf) -> Result<Vec<u8>, String> {
    std::fs::read(path).map_err(|e| format!("cannot read {}: {}", path.display(), e))
}

fn write(path: &PathBuf, data: &[u8]) -> Result<(), String> {
    std::fs::write(path, data).map_err(|e| format!("cannot write {}: {}", path.display(), e))
}

fn sample_pattern() -> Pattern {
    let mut pattern = Pattern::new("pet-embroidery");
    pattern
        .threads
        .push(Thread::new(0xE0, 0x8A, 0x3C, "orange"));
    pattern
        .threads
        .push(Thread::new(0x1B, 0x1B, 0x1B, "outline"));
    pattern.stitches.push(Stitch::stitch(0, 0));
    for i in 0..40 {
        let x = i * 8;
        pattern.stitches.push(Stitch::stitch(x, 40));
    }
    for i in 0..40 {
        let y = 40 + i * 8;
        pattern.stitches.push(Stitch::stitch(320, y));
    }
    pattern.stitches.push(Stitch::color_change(320, 360));
    pattern.stitches.push(Stitch::stitch(320, 360));
    for i in 0..40 {
        pattern.stitches.push(Stitch::stitch(320 - i * 8, 360));
    }
    pattern.stitches.push(Stitch::end(0, 360));
    pattern
}

fn sample_svg() -> String {
    let mut svg = String::from(
        "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"60mm\" height=\"60mm\" viewBox=\"0 0 60 60\">\n",
    );
    svg.push_str("  <path id=\"shape:fill:0.45:30:true\" d=\"M10 10 C 30 6, 50 10, 50 30 C 50 50, 30 54, 10 50 Z\" fill=\"#E08A3C\" stroke=\"none\"/>\n");
    svg.push_str("  <path id=\"shape:satin:2.5:0:false\" d=\"M14 14 C 30 10, 46 14, 46 30\" fill=\"none\" stroke=\"#1B1B1B\" stroke-width=\"2.5\"/>\n");
    svg.push_str("</svg>\n");
    svg
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() {
        print!("{}", USAGE);
        return ExitCode::SUCCESS;
    }
    let command = args[0].as_str();
    let rest = &args[1..];

    match command {
        "info" => {
            let Some(path) = rest.first() else {
                return fail("info needs a .pes path");
            };
            let path = PathBuf::from(path);
            let data = match read(&path) {
                Ok(d) => d,
                Err(e) => return fail(e),
            };
            match pes_core::parse_pes(&data) {
                Ok(info) => {
                    println!(
                        "{}",
                        serde_json::to_string_pretty(&info).unwrap_or_default()
                    );
                    ExitCode::SUCCESS
                }
                Err(err) => fail(err.to_string()),
            }
        }
        "pack" => {
            let (Some(pes), Some(svg)) = (arg_value(rest, "--pes"), arg_value(rest, "--svg"))
            else {
                return fail("pack needs --pes and --svg");
            };
            let Some(out) = arg_value(rest, "-o") else {
                return fail("pack needs -o <out.pes>");
            };
            let mode = arg_value(rest, "--mode")
                .as_deref()
                .and_then(hybrid::Mode::parse)
                .unwrap_or(hybrid::Mode::Trailer);
            let raw = match read(&PathBuf::from(&pes)) {
                Ok(d) => d,
                Err(e) => return fail(e),
            };
            let svg_text = match std::fs::read_to_string(&svg) {
                Ok(t) => t,
                Err(e) => return fail(format!("cannot read {}: {}", svg, e)),
            };
            match hybrid::pack(&raw, &svg_text, mode) {
                Ok(packed) => {
                    if let Err(e) = write(&PathBuf::from(&out), &packed) {
                        return fail(e);
                    }
                    println!(
                        "wrote {} ({} bytes, mode {})",
                        out,
                        packed.len(),
                        mode.as_str()
                    );
                    ExitCode::SUCCESS
                }
                Err(err) => fail(err.to_string()),
            }
        }
        "unpack" => {
            let Some(path) = rest.first() else {
                return fail("unpack needs a .pes path");
            };
            let data = match read(&PathBuf::from(path)) {
                Ok(d) => d,
                Err(e) => return fail(e),
            };
            match hybrid::unpack(&data) {
                None => fail("no hybrid payload in this file"),
                Some(Err(err)) => fail(err.to_string()),
                Some(Ok(payload)) => {
                    let target = arg_value(rest, "-o");
                    match target {
                        Some(out) => {
                            if let Err(e) = write(&PathBuf::from(&out), payload.svg.as_bytes()) {
                                return fail(e);
                            }
                            println!(
                                "wrote {} ({} bytes svg, mode {})",
                                out,
                                payload.svg.len(),
                                payload.mode.as_str()
                            );
                        }
                        None => println!("{}", payload.svg),
                    }
                    ExitCode::SUCCESS
                }
            }
        }
        "verify" => {
            let Some(path) = rest.first() else {
                return fail("verify needs a .pes path");
            };
            let data = match read(&PathBuf::from(path)) {
                Ok(d) => d,
                Err(e) => return fail(e),
            };
            let report = hybrid::verify(&data);
            println!(
                "{}",
                serde_json::to_string_pretty(&report).unwrap_or_default()
            );
            if report.crc_ok {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            }
        }
        "audit" => {
            let Some(path) = rest.first() else {
                return fail("audit needs a .pes path");
            };
            let hoop = arg_value(rest, "--hoop").unwrap_or_else(|| "130x180".to_string());
            let hoop_mm = parse_hoop(&hoop);
            let data = match read(&PathBuf::from(path)) {
                Ok(d) => d,
                Err(e) => return fail(e),
            };
            let report = audit::audit(&data, hoop_mm);
            if rest.iter().any(|a| a == "--json") {
                println!(
                    "{}",
                    serde_json::to_string_pretty(&report).unwrap_or_default()
                );
            } else {
                for gate in &report.gates {
                    let status = if gate.passed { "PASS" } else { "FAIL" };
                    println!("[{}] {} {}", status, gate.id, gate.name);
                    for err in &gate.errors {
                        println!("       error: {}", err);
                    }
                    for warn in &gate.warnings {
                        println!("       warn : {}", warn);
                    }
                }
                println!();
                println!("overall: {}", if report.passed { "PASS" } else { "FAIL" });
            }
            if report.passed {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            }
        }
        "build" | "demo" => {
            let mode = arg_value(rest, "--mode")
                .as_deref()
                .and_then(hybrid::Mode::parse)
                .unwrap_or(hybrid::Mode::Trailer);
            let Some(out) = arg_value(rest, "-o") else {
                return fail("build needs -o <out.pes>");
            };
            let hoop = arg_value(rest, "--hoop").unwrap_or_else(|| "130x180".to_string());
            let hoop_mm = parse_hoop(&hoop);
            let svg_text = match arg_value(rest, "--svg") {
                Some(path) => match std::fs::read_to_string(&path) {
                    Ok(t) => t,
                    Err(e) => return fail(format!("cannot read {}: {}", path, e)),
                },
                None => sample_svg(),
            };
            let mut pattern = match arg_value(rest, "--pattern-json") {
                Some(path) => match std::fs::read_to_string(&path) {
                    Ok(text) => match serde_json::from_str::<Pattern>(&text) {
                        Ok(parsed) => parsed,
                        Err(err) => return fail(format!("cannot parse {}: {}", path, err)),
                    },
                    Err(err) => return fail(format!("cannot read {}: {}", path, err)),
                },
                None => sample_pattern(),
            };
            pattern.sanitize(12.1);
            let raw = pes_core::write_pes_v1(&pattern);
            let packed = match hybrid::pack(&raw, &svg_text, mode) {
                Ok(p) => p,
                Err(err) => return fail(err.to_string()),
            };
            if let Err(e) = write(&PathBuf::from(&out), &packed) {
                return fail(e);
            }
            let report = audit::audit(&packed, hoop_mm);
            println!(
                "wrote {} ({} bytes, mode {}, audit {})",
                out,
                packed.len(),
                mode.as_str(),
                if report.passed { "PASS" } else { "FAIL" }
            );
            for gate in &report.gates {
                if !gate.passed {
                    for err in &gate.errors {
                        println!("  {} error: {}", gate.id, err);
                    }
                }
            }
            if report.passed {
                ExitCode::SUCCESS
            } else {
                ExitCode::from(1)
            }
        }
        "--help" | "-h" | "help" => {
            print!("{}", USAGE);
            ExitCode::SUCCESS
        }
        other => fail(format!("unknown command {}", other)),
    }
}
