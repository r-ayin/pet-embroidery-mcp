# What PE-Design actually accepts (measured, not assumed)

Target reader: **BROTHER PE-DESIGN NEXT 9.x, Chinese build**, installed at
`E:\PE-DESIGN-CN\program files\Brother\PE-DESIGN NEXT`, main editor `Embedit.exe`.

Everything below was read off that application, not off a format description.

## Test method

`Embedit.exe <file>.pes` opens a file in Layout & Editing. The window title shows
the file name and the status bar shows `总计: 宽度 = … 毫米, 高度 = … 毫米, 针迹 = …`.
A window that appears with a title and correct numbers = the file parsed. A modal
dialog instead of a design = rejection. Screenshots taken with `PrintWindow`
(PowerShell, flag 2) so the capture works even with the window behind others.

## Result table

| file under test | what it contained | PE-Design NEXT 9.x |
|---|---|---|
| `kiss-v2.pes` | `#PES0001` + CEmbOne + CSewSeg + PEC + 121143 B gzip SVG + 16 B trailer | **opened**, 60.60 × 77.00 mm, 16633 stitches, 8 colour blocks |
| `probe_corrupt.pes` | same, but the trailer magic's last byte flipped | **opened**, identical numbers |
| `Angel.pes`, `Lily.pes` (Brother samples) | `#PES0090`, same block names | opened, as expected |

## Conclusions

1. **`#PES0001` is read by NEXT 9.x.** No need to emit `#PES0090`: version 1 with a
   complete `CEmbOne` + `CSewSeg` is enough. Brother's own samples are `#PES0090`, but
   index order and offsets inside the blocks are the same shape.
2. **Trailing bytes are ignored.** Appending our gzip payload plus a 16-byte footer
   after the PEC section did not disturb parsing, and corrupting that footer changed
   nothing. Container **mode A (trailer append)** is therefore safe; mode B (gap
   injection) is unnecessary. See `tools/hybrid-pipeline/pe_probe.py` to re-check this
   on another PE-Design version.
3. **Stitch count is not equal to PES commands.** PE-Design reported 16633 for a file
   whose PEC declares 16955: it drops jumps and trims from the count. Compare against
   `pec_stitch_count`, never against raw command counts.
4. **The PEC colour table must stay inside indices 1..64.** Those are the only threads
   PE-Design shows; anything else is remapped by the writer before it reaches the file.

## What is still not proven

- The embroidery machine side (USB media) — only the desktop application has been
  tested. `12.1 mm` single-stitch limit and hoop bounds are enforced by
  `pet-embroidery audit` gate 1 as a proxy, not by a physical run.
- PE-Design **saving** a file we produced (round trip). Untested so far; if it matters,
  open → Ctrl+S → reopen and diff the status bar numbers.
