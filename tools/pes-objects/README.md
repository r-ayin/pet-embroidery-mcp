# PE-DESIGN PES object records

PE-DESIGN keeps, next to the compiled stitches, one record per **parametric object**
(circle, line, rectangle, special shape, punch, built-in text). Those records are what
lets the software show a design as editable shapes and regenerate stitches when a shape
changes. Brother never documented them; everything here comes from byte diffing 40+
official samples and from decompiling the writer inside `Embedit.exe`.

## Container layout (verified)

```text
"#PES0090"
u32  pec_offset
...  header: name/category/author strings, hoop, 4 variable sections, thread table ...
u16  N                      object count; the thread table ends exactly two bytes before it
     N x element            2-byte class tag + body
                            0xFFFF -> new class: u16 schema, u16 name length, name
                            0x8000|idx -> reference to an already seen class
     residue                 16 zero bytes + 24N bytes of (u32 id, u32 item, u32 1)
     object table            12N bytes
PEC  section                what the machine actually sews
```

Element body lengths:

| class | body |
|---|---|
| `CEmbCirc` | `0x142 + 18` (constant) |
| `CEmbLine`, `CEmbSpecialShape` | `0x142 + 2 + 14n` |
| `CEmbRect` | `0x142 + 8` |

Body offsets that matter (live-verified on PE-DESIGN NEXT 9.x): `+0x00` two RECTs (tight box,
grown box), `+0x10` 6 x f32 affine (m4/m5 are the absolute translation in 0.1 mm), `+0x2A` outline
on/off (`0`=off, `1`=on), `+0x2C` outline stitch type (`0`=zigzag satin, `1`=running stitch,
`2`=triple, `4`=motif, `5`=stem, `6`=candlewick), `+0x2E` u16 outline thread index, `+0x66` fill
on/off (`0`=off, `1`=on), `+0x72` underlay on/off, `+0x76` u16 live fill density x10
(45 = 4.5 lines/mm), `+0x94` u16 live fill angle in degrees, `+0x96` u16 live fill thread index,
`+0x98` u16 tatami stitch length x10 mm (40 = 4.0 mm), `+0x12E`/`+0x134`/`+0x13A` three `(u16 seg, f32 t)`
anchors (end `n-1`, entry `0`, exit `0` for fills — leaving a template's entry index `>= n` aborts
deserialization), `+0x142` the point stream (`h1=h2=(x,y)` when Bezier flag bits `0x11`/`0x19` are set).

## Invariants learned the hard way

1. **The thread table ends at the object-count u16** (= first element offset - 2).
   Absolute offsets differ between the official layout and a tutorial-cloned header;
   `parse_v9_header` reads the official one and reports `thread_count = 0` for the other.
   Use `v9layout.locate_thread_table()` whenever a file may come from either writer.
2. **Element boundaries are solved, not searched.** A plain scan for `FF FF` hits data
   inside bodies; `re8/split_elements_v2.py` solves the split by constraint and reaches
   36/40 official samples with byte-exact reassembly.
3. **Count, tags and body lengths must agree.** A file where they disagree opens as
   "无标题" (untitled) or crashes on load.
4. **PE-DESIGN does not re-stitch on open.** It loads the PEC that is in the file and
   writes back the same bytes on save, even when object records disagree with it. The
   status bar still counts from the objects, so "status bar changed" is not proof that
   the PEC changed.
5. **Saving inside PE-DESIGN rewrites the PEC**; re-run `graft_pec.py` afterwards if the
   file must keep sewing exactly what it shows.
6. **Fill vs outline is controlled by `+0x02A`, `+0x02C`, `+0x066`, and point flags — not class name.**
   A real tatami fill uses point flags `0x11`/`0x19` with `+0x02A = 0` (outline off), `+0x066 = 1`
   (fill on). A running-stitch outline sets `+0x02A = 1` (outline on), `+0x02C = 1` (running stitch;
   `0` is a 2 mm zigzag satin border!), `+0x066 = 0` (fill off), `+0x072 = 0` (underlay off).
   Leaving `+0x02C = 0` and `+0x066 = 1` turns every stroke into a double-stitched 2 mm zigzag +
   tatami fill (52k+ stitches instead of ~17k). The writer enforces these invariants automatically.

## Tools

| file | purpose |
|---|---|
| `v9layout.py` | shared helpers: thread-record decode, `locate_thread_table()`, colours |
| `pes_objects.py` | list every object of a v9 file: class, offsets, n, density, angle, thread |
| `re2/split_elements.py` | first splitter (fixed offsets); kept for regression |
| `re8/split_elements_v2.py` | constraint solver: split + byte-exact reassembly, 36/40 samples |
| `re8/region_geometry.py` | join Stage 3 `design_editable.svg` with `regions.json` into polygons |
| `re9/build_v9_regions.py` | **region writer**: one closed fill object per region (density/angle live) |
| `re6/build_v9_runs.py` | stitch-run writer: one object per run (fallback mode) |
| `re4/build_v9.py` | one object per colour block |
| `re5/color_map.py` | set per-object thread colour (writes `+0x2E`, rebuilds the thread table) |
| `re5/palette_from_design.py` | read a design's colour blocks as `#RRGGBB` |
| `re7/graft_pec.py` | replace a container's PEC with a design's real PEC (+ optional SVG trailer) |
| `re3/build_shape_pes.py` | minimal writer for one synthetic shape |

## Region mode

Stage 3 already knows the design as colour regions: `regions.json` carries role, angle,
density and thread for each one, `design_editable.svg` carries the outlines as plain
polylines keyed by `data-region-id`. `re9/build_v9_regions.py` turns each fill region into
a closed `CEmbLine` whose density and angle fields stay editable in PE-DESIGN:

```bash
python re9/build_v9_regions.py --svg design_editable.svg --regions regions.json \
    --template "/path/to/tutorial_6-autopunch.pes" --out design.pes --split-subpaths
```

`--split-subpaths` emits one object per sub-path. Without it, a region with holes becomes
a single polygon whose bridging segment would be sewn as a visible line.

## Requirements

Writers clone a header from a PE-DESIGN sample, because the header carries fields no
exporter can invent. Two samples are used:

| purpose | sample |
|---|---|
| line/run writers | `Sample/Layout & Editing/StemAndCandlewick_Sample.pes` |
| region writer | `Tutorial/Tutorial_6/tutorial_6-autopunch.pes` (has a closed fill) |

Set `V9_TEMPLATE` / `V9_FILL_TEMPLATE` to override; `app/pes_v9.py` discovers both
automatically from an installed PE-DESIGN. Samples ship with PE-DESIGN and are not
redistributed here.

## Verification rules

* A file name in the window title is **not** proof of success: a crashing file keeps the
  title. Check title + no runtime-error dialog + a status bar that has numbers.
* PE-DESIGN's status bar counts stitches recomputed from the objects; the PEC stitch count
  is a different number. Neither is "the" number.
* The sewing-attributes panel shows defaults for the *next* object, not the selected one;
  it cannot be used to read a file's parameters.