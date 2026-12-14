# PE-DESIGN PES object records

PE-DESIGN's own `.pes` files carry, next to the compiled stitches, one record per
**parametric object** (circle, line, rectangle, special shape, punch, built-in text).
Those records are what lets the software show a design as editable shapes and
regenerate stitches when a shape changes. Brother never documented them; everything
here comes from byte diffing 42 official samples and from decompiling the writer
inside `Embedit.exe`.

## Layout (verified)

```text
"#PES0090"
u32  pec_offset
... header: name/category/author strings, hoop, 4 variable sections, thread table ...
u16  N                      object count; the thread table ends exactly two bytes before it
     N x element            2-byte class tag + body
                            0xFFFF -> new class: u16 schema, u16 name length, name
                            0x8000|idx -> reference to an already seen class
     residue                 16 zero bytes + 3N rows of (u32 id, u32 item, u32 1)
     object table            12N bytes
PEC  section                what the machine actually sews
```

Element body lengths:

| class | body |
|---|---|
| `CEmbCirc` | `0x142 + 18` (constant) |
| `CEmbLine`, `CEmbSpecialShape` | `0x142 + 2 + 14n` |
| `CEmbRect` | `0x142 + 8` |

Body offsets that matter: `+0x00` two RECTs (tight box, grown box), `+0x10` 6 x f32
affine (m4/m5 are the absolute translation in 0.1 mm), `+0x2E` u16 thread index,
`+0x12E` and `+0x13A` counters that must track `n - 2`.

## Tools

| file | purpose |
|---|---|
| `pes_objects.py` | list object records of any PES |
| `re2/split_elements.py` | split a v9 object section into elements and verify byte-exact reassembly |
| `re3/build_shape_pes.py` | minimal v9 writer for a single synthetic shape |
| `re4/build_v9.py` | design PES -> one element per colour block |
| `re6/build_v9_runs.py` | design PES -> one element per stitch run (no false joins) |
| `re5/color_map.py` | set per-object thread colour (writes `+0x2E` and rebuilds the thread table) |
| `re5/palette_from_design.py` | read a design's colour blocks as `#RRGGBB` |
| `re7/graft_pec.py` | replace the container's PEC with a design's real PEC so the machine sews it |

## Requirements

The writer clones a header from a PE-DESIGN sample, because the header carries
fields no exporter can invent. Point `V9_TEMPLATE` at any `#PES0090` sample, e.g.

```bash
export V9_TEMPLATE="/path/to/PE-DESIGN/Sample/Layout & Editing/StemAndCandlewick_Sample.pes"
tools/hybrid-pipeline/build_v9.sh design.pes out/ 800
```

Samples ship with PE-DESIGN NEXT and are not redistributed here.

## Verification rules learned the hard way

* A file name in the window title is **not** proof of success: a crashing file keeps
  the title. Check title + no runtime error dialog + status bar numbers.
* PE-DESIGN's status bar counts stitches recomputed from the objects; the PEC stitch
  count is different. Neither is "the" number.
* Saving inside PE-DESIGN overwrites the PEC with a regenerated one; re-run
  `graft_pec.py` afterwards.
