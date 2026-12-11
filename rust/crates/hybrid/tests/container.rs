use hybrid::{pack, unpack, verify, Mode, FOOTER_LEN, MAGIC};
use pes_core::{write_pes_v1, Pattern, Stitch, Thread};

fn base_pes() -> Vec<u8> {
    let mut p = Pattern::new("hybrid");
    p.threads.push(Thread::new(10, 20, 30, "a"));
    p.stitches.push(Stitch::stitch(0, 0));
    p.stitches.push(Stitch::stitch(100, 100));
    p.stitches.push(Stitch::end(100, 100));
    write_pes_v1(&p)
}

const SVG: &str = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"10mm\" height=\"10mm\" viewBox=\"0 0 10 10\"><path d=\"M0 0 Z\" fill=\"#000\"/></svg>";

#[test]
fn trailer_round_trip() {
    let raw = base_pes();
    let packed = pack(&raw, SVG, Mode::Trailer).unwrap();
    assert_eq!(
        &packed[..8],
        &raw[..8],
        "the PES header must stay untouched"
    );
    assert_eq!(&packed[packed.len() - 8..], MAGIC);
    let payload = unpack(&packed).unwrap().unwrap();
    assert_eq!(payload.svg, SVG);
    assert_eq!(payload.mode, Mode::Trailer);
    assert!(verify(&packed).crc_ok);
}

#[test]
fn gap_round_trip_keeps_pec_offset_valid() {
    let raw = base_pes();
    let packed = pack(&raw, SVG, Mode::Gap).unwrap();
    let offset = u32::from_le_bytes([packed[8], packed[9], packed[10], packed[11]]) as usize;
    assert_eq!(&packed[offset - FOOTER_LEN + 8..offset], MAGIC);
    let info =
        pes_core::parse_pes(&packed).expect("PEC still reachable through the patched offset");
    assert!(info.pec_stitch_count >= 2);
    let payload = unpack(&packed).unwrap().unwrap();
    assert_eq!(payload.svg, SVG);
    assert_eq!(payload.mode, Mode::Gap);
}

#[test]
fn plain_pes_has_no_payload() {
    let raw = base_pes();
    assert!(
        unpack(&raw).is_none(),
        "plain PES must not be misread as hybrid"
    );
    let report = verify(&raw);
    assert!(!report.has_payload);
    assert!(!report.crc_ok);
}

#[test]
fn corruption_is_detected() {
    let raw = base_pes();
    let mut packed = pack(&raw, SVG, Mode::Trailer).unwrap();
    let last = packed.len() - 1;
    packed[last] ^= 0xFF;
    let report = verify(&packed);
    assert!(!report.crc_ok, "a corrupted footer must fail verification");
}

#[test]
fn oversized_payload_is_rejected() {
    // Use high-entropy CJK text: plain ASCII text compresses far below the limit.
    let raw = base_pes();
    let mut state: u64 = 0x2545F4914F6CDD1D;
    let mut huge = String::new();
    for _ in 0..9_000_000 {
        state ^= state << 13;
        state ^= state >> 7;
        state ^= state << 17;
        let code = 0x4E00 + (state % 20_000) as u32;
        huge.push(char::from_u32(code).unwrap_or('x'));
    }
    let result = pack(&raw, &huge, Mode::Trailer);
    assert!(
        result.is_err(),
        "payload above the 10 MB compressed limit must be rejected"
    );
}

#[test]
fn plain_pes_still_passes_structural_parse() {
    let raw = base_pes();
    let info = pes_core::parse_pes(&raw).unwrap();
    assert!(info.has_cemb_one && info.has_csew_seg);
}
