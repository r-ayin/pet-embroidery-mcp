# ZigZag fork patch: Hybrid PES

Applied and verified against **ZigZag 0.1.20** (simpsoka/zigzag, Apache-2.0),
built with rustc 1.100.1, edition 2024.

## What upstream already does

ZigZag 0.1.20 already writes a **full, non-truncated `#PES0001`**: `src/formats/pes.rs`
emits `CEmbOne` (line 100) and `CSewSeg` (line 123), not a truncated header. So the
"标准引擎编译" half of the plan needs no patching at all — it only needed verifying,
which `pet-embroidery audit` now does on every build.

What upstream does **not** have is the editable payload. That is the whole patch:
~250 lines, one new module plus four call sites.

## Apply

From a clean ZigZag checkout:

~~~bash
git apply rust/zigzag-patch/zigzag-hybrid.patch
# or drop in the files by hand:
#   src/formats/hybrid_pes.rs        (new)
#   src/formats/mod.rs               (+1 line: pub mod hybrid_pes;)
#   Cargo.toml                       (+2 deps: flate2, crc32fast)
#   src/document/mod.rs              (open + save)
#   src/main.rs                      (--embed-svg flag, write_output)
cargo build --release --bin zigzag
~~~

## The four call sites

| Where | What it does |
|---|---|
| `Document::open` | A `.pes` carrying the `ZZSVG001` footer is opened from its embedded SVG, with the `.pes` path kept as the save target |
| `Document::save` | When the target ends in `.pes`: plan the design, write the full PES, then embed the current SVG |
| `write_output` (CLI) | `--embed-svg` packs `.pes` outputs the same way |
| `main` | `zigzag::formats::hybrid_pes::set_embed(cli.embed_svg)` |

## Container layout

Trailer mode (implemented):

~~~text
[12 byte PES header][PES section][PEC section][gzip SVG][16 byte footer]
~~~

Gap mode (also implemented, one flag away):

~~~text
[12 byte PES header][PES section][gzip SVG][16 byte footer][PEC section]
~~~

Footer: `payload_len u32 LE | payload_crc u32 LE | magic ZZSVG001`.

A plain PES has no magic, so `extract_embedded_svg` returns `None` and the normal
dead-stitch import runs unchanged. A damaged payload logs and falls back to it too.

## Verified on 2026-12-12

~~~text
$ zigzag convert examples/badge.svg -o /tmp/zz-hybrid.pes --embed-svg
$ pet-embroidery verify /tmp/zz-hybrid.pes
  {"has_payload": true, "mode": "trailer", "payload_len": 913, "crc_ok": true, "svg_len": 1616}

$ zigzag convert /tmp/zz-hybrid.pes -o /tmp/zz-rt.pes --embed-svg
$ pet-embroidery unpack /tmp/zz-rt.pes -o /tmp/emb2.svg
  embedded SVG identical to the original (md5 9c8bfc223fde7db6be07e7a51dded724)
  stitch count 3277 both sides, 3 colours, 45.6 mm wide
~~~

The control case (a plain PES with no payload) re-opens as a different, dead-stitch
document — which is exactly the difference the payload is there to make.

## Gate 0

Whether a given PE-Design build tolerates the extra bytes is a physical fact about
that machine, not something this code can decide. Both modes are implemented and
round-trip tested, so switching is one flag.
