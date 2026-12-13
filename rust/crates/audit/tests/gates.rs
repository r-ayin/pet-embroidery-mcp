use audit::audit;
use hybrid::{pack, Mode};
use pes_core::{write_pes_v1, Pattern, Stitch, Thread};

const GOOD_SVG: &str = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"60mm\" height=\"60mm\" viewBox=\"0 0 60 60\"><path id=\"a:fill\" d=\"M0 0 C 10 0 10 10 0 10 Z\" fill=\"#123456\" stroke=\"none\"/></svg>";

fn pattern() -> Pattern {
    let mut p = Pattern::new("gate");
    p.threads.push(Thread::new(1, 2, 3, "a"));
    p.stitches.push(Stitch::stitch(0, 0));
    for i in 1..10 {
        p.stitches.push(Stitch::stitch(i * 10, 0));
    }
    p.stitches.push(Stitch::end(90, 0));
    p
}

#[test]
fn healthy_hybrid_passes_every_gate() {
    let raw = write_pes_v1(&pattern());
    let packed = pack(&raw, GOOD_SVG, Mode::Trailer).unwrap();
    let report = audit(&packed, (130.0, 180.0));
    assert!(report.passed, "{:?}", report.gates);
    assert_eq!(report.gates.len(), 4);
}

#[test]
fn truncated_pes_fails_gate1() {
    let raw = write_pes_v1(&pattern());
    let packed = pack(&raw, GOOD_SVG, Mode::Trailer).unwrap();
    let broken = &packed[..packed.len() / 2];
    let report = audit(broken, (130.0, 180.0));
    assert!(!report.passed);
}

#[test]
fn plain_svg_payload_fails_gate2() {
    let raw = write_pes_v1(&pattern());
    let packed = pack(&raw, "<svg></svg>", Mode::Trailer).unwrap();
    let report = audit(&packed, (130.0, 180.0));
    let gate2 = report.gates.iter().find(|g| g.id == "gate2").unwrap();
    assert!(!gate2.passed);
}

#[test]
fn oversized_design_fails_gate1() {
    let mut p = Pattern::new("big");
    p.threads.push(Thread::new(0, 0, 0, "a"));
    p.stitches.push(Stitch::stitch(0, 0));
    p.stitches.push(Stitch::stitch(5000, 0));
    p.stitches.push(Stitch::end(5000, 0));
    let raw = write_pes_v1(&p);
    let packed = pack(&raw, GOOD_SVG, Mode::Trailer).unwrap();
    let report = audit(&packed, (130.0, 180.0));
    let gate1 = report.gates.iter().find(|g| g.id == "gate1").unwrap();
    assert!(!gate1.passed);
}

#[test]
fn v6_magic_emits_no_version_warning() {
    let mut raw = write_pes_v1(&pattern());
    raw[0..8].copy_from_slice(b"#PES0060");
    let packed = pack(&raw, GOOD_SVG, Mode::Trailer).unwrap();
    let report = audit(&packed, (130.0, 180.0));
    let gate1 = report.gates.iter().find(|g| g.id == "gate1").unwrap();
    assert!(gate1.passed, "{:?}", gate1.errors);
    assert!(
        gate1.warnings.is_empty(),
        "unexpected v6 warnings: {:?}",
        gate1.warnings
    );
}

#[test]
fn inkscape_css_style_svg_passes_gate2() {
    let inkscape_svg = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"60mm\" height=\"60mm\" viewBox=\"0 0 60 60\"><g id=\"layer_1\"><path id=\"r1\" style=\"fill:#E08A3C;fill-rule:evenodd;stroke:none\" d=\"M 0,0 L 10,0 L 10,10 Z\"/></g></svg>";
    let raw = write_pes_v1(&pattern());
    let packed = pack(&raw, inkscape_svg, Mode::Trailer).unwrap();
    let report = audit(&packed, (130.0, 180.0));
    let gate2 = report.gates.iter().find(|g| g.id == "gate2").unwrap();
    assert!(gate2.passed, "{:?}", gate2.errors);
}
