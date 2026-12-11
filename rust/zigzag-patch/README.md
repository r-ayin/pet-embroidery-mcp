# ZigZag fork patch: Hybrid PES

Target upstream: simpsoka/zigzag (Apache-2.0). Budget: 150-250 lines of Rust.

## 1. Add the module

Copy src/formats/hybrid_pes.rs into the ZigZag checkout, then register it:

~~~rust
// src/formats/mod.rs
pub mod hybrid_pes;
~~~

Add the dependencies if not already present:

~~~toml
flate2 = "1"
crc32fast = "1"
~~~

## 2. Open a .pes file

In the document loader, before falling back to the normal PES importer:

~~~rust
if let Some(result) = crate::formats::hybrid_pes::extract_embedded_svg(&bytes) {
    match result {
        Ok(svg_text) => {
            let document = crate::svg::load_from_str(&svg_text)?;
            document.backing_format = BackingFormat::HybridPes(path.clone());
            return Ok(document);
        }
        Err(err) => {
            // Corrupt payload: degrade to Manual mode, keep the stitch data usable.
            log::warn!("hybrid payload damaged ({err}); opening as plain PES");
        }
    }
}
// fall through to the ordinary PES importer
~~~

## 3. Save with Cmd/Ctrl+S

~~~rust
match &document.backing_format {
    BackingFormat::HybridPes(path) => {
        let svg = crate::document::serialize_svg(&document)?;
        let raw = crate::formats::pes::write_full_pes(&document)?; // non-truncated #PES0001
        let packed = crate::formats::hybrid_pes::embed_svg_into_pes(&raw, &svg, HybridMode::Trailer)?;
        write_atomically(path, &packed)?; // temp file + rename
    }
    _ => { /* normal save */ }
}
~~~

## 4. CLI flag

~~~rust
// zigzag convert design.svg -o design.pes --embed-svg
let raw = pes::write_full_pes(&document)?;
let output = if args.embed_svg {
    hybrid_pes::embed_svg_into_pes(&raw, &svg_source, HybridMode::Trailer)?
} else {
    raw
};
~~~

## 5. Verify pes.rs writes a full header

Confirm src/formats/pes.rs emits CEmbOne and CSewSeg, not a truncated header.
The Python side already validates this: `pet-embroidery audit <file.pes>` runs Gate 1 and
fails when either block is missing.

## 6. Tests

The module ships with three unit tests (trailer/gap round-trip, plain PES returns None,
corruption is reported). Run `cargo test --features gui` after wiring.
