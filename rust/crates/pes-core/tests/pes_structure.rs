use pes_core::{parse_pes, write_pes_v1, Command, Pattern, Stitch, Thread};

fn sample() -> Pattern {
    let mut p = Pattern::new("unit-test");
    p.threads.push(Thread::new(0xE0, 0x8A, 0x3C, "orange"));
    p.threads.push(Thread::new(0x1B, 0x1B, 0x1B, "black"));
    p.stitches.push(Stitch::stitch(0, 0));
    for i in 1..20 {
        p.stitches.push(Stitch::stitch(i * 10, 0));
    }
    p.stitches.push(Stitch::color_change(190, 0));
    p.stitches.push(Stitch::stitch(190, 0));
    for i in 1..20 {
        p.stitches.push(Stitch::stitch(190, i * 10));
    }
    p.stitches.push(Stitch::end(190, 190));
    p
}

#[test]
fn writes_full_non_truncated_pes_v1() {
    let pattern = sample();
    let bytes = write_pes_v1(&pattern);
    assert_eq!(&bytes[0..8], b"#PES0001", "must lock the v1 signature");

    let info = parse_pes(&bytes).expect("parser accepts our own output");
    assert!(info.has_cemb_one, "CEmbOne block is required by PE-Design");
    assert!(info.has_csew_seg, "CSewSeg block is required by PE-Design");
    assert!(info.has_end_marker);
    assert_eq!(info.pec_color_count, 2);
    assert_eq!(info.pec_color_changes, 1);
    assert_eq!(info.pec_width_mm, 19.0);
    assert_eq!(info.pec_height_mm, 19.0);
    assert!(info.pec_stitch_count >= 38);
    assert!(info.pec_offset > 12 && info.pec_offset < bytes.len());
}

#[test]
fn empty_pattern_still_writes_a_valid_container() {
    let pattern = Pattern::new("empty");
    let bytes = write_pes_v1(&pattern);
    assert_eq!(&bytes[0..8], b"#PES0001");
    let info = parse_pes(&bytes).expect("empty design parses");
    assert_eq!(info.pec_stitch_count, 0);
    assert!(info.has_end_marker);
}

#[test]
fn sanitize_splits_long_jumps() {
    let mut p = Pattern::new("jumps");
    p.threads.push(Thread::new(0, 0, 0, "black"));
    p.stitches.push(Stitch::stitch(0, 0));
    p.stitches.push(Stitch::jump(1000, 0));
    p.stitches.push(Stitch::stitch(1000, 0));
    p.sanitize(12.1);
    let jumps = p
        .stitches
        .iter()
        .filter(|s| s.command == Command::Jump)
        .count();
    assert!(
        jumps > 1,
        "a 100 mm jump must be split into <= 12.1 mm steps"
    );
    let mut prev = (0, 0);
    for s in p.stitches.iter().filter(|s| s.command == Command::Jump) {
        assert!((s.x - prev.0).abs() <= 121);
        prev = (s.x, s.y);
    }
}

#[test]
fn splits_the_first_step_from_the_machine_origin() {
    let mut p = Pattern::new("head");
    p.threads.push(Thread::new(0, 0, 0, "black"));
    // Real designs start with a long jump away from the origin.
    p.stitches.push(Stitch::jump(141, 871));
    p.stitches.push(Stitch::stitch(141, 871));
    p.stitches.push(Stitch::end(141, 871));
    p.sanitize(12.1);

    let mut prev = (0i32, 0i32);
    for s in &p.stitches {
        let step = (s.x - prev.0).abs().max((s.y - prev.1).abs());
        assert!(
            step <= 121,
            "step of {step} tenths-of-mm is above the limit"
        );
        prev = (s.x, s.y);
    }
}

#[test]
fn thumbnails_match_thread_count_even_with_unused_thread() {
    let mut p = Pattern::new("unused");
    p.threads.push(Thread::new(0xE0, 0x8A, 0x3C, "orange"));
    p.threads
        .push(Thread::new(0x1B, 0x1B, 0x1B, "unused-black"));
    p.stitches.push(Stitch::stitch(0, 0));
    p.stitches.push(Stitch::stitch(50, 0));
    p.stitches.push(Stitch::end(50, 0));
    let bytes = write_pes_v1(&p);
    let info = parse_pes(&bytes).expect("parses cleanly");
    assert_eq!(info.pec_color_count, 2);
    // Overview + 2 per-colour thumbnails = 3 * 228 = 684 bytes.
    assert!(
        info.thumbnail_bytes >= (1 + info.pec_color_count) * 228,
        "thumbnail_bytes={} < {}",
        info.thumbnail_bytes,
        (1 + info.pec_color_count) * 228
    );
}

#[test]
fn axis_aligned_stitch_after_jump_emits_anchor_stitch() {
    let mut p = Pattern::new("axis");
    p.threads.push(Thread::new(0, 0, 0, "black"));
    p.stitches.push(Stitch::jump(40, 0));
    p.stitches.push(Stitch::stitch(80, 0));
    p.stitches.push(Stitch::end(80, 0));
    let bytes = write_pes_v1(&p);
    let info = parse_pes(&bytes).expect("parses cleanly");
    // 1 jump + 1 (0,0) anchor stitch + 1 stitch(40,0) = 3 PEC pairs.
    assert_eq!(info.pec_stitch_count, 3);
}
