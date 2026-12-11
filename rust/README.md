# Rust core: Hybrid PES

The binary container work lives here. Python only orchestrates; every byte of the
PES/PEC/Hybrid container is produced and verified by this workspace.

## Crates

| Crate | Purpose |
|---|---|
| `pes-core` | Full non-truncated PES v1 writer (CEmbOne + CSewSeg), PEC encoder with 48x38 thumbnails, structural parser |
| `hybrid` | Hybrid PES container: gzip payload, CRC32, `ZZSVG001` footer, trailer and gap modes |
| `audit` | Gate 1/2/3/5 audits |
| `cli` | `pet-embroidery` binary: info / pack / unpack / verify / audit / build / demo |

## Build and test

~~~bash
cd rust
cargo build --release      # binary at target/release/pet-embroidery
cargo test --release       # 13 tests, no network
~~~

## Commands

~~~bash
pet-embroidery info design.pes                      # structure report
pet-embroidery audit design.pes --hoop 130x180      # Gate 1/2/3/5
pet-embroidery pack --pes raw.pes --svg design.svg -o hybrid.pes --mode trailer
pet-embroidery unpack hybrid.pes -o design.svg
pet-embroidery verify hybrid.pes
pet-embroidery demo -o sample.pes                   # self-contained sample
~~~

## Container layout

Trailer mode (default):

~~~text
[12 byte PES header][PES section][PEC section][gzip SVG][16 byte footer]
~~~

Gap mode (Gate 0 option B):

~~~text
[12 byte PES header][PES section][gzip SVG][16 byte footer][PEC section]
~~~

Footer: `payload_len u32 LE | payload_crc u32 LE | magic ZZSVG001`.

A plain PES file has no `ZZSVG001` magic, so `unpack` returns nothing and readers
fall back to the normal stitch import path.

## Gate 0

The container mode is a physical fact about the user's PE-Design build, not something
this code can decide. Run the two probes from the plan (append 2 KB to a known-good
PES, then insert it before the PEC and patch `pec_offset`) and pick `--mode`.

Both modes are implemented and covered by round-trip tests, so switching later is a
one-flag change.
