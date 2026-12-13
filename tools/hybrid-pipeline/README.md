# Hybrid pipeline: image to one editable .pes

~~~bash
# 1. posterise to real thread colours (see "choosing threads" below)
python3 posterize.py input.png out/posterized.png 6 0.0004

# 2. trace to objects + compile + verify, in one go
./build_hybrid.sh input.png out 6 130x180
~~~

`build_hybrid.sh` runs, in order:

| step | tool | what it guarantees |
|---|---|---|
| posterise | `posterize.py` | flat colours, no specks, one shape per colour |
| trace + compile | `zigzag convert --embed-svg --objects` | full `#PES0001` + editable SVG inside it |
| v6 re-encode | `pes_v6.py` | `#PES0060` object, the version PE-DESIGN enables stitch editing for |
| structural gates | `pet-embroidery audit` | PE-Design blocks, payload CRC, boundaries |
| **visual audit** | `visual_audit.py` | geometry, silhouette, structure, outline weight, face colour |

## Choosing threads (the expensive lesson)

PES stores **Brother PEC indices**, not RGB, so every colour must be one of the 64
stock threads. Posterise onto those exact colours, never onto free RGB: the writer
maps them afterwards and a dark brown can land on *olive green*.

Keep skin and garment colours far apart in Lab, or the light garment wins the skin
highlights. On the 2026-12-12 portrait run `Beige(239,227,185)` beat
`Tan(208,166,96)` on the face, and the face came out cream: 55.6% garment thread,
5.9% skin. `visual_audit.py --face-box ... --skin ...` now fails the build when the
face box carries under 40% skin thread.

## What the visual audit checks, and why each one exists

| check | threshold | failure it catches |
|---|---|---|
| aspect ratio error | ≤ 3% | the design got stretched during placement |
| silhouette IoU | ≥ 0.70 | the traced shape drifted from the artwork |
| luma correlation (96x96) | ≥ 0.88 | tonal structure lost (wrong thread set) |
| near-black share | ±6 points | morphology fattened or thinned the outline |
| face skin share | ≥ 40% | a garment colour stole the skin |

Every threshold here was set from a real failure, not a guess:

- **palette stealing skin** — the portrait run above.
- **outline fattening** — a 5x5 median plus 7x7 mode filter pushed near-black from
  38.4% to 40.8%, and the stitch preview read visibly heavier than the artwork.
- **detail floor** — a 60 mm wide design leaves ~3 mm per eye; the tracer then
  cannot hold pupils or lips. Raise pixel resolution for detail, and accept that
  physical size sets what a face can carry.

## Why the deliverable is PES v6

PE-DESIGN NEXT greys out its stitch-level commands (split / divide by colour /
convert to block) for a **v1** file, and enables them once the design is a **v6**
object. Measured 2026-12-13 on PE-DESIGN NEXT 9.13: the same stitches sent as
`#PES0001` stayed locked, as `#PES0060` they edit normally. `build_hybrid.sh`
therefore converts the engine's v1 output with `pes_v6.py` by default
(`PES_VERSION=1` keeps the raw v1 file) and both audits run on the v6 result.

## PE-Design compatibility (measured on the installed app)

`Embedit.exe` (PE-DESIGN NEXT 9.x, zh-CN) opens our `#PES0001` files, reads the
design, and reports the right size and stitch count. The gzip SVG + `ZZSVG001`
trailer is ignored by it, and even a corrupted trailer does not stop the design from
loading — so `mode="trailer"` is the container layout to ship. Details, test method
and open questions: [`docs/pe-design-compat.md`](../../docs/pe-design-compat.md).
Re-verify on a new PE-Design build with `pe_probe.py`.

Note while reading logs: PE-Design counts stitches without jumps and trims
(16633 for a file whose PEC says 16955), so compare like with like.

## Not solved yet

Eyes, lips and nose still come from the same nearest-colour pass as everything
else, so they blur at small sizes. The honest fix is hand-placed detail paths
(eyes, lips, nose shadow) over the automatic fills, which is also how commercial
digitising works.
