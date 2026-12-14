# Object layer in generated PES files

PE-DESIGN NEXT does not show a design as editable shapes because of its stitches; it
shows shapes because the container carries **object records** (see
`tools/pes-objects/README.md` for the byte layout). A plain stitch-level PES - what
pyembroidery and our digitizer write by default - opens fine but only as stitch data.

Every `.pes` this service produces is therefore upgraded before it is handed out:

```text
digitize -> design.pes (stitch level, v1/v6)
         -> app/pes_v9.convert()
              1. re-emit the design's stitch runs as CEmbLine object elements
              2. graft the original PEC back so the machine sews exactly what the
                 shapes show
         -> design.pes (#PES0090, object records + own PEC)
```

The upgrade runs in `EmbroideryService.digitize` (right after the pipeline records its
stitch files) and again in `export_bundle` for any format converted on the fly, so the
REST API, the MCP tools and the studio widget all serve the same file.

## Switches

| variable | effect |
|---|---|
| `PES_OBJECTS=0` | skip the upgrade and hand out stitch-level PES (old behaviour) |
| `V9_TEMPLATE=/path/to/sample.pes` | force a header template instead of auto-discovery |

Without a template the upgrade is skipped and a warning is logged - the file stays
valid, it just cannot be edited as shapes. The original stitch-level file is kept next
to it as `design.stitch-only.pes`.

## What "fully editable" is verified by

`tests/test_v9_objects.py` drives the real upload -> project -> job -> download path
twice, once through the REST endpoint and once through the MCP tool, and asserts the
bytes start with `#PES0090`. Running the same test with `PES_OBJECTS=0` fails, which
proves the upgrade - not the digitizer - is what puts the object layer in the file.
## Template discovery

`PES-TEMPLATE` is found automatically: `V9_TEMPLATE` if set, otherwise the first v9 sample
under an installed PE-DESIGN (`Program Files*/Common Files/BIL/PE-DESIGN NEXT/Sample`),
preferring `StemAndCandlewick_Sample.pes` because its `CEmbLine` attribute header produces
real running stitches. The result is cached for the process lifetime.

## What the export bundle contains

```text
design.pes              -> #PES0090 with object records (editable as shapes)
design.stitch-only.pes  -> the original stitch-level file, kept for shops that
                           only need stitches or want to compare the two
design.dst / .jef / ... -> converted from the stitch-level original
```
## Two writers, one switch

| mode | objects | when |
|---|---|---|
| `regions` (default) | one closed fill object per Stage 3 region, sub-paths split | `regions.json` + `design_editable.svg` present and a fill template is found |
| `runs` (fallback) | one object per stitch run | no regions data, or `V9_MODE=runs` |

Region mode is what makes the design editable the way PE-DESIGN's own files are: each
colour block becomes a closed fill whose density (`+0x64`) and angle (`+0x76`) can be
dragged in the sewing-attributes panel, and PE-DESIGN regenerates that block's tatami
fill on save. Run mode stays available because it needs no regions data.

The fill template is discovered automatically (`V9_FILL_TEMPLATE` to override), preferring
`Tutorial/Tutorial_6/tutorial_6-autopunch.pes` because it carries a closed fill object to
clone the attribute header from.

See [tools/pes-objects/README.md](../tools/pes-objects/README.md) for the byte layout,
the invariants, and the verification rules.
