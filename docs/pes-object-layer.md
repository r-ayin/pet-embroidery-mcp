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
