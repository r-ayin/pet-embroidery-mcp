# Pet Photo to Embroidery MCP

**A local-first MCP server, ChatGPT Apps SDK widget and Custom GPT Actions API that turns real pet photos into machine-ready embroidery files.**

Drop in a photo of a dog, cat, rabbit or parrot. The server stylizes it with a curated,
embroidery-safe prompt (or skips AI entirely), removes the background, quantizes it into
2-12 flat thread colours in CIELAB space, merges micro-specks, snaps colours to real
Brother / DMC / Madeira threads, digitizes the result with the ZigZag CLI (or a
deterministic pyembroidery fallback), renders a stitch-accurate preview, lints the design
against physical embroidery constraints, and returns PES / DST / JEF / VP3 / EXP files
plus a printable production worksheet. Every `.pes` is emitted as a PE-DESIGN v9
container carrying object records, so the design opens as editable shapes rather than
raw stitches - see [docs/pes-object-layer.md](docs/pes-object-layer.md).

The interesting part is **conversational iteration**. Every turn is a new revision in a
tree. The planner compares the config to the parent revision and reruns only the stages
whose inputs changed:

- style / prompt / provider changes -> Stage 1 + 2 + 3 (new AI call)
- colour count, speck floor, background mode, thread brand -> Stage 2 + 3 only (Stage 1 cached)
- stitch style, outline, density, pull compensation, width, format, hoop -> Stage 3 only
- <code>direct_posterize</code> -> Stage 2 + 3, the AI stage never runs
- branch from any older revision -> rollback without destroying history

Each revision records <code>stages_executed</code>, <code>stages_reused</code> and
<code>reused_from_revision_id</code>, so the assistant can tell the user exactly what was
recomputed and what was free.

---

## Architecture

~~~mermaid
flowchart LR
    A[Pet photo] -->|upload / URL / local path| B[Asset store<br/>SQLite + data/assets]
    B --> C{generation_mode}
    C -->|ai_flat_patch / ai_custom_prompt| S1[Stage 1<br/>AI stylization<br/>lk888 · Gemini · OpenAI · fal]
    C -->|direct_posterize| S2
    S1 -->|stage1_art.png| S2[Stage 2<br/>white key / rembg / GrabCut<br/>CIELAB K-Means<br/>speck merge<br/>thread snapping]
    S2 -->|stage2_clean.png| S3[Stage 3<br/>ZigZag CLI<br/>or pyembroidery fallback]
    S3 --> P[PES / DST / JEF / VP3 / EXP]
    S3 --> V[Stitch preview PNG]
    S3 --> L[Physical linter]
    S3 --> W[HTML + JSON worksheet]
    P --> R[Revision tree]
    V --> R
    L --> R
    W --> R
    R --> M[MCP tools · REST · Studio widget]
~~~

**Stack:** Python 3.11+, FastAPI, official MCP Python SDK (Streamable HTTP + STDIO),
SQLite, Pillow, OpenCV, numpy, scikit-learn, pyembroidery, optional google-genai /
openai / fal-client / rembg.

The MCP server is built with FastMCP on MCP 1.x and with its successor
<code>MCPServer</code> on MCP 2.x. The installed SDK is inspected at runtime, so both
generations work without deprecated imports.

---

## Rust core (Hybrid PES)

All binary container work lives in `rust/` and is built into the `pet-embroidery` CLI:

| Crate | Responsibility |
|---|---|
| `pes-core` | Full non-truncated `#PES0001` writer (CEmbOne + CSewSeg), PEC encoder with 48x38 thumbnails, structural parser |
| `hybrid` | Hybrid PES container: gzip SVG payload, CRC32, `ZZSVG001` footer, trailer and gap modes |
| `audit` | Gate 1 (PES/PE-Design), Gate 2 (SVG editability), Gate 3 (payload), Gate 5 (adversarial); Gate 4 is the visual audit in `tools/hybrid-pipeline/visual_audit.py` |
| `cli` | `pet-embroidery` binary: info / pack / unpack / verify / audit / build / demo |

~~~bash
cd rust
cargo build --release      # binary at rust/target/release/pet-embroidery
cargo test --release       # 13 tests, no network
~~~

~~~bash
pet-embroidery info design.pes
pet-embroidery audit design.pes --hoop 130x180
pet-embroidery pack --pes raw.pes --svg design.svg -o hybrid.pes --mode trailer
pet-embroidery unpack hybrid.pes -o design.svg
pet-embroidery verify hybrid.pes
~~~

The Python service calls this binary through `app/pipeline/hybrid_pes.py`
(override the path with `PET_EMBROIDERY_BIN`). The ZigZag editor-side patch lives in
`rust/zigzag-patch/` (150-250 lines, drop-in `src/formats/hybrid_pes.rs`).

Gate 0 (which container mode the installed PE-Design tolerates) is a physical test on
the user's machine. Both modes are implemented and covered by round-trip tests, so
switching is a single flag.

### Default painterly prompt

When <code>style_preset=painterly_thread_blocks</code> and <code>custom_prompt</code> is empty,
Stage 1 automatically appends the default identity-lock / action-prediction brief:

- preserve the pet's exact breed, markings, ear/eye/nose shapes and frontal face;
- infer one characteristic action from its expression and freeze a vivid moment;
- keep painterly thread blocks, 7-8 flat tones, hard edges and a white background.

Call <code>preview_embroidery_prompt</code> with an empty <code>custom_prompt</code> to inspect the
exact text; pass a non-empty <code>custom_prompt</code> to replace it. The default is also exposed
under <code>default_prompts.painterly_thread_blocks</code> in
<code>list_style_presets_and_options</code>.

## Quick start

Requires Python 3.11 or newer and a C-free wheel environment (opencv-headless and
pyembroidery both ship wheels).

~~~bash
cd pet-embroidery-mcp

python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

pip install --upgrade pip
pip install -e ".[dev]"            # add ",ai" for Gemini/OpenAI/fal, ",rembg" for rembg; lk888 needs no extra

cp .env.example .env
# optional: edit .env, add API keys, set PUBLIC_BASE_URL

pytest -v                          # 18 tests, ~14 s, no network or real API keys needed
python -m app.mcp_server           # HTTP server on http://127.0.0.1:8000
~~~

Open:

- Studio: <http://127.0.0.1:8000/studio>
- API docs: <http://127.0.0.1:8000/docs>
- OpenAPI JSON: <http://127.0.0.1:8000/openapi.json>
- Health: <http://127.0.0.1:8000/health>
- MCP Streamable HTTP: <http://127.0.0.1:8000/mcp>

With **uv** instead of pip:

~~~bash
uv venv
uv pip install -e ".[dev]"
uv run pytest -v
uv run python -m app.mcp_server
~~~

With <code>LK888_API_KEY</code> set, provider <code>auto</code> prefers the lk888 gateway
(<code>tt-image-2.6</code>, reference-image editing through <code>/v1/media</code>) and falls
to Gemini -> OpenAI -> fal. There is no offline or no-key fallback: without at least one
configured provider key the server refuses to start. <code>direct_posterize</code> still
never calls an image model, but it is only available after a provider key is configured.

### The 60-second demo

1. Start the server and open <http://127.0.0.1:8000/studio>.
2. Drop a pet photo, choose **Flat Patch**, 6 colours, PES, 90 mm.
3. Click **Create embroidery design** and watch the three stage badges.
4. Open a revision, change **Max thread colours** to 4, click **Apply revision**.
   The toast says **Stage 1 reused (no AI call)**.
5. Click **Export ZIP** and open the PES in your machine's software.

---

## Configuration

Copy <code>.env.example</code> to <code>.env</code>. Non-provider fields have safe defaults;
at least one image-provider key is required or the server will not start.

### Image provider keys (required for AI modes)

The repository ships **no image-provider key**. Configure at least one provider in your
local <code>.env</code>; otherwise the server refuses to start. There is no offline
fallback and no feature works without a key.

| Provider | Required variable | Optional variables | Extra SDK | Where to get the key |
|---|---|---|---|---|
| <code>lk888</code> (recommended) | <code>LK888_API_KEY</code> | <code>LK888_IMAGE_MODEL</code> (default <code>tt-image-2.6</code>), <code>LK888_BASE_URL</code>, <code>LK888_TIMEOUT_S</code> | none | lk888 account console |
| <code>gemini</code> | <code>GEMINI_API_KEY</code> | <code>GEMINI_IMAGE_MODEL</code> | <code>pip install -e ".[ai]"</code> | <https://aistudio.google.com/apikey> |
| <code>openai</code> | <code>OPENAI_API_KEY</code> | <code>OPENAI_IMAGE_MODEL</code> | <code>pip install -e ".[ai]"</code> | <https://platform.openai.com/api-keys> |
| <code>fal</code> | <code>FAL_KEY</code> | <code>FAL_MODEL</code> | <code>pip install -e ".[ai]"</code> | <https://fal.ai/dashboard/keys> |

~~~bash
cp .env.example .env
chmod 600 .env

# lk888 (recommended; no extra SDK)
LK888_API_KEY=your-own-key
LK888_IMAGE_MODEL=tt-image-2.6

# or Gemini
# GEMINI_API_KEY=your-own-key
# GEMINI_IMAGE_MODEL=gemini-3.1-flash-image

# or OpenAI
# OPENAI_API_KEY=your-own-key

# or fal
# FAL_KEY=your-own-key
~~~

Provider selection order for <code>auto</code> is
<code>lk888 → gemini → openai → fal</code>. Set
<code>DEFAULT_PROVIDER=lk888</code> to force one, or pass <code>provider</code> explicitly to
<code>start_embroidery_project</code>. A named provider without its key raises
<code>ProviderUnavailable</code> instead of silently switching models.

After editing <code>.env</code>, restart the server, then call
<code>get_embroidery_setup_guide</code> or <code>list_style_presets_and_options</code> and check
that the target provider has <code>available=true</code>.

<code>API_AUTH_TOKEN</code> and <code>UPLOAD_TOKEN_SECRET</code> are optional **server** secrets,
not image keys. Never put keys in chat, source files, issues or commits; use the local
<code>.env</code> only.

| Variable | Default | Purpose |
|---|---|---|
| <code>DATA_DIR</code> | <code>./data</code> | SQLite database, uploads, revision artifacts, exports |
| <code>PUBLIC_BASE_URL</code> | <code>http://127.0.0.1:8000</code> | Absolute URLs returned to ChatGPT / MCP clients |
| <code>HOST</code> / <code>PORT</code> | <code>0.0.0.0</code> / <code>8000</code> | HTTP bind |
| <code>API_AUTH_TOKEN</code> | empty | Bearer token for <code>/api/v1/*</code> and <code>/mcp</code>; empty = open local dev |
| <code>PROTECT_FILES</code> | <code>false</code> | Also require bearer auth on <code>/files/*</code> (API/proxy mode; browser <code>&lt;img&gt;</code> tags on <code>/studio</code> cannot attach bearer headers) |
| <code>PET_EMBROIDERY_BIN</code> | auto-detected | Path to the compiled Rust <code>pet-embroidery</code> Hybrid PES CLI |
| <code>PES_OBJECTS</code> | <code>true</code> | Upgrade generated <code>.pes</code> files to PE-DESIGN <code>#PES0090</code> object containers (+ real PEC + SVG trailer) when a template is present |
| <code>V9_MODE</code> | <code>regions</code> | <code>regions</code> (one editable closed fill object per Stage 3 region) or <code>runs</code> (one line object per stitch run) |
| <code>V9_TEMPLATE</code> | auto-discovered | Path to a licensed PE-DESIGN v9 line sample (e.g. <code>StemAndCandlewick_Sample.pes</code>); can also be placed in <code>data/templates/</code> |
| <code>V9_FILL_TEMPLATE</code> | auto-discovered | Path to a licensed PE-DESIGN v9 closed-fill sample (e.g. <code>tutorial_6-autopunch.pes</code>); can also be placed in <code>data/templates/</code> |
| <code>UPLOAD_TOKEN_SECRET</code> | falls back to API token | HMAC secret for signed studio upload links |
| <code>UPLOAD_TOKEN_TTL_S</code> | <code>3600</code> | Upload link lifetime |
| <code>MAX_UPLOAD_MB</code> | <code>25</code> | Upload and remote download cap |
| <code>ALLOW_LOCAL_PATHS</code> | <code>true</code> | Allow <code>image_source</code> to be a local file path (STDIO/local only) |
| <code>WORKING_SIZE</code> | <code>1024</code> | Longest side used by Stage 2 |
| <code>JOB_WORKERS</code> | <code>2</code> | Async job queue workers |
| <code>ZIGZAG_BIN</code> | <code>zigzag</code> | Path to the ZigZag CLI |
| <code>ZIGZAG_CMD_TEMPLATE</code> | empty | Full custom command template (see below) |
| <code>ALLOW_FALLBACK_DIGITIZER</code> | <code>true</code> | Use pyembroidery when ZigZag is missing or fails |
| <code>DEFAULT_PROVIDER</code> | <code>auto</code> | Provider preference for <code>auto</code> |
| <code>GEMINI_API_KEY</code> / <code>GEMINI_IMAGE_MODEL</code> | empty / <code>gemini-3.1-flash-image</code> | Gemini image provider |
| <code>OPENAI_API_KEY</code> / <code>OPENAI_IMAGE_MODEL</code> | empty / <code>gpt-image-2.5-flare</code> | OpenAI images.edit provider |
| <code>FAL_KEY</code> / <code>FAL_MODEL</code> | empty / <code>fal-ai/flux-pro/kontext</code> | fal.ai provider |
| <code>LK888_API_KEY</code> / <code>LK888_IMAGE_MODEL</code> | empty / <code>tt-image-2.6</code> | lk888 image gateway (reference-image editing, no extra SDK) |
| <code>LK888_BASE_URL</code> / <code>LK888_TIMEOUT_S</code> | <code>https://api.lk888.ai</code> / <code>240</code> | lk888 gateway endpoint and poll timeout |
| <code>CORS_ORIGINS</code> | <code>*</code> | Comma-separated allowed origins |

Generate a token for anything public:

~~~bash
openssl rand -hex 32
~~~

Set it as <code>API_AUTH_TOKEN</code>. The Studio page is public, but every API call
(and the MCP endpoint) then requires:

~~~text
Authorization: Bearer TOKEN
~~~

Signed <code>/studio?upload_token=...</code> links only allow <code>POST /api/v1/uploads</code>
and expire after the configured TTL.

---

## Install and verify ZigZag CLI

ZigZag is an external command-line digitizer. Download the release binary for your OS,
place it on <code>PATH</code>, and verify it before starting the server:

~~~bash
# Replace ZIGZAG_RELEASE_URL with the release asset for your platform.
curl -L -o /tmp/zigzag "ZIGZAG_RELEASE_URL"
chmod +x /tmp/zigzag
sudo mv /tmp/zigzag /usr/local/bin/zigzag

zigzag --version
zigzag --help | head -40
~~~

Then point the server at it:

~~~dotenv
ZIGZAG_BIN=/usr/local/bin/zigzag
~~~

At startup (first digitization) the adapter runs <code>zigzag --version</code> and
<code>zigzag --help</code>, discovers which of the mapped flags exist, and only passes
those. The mapping is:

| StitchConfig | Candidate flags |
|---|---|
| output_format | <code>--format</code>, <code>-f</code>, <code>--output-format</code> |
| width_mm | <code>--width-mm</code>, <code>--width</code>, <code>-w</code> |
| stitch_style | <code>--stitch-style</code>, <code>--style</code> |
| outline_mode | <code>--outline-mode</code>, <code>--outline</code> |
| pull_comp_mm | <code>--pull-comp-mm</code>, <code>--pull-compensation</code>, <code>--pull-comp</code> |
| underlay | <code>--underlay</code> |
| density_mm | <code>--density-mm</code>, <code>--density</code>, <code>-d</code> |
| fabric_preset | <code>--fabric-preset</code>, <code>--fabric</code> |
| hoop_size_mm | <code>--hoop</code>, <code>--hoop-size</code> |

If your ZigZag build uses different flags, skip probing entirely with a template:

~~~dotenv
ZIGZAG_CMD_TEMPLATE=zigzag convert {input} -o {output} --format {format} --width {width_mm} --style {stitch_style} --density {density_mm}
~~~

Available placeholders: <code>{bin}</code>, <code>{input}</code>, <code>{output}</code>,
<code>{format}</code>, <code>{width_mm}</code>, <code>{stitch_style}</code>,
<code>{outline_mode}</code>, <code>{pull_comp_mm}</code>, <code>{underlay}</code>,
<code>{density_mm}</code>, <code>{fabric_preset}</code>, <code>{hoop_size_mm}</code>.

**No ZigZag?** Keep <code>ALLOW_FALLBACK_DIGITIZER=true</code>. The fallback digitizer
builds a real vector stitch file from the quantized colour regions (serpentine fill,
contour outlines, underlay, colour changes, jumps) using pyembroidery. Every format is
valid and every preview/linter/worksheet still works. The engine used is recorded on the
revision and shown in the UI.

---

## Running the server

### HTTP (MCP + REST + Studio)

~~~bash
python -m app.mcp_server
# or:
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --reload
~~~

### STDIO (Claude Desktop, Cursor, local MCP clients)

~~~bash
python -m app.mcp_server --stdio
~~~

STDIO keeps stdout for the protocol; logs go to stderr. Use absolute Python paths in
client configs and set <code>PYTHONPATH</code> to the repository root.

### Docker

~~~bash
cp .env.example .env
docker compose up --build
~~~

The container stores everything in the <code>embroidery-data</code> volume. For a public
deployment set <code>PUBLIC_BASE_URL</code> and <code>API_AUTH_TOKEN</code> in
<code>.env</code>, and <code>ALLOW_LOCAL_PATHS=false</code>.

---
## Connect ChatGPT Web (Custom MCP / Apps SDK)

ChatGPT web needs a public HTTPS URL. A free Cloudflare quick tunnel is enough for a
first run:

~~~bash
cloudflared tunnel --url http://127.0.0.1:8000
~~~

Copy the printed <code>https://something.trycloudflare.com</code> URL and set:

~~~dotenv
PUBLIC_BASE_URL=https://something.trycloudflare.com
API_AUTH_TOKEN=replace-with-a-long-random-token
ALLOW_LOCAL_PATHS=false
~~~

Restart the server. Then in ChatGPT:

1. Open **Settings -> Connectors** (or **Apps & Connectors** depending on your plan) and
   enable **Developer mode**.
2. Add a custom connector with MCP server URL
   <code>https://something.trycloudflare.com/mcp</code>.
3. Authentication: **Bearer token** with the same <code>API_AUTH_TOKEN</code>, if you set one.
4. Create the connector. ChatGPT lists the nine tools and the
   <code>ui://widget/embroidery-studio.html</code> resource.
5. Ask: *"I want to embroider a photo of my cat. What styles do you offer?"* The model
   calls <code>list_style_presets_and_options</code>.
6. When it calls <code>create_upload_session</code>, open the returned studio URL on your
   phone or laptop, drop the photo, and tell the model the asset is ready. The tool
   response already includes the <code>asset_id</code>; the widget can also start the
   project itself.
7. Ask for the design, then iterate conversationally.

Notes for Apps SDK:

- The interactive widget is served both at <code>/studio</code> and as the MCP UI
  resource <code>ui://widget/embroidery-studio.html</code>. The file is
  <code>static/widget/embroidery-studio.html</code>.
- Signed upload links are the recommended way to get local photos into a remote
  ChatGPT session; avoid base64 blobs in tool arguments.
- A free quick tunnel URL changes every restart. For daily use create a named
  Cloudflare tunnel with a stable hostname and put that hostname in
  <code>PUBLIC_BASE_URL</code>.
- The SDK's localhost DNS-rebinding guard is disabled on the mounted Streamable HTTP app
  because a tunnel presents a public Host header. Keep <code>API_AUTH_TOKEN</code> set
  whenever the server is reachable from the internet.

---

## Connect ChatGPT Desktop, Claude Desktop and Cursor (STDIO)

Use the absolute path to the virtualenv Python and to the project. The examples use
<code>/ABSOLUTE/PATH/pet-embroidery-mcp</code>; replace it.

~~~json
{
  "mcpServers": {
    "pet-embroidery": {
      "command": "/ABSOLUTE/PATH/pet-embroidery-mcp/.venv/bin/python",
      "args": ["-m", "app.mcp_server", "--stdio"],
      "env": {
        "PYTHONPATH": "/ABSOLUTE/PATH/pet-embroidery-mcp",
        "DATA_DIR": "/ABSOLUTE/PATH/pet-embroidery-mcp/data",
        "ALLOW_LOCAL_PATHS": "true",
        "PUBLIC_BASE_URL": "http://127.0.0.1:8000"
      }
    }
  }
}
~~~

Configuration file locations:

- Claude Desktop, macOS:
  <code>~/Library/Application Support/Claude/claude_desktop_config.json</code>
- Claude Desktop, Windows:
  <code>%APPDATA%\Claude\claude_desktop_config.json</code>
- Cursor, global: <code>~/.cursor/mcp.json</code>; project: <code>.cursor/mcp.json</code>
- Other clients: the same command / args / env triple.

Restart the client after editing. In STDIO mode <code>ALLOW_LOCAL_PATHS=true</code> is
convenient: you can pass <code>image_source: "/Users/me/Pictures/corgi.jpg"</code>
directly. Tool results still contain <code>http://127.0.0.1:8000/files/...</code> URLs,
so run the HTTP server too if you want to click previews, or set
<code>PUBLIC_BASE_URL</code> to wherever <code>/files</code> is reachable.

### Streamable HTTP instead of STDIO

~~~json
{
  "mcpServers": {
    "pet-embroidery": {
      "url": "https://your-host.example.com/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_API_AUTH_TOKEN"
      }
    }
  }
}
~~~

This works for clients with Streamable HTTP support (recent Claude Desktop/Code, Cursor,
and the MCP Inspector). Local development can use
<code>http://127.0.0.1:8000/mcp</code>.

---

## Custom GPT Actions

Custom GPT Actions and MCP are different transports, so the server exposes the same
eight capabilities as REST endpoints under <code>/api/v1/*</code> and ships a complete
OpenAPI schema at <code>/openapi.json</code>.

1. Make the server reachable over HTTPS (Cloudflare tunnel or a real host).
2. Create a GPT -> **Configure** -> **Actions** -> **Import from URL**.
3. Paste <code>https://your-host.example.com/openapi.json</code> and import.
4. Authentication: **API Key**, auth type **Bearer**, paste <code>API_AUTH_TOKEN</code>.
5. Add instructions along these lines:

~~~text
You are a pet embroidery consultant. First call listOptions (GET /api/v1/presets) to
show valid styles and formats. To get a photo, call createUploadSession and give the
user the studio_url. Then call startProject with asset_id, style_preset, max_colors,
stitch_style, outline_mode, output_format and width_mm. Poll getJobStatus until
status is completed; never claim a design exists before that. Report stitch count,
physical size, colour changes and linter warnings. For tweaks call reviseProject with
only the changed fields. Use edit_mode=refine_previous and prompt_delta for local edits
("make the collar blue"). For rollback, call listRevisions, then reviseProject with
base_revision_id set to the older revision. Export with exportBundle and give the
bundle_url.
~~~

REST endpoints (also listed in <code>/docs</code>):

| Method | Path | Mirrors MCP tool |
|---|---|---|
| GET | <code>/api/v1/presets</code> | list_style_presets_and_options |
| POST | <code>/api/v1/upload-sessions</code> | create_upload_session |
| POST | <code>/api/v1/projects</code> | start_embroidery_project |
| POST | <code>/api/v1/projects/{project_id}/revisions</code> | revise_embroidery_project |
| GET | <code>/api/v1/jobs/{job_id}</code> | get_job_status |
| GET | <code>/api/v1/projects/{project_id}/revisions</code> | list_project_revisions |
| POST | <code>/api/v1/projects/{project_id}/export</code> | export_embroidery_bundle |
| POST | <code>/api/v1/uploads</code> | multipart upload (asset_id for the model) |

---
## Example multi-turn conversation

The tool arguments below are exactly what a model should send. Suppose the user uploads
<code>corgi.jpg</code> through the signed studio link and the asset id is
<code>3f2a...9c</code>.

**Turn 1 - start**

~~~json
{
  "tool": "start_embroidery_project",
  "arguments": {
    "image_source": "3f2a...9c",
    "generation_mode": "ai_flat_patch",
    "style_preset": "flat_patch",
    "provider": "auto",
    "max_colors": 6,
    "stitch_style": "fill",
    "outline_mode": "satin_border",
    "output_format": "pes",
    "width_mm": 90.0,
    "auto_fit": true,
    "thread_brand": "brother"
  }
}
~~~

Response: <code>project_id=P1</code>, <code>revision_id=rev_1</code>,
<code>job_id=J1</code>, <code>stages_planned=["stage1","stage2","stage3"]</code>.

**Turn 2 - poll**

~~~json
{"tool": "get_job_status", "arguments": {"job_id": "J1"}}
~~~

When completed: <code>stages_executed=["stage1","stage2","stage3"]</code>,
<code>stitch_preview_url</code>, <code>embroidery_file_url</code>,
<code>thread_palette</code>, <code>linter_report</code> (for example
<code>4821 stitches, 97 x 88 mm, 5 colour changes, 0 warnings</code>).

**Turn 3 - fewer colours (no AI call)**

User: *"I love it, but 6 colours is too much. Make it 4."*

~~~json
{
  "tool": "revise_embroidery_project",
  "arguments": {
    "project_id": "P1",
    "base_revision_id": "rev_1",
    "max_colors": 4,
    "min_region_px": 60
  }
}
~~~

Response: <code>revision_id=rev_2</code>,
<code>stages_to_run=["stage2","stage3"]</code>,
<code>stages_reused=["stage1"]</code>. Say explicitly: *"I reused the existing
artwork, so no AI generation was billed."*

**Turn 4 - local edit (one AI call)**

User: *"Now make the collar blue and sharpen the ear tips."*

~~~json
{
  "tool": "revise_embroidery_project",
  "arguments": {
    "project_id": "P1",
    "base_revision_id": "rev_2",
    "prompt_delta": "make the collar blue and sharpen the ear tips",
    "edit_mode": "refine_previous",
    "max_colors": 4
  }
}
~~~

The new Stage 1 call edits the previous <code>stage1_art.png</code> instead of
regenerating the whole portrait. Stages: all three.

**Turn 5 - restyle**

User: *"Actually make it kawaii chibi."*

~~~json
{
  "tool": "revise_embroidery_project",
  "arguments": {
    "project_id": "P1",
    "base_revision_id": "rev_3",
    "style_preset": "kawaii_chibi",
    "edit_mode": "from_raw"
  }
}
~~~

**Turn 6 - tune the machine file only**

User: *"Use a triple-run outline and 0.5 mm density, export DST too."*

~~~json
{
  "tool": "revise_embroidery_project",
  "arguments": {
    "project_id": "P1",
    "base_revision_id": "rev_4",
    "outline_mode": "triple_run",
    "density_mm": 0.5,
    "output_format": "dst"
  }
}
~~~

Stages: <code>["stage3"]</code>. No AI, no re-quantization.

**Turn 7 - compare and roll back**

~~~json
{"tool": "list_project_revisions", "arguments": {"project_id": "P1"}}
~~~

The response includes each revision id, parent, changed_summary, stitch_count,
linter_warning_count and preview URLs. To return to the 6-colour flat patch and export
two formats:

~~~json
{
  "tool": "revise_embroidery_project",
  "arguments": {
    "project_id": "P1",
    "base_revision_id": "rev_1",
    "max_colors": 6
  }
}
~~~

Then:

~~~json
{
  "tool": "export_embroidery_bundle",
  "arguments": {
    "project_id": "P1",
    "revision_id": "rev_8",
    "formats": ["pes", "dst", "jef"]
  }
}
~~~

The ZIP contains <code>design.pes</code>, <code>design.dst</code>,
<code>design.jef</code>, <code>stitch_preview.png</code>,
<code>stage2_clean.png</code>, <code>worksheet.html</code>,
<code>worksheet.json</code> and <code>metadata.json</code>.

To debug the exact Stage-1 prompt through MCP without any AI call:

~~~json
{
  "tool": "preview_embroidery_prompt",
  "arguments": {
    "style_preset": "flat_patch",
    "prompt_delta": "make the collar blue"
  }
}
~~~

The response contains the fully composed prompt, its character count and the preset display
name; <code>direct_posterize</code> returns an empty prompt with a note that no image model runs.

---

## REST API quick reference

All examples assume <code>API_AUTH_TOKEN</code> unset for brevity. Add
<code>-H "Authorization: Bearer TOKEN"</code> when it is set.

**Upload**

~~~bash
curl -s -F "file=@corgi.jpg" http://127.0.0.1:8000/api/v1/uploads
~~~

~~~json
{"asset_id":"3f2a...9c","filename":"corgi.jpg","mime":"image/png",
 "url":"http://127.0.0.1:8000/files/assets/....png","width":1200,"height":1200}
~~~

**Start**

~~~bash
curl -s -X POST http://127.0.0.1:8000/api/v1/projects \
  -H "Content-Type: application/json" \
  -d '{"image_source":"3f2a...9c","provider":"lk888","max_colors":6,
       "stitch_style":"fill","outline_mode":"satin_border",
       "output_format":"pes","width_mm":90}'
~~~

**Poll**

~~~bash
curl -s http://127.0.0.1:8000/api/v1/jobs/JOB_ID | python -m json.tool
~~~

**Revise**

~~~bash
curl -s -X POST http://127.0.0.1:8000/api/v1/projects/PROJECT_ID/revisions \
  -H "Content-Type: application/json" \
  -d '{"base_revision_id":"rev_1","max_colors":4}'
~~~

**Export**

~~~bash
curl -s -X POST http://127.0.0.1:8000/api/v1/projects/PROJECT_ID/export \
  -H "Content-Type: application/json" \
  -d '{"revision_id":"latest","formats":["pes","dst"]}'
~~~

**Signed upload link**

~~~bash
curl -s -X POST http://127.0.0.1:8000/api/v1/upload-sessions \
  -H "Content-Type: application/json" \
  -d '{"note":"corgi photo"}'
~~~

---

## Outputs and caching semantics

Each revision lives in <code>data/projects/PROJECT_ID/rev_N/</code>:

~~~text
stage1_art.png          AI stylized artwork (skipped for direct_posterize)
stage1_art_prompt.txt    exact composed prompt (reproducibility / debugging)
stage2_clean.png         transparent, hard-edged, <= max_colors colours
design.pes|dst|jef|...   machine stitch files
stage3_preview.png       stitch simulation rendered from the real stitch file
worksheet.html           printable production sheet with thread order
worksheet.json           machine-readable worksheet + linter data
~~~

The planner is pure and tested: <code>diff_and_plan_stages(parent, new, force)</code>
returns a <code>StagePlan</code> with <code>stages</code>, <code>reasons</code>,
<code>changed_fields</code> and <code>reused_stages</code>. Both the REST response and
the MCP response include <code>stages_to_run</code>/<code>stages_reused</code>, and the
completed job includes <code>stages_executed</code>/<code>reused_from_revision_id</code>.

Branching is first-class: <code>base_revision_id</code> can name any revision. The new
revision points at that parent and reuses its artifacts; the project's
<code>latest_revision_id</code> moves forward without deleting history.

---

## Physical linter

Every generated stitch file is read back with pyembroidery. The linter reports:

- stitch count, jump count, trim count, colour changes
- exact physical width and height in millimetres
- estimated sewing minutes
- warnings:
  - <code>hoop_overflow</code> - design exceeds <code>hoop_size_mm</code>
  - <code>too_dense</code> - more than 25,000 stitches
  - <code>too_sparse</code> - fewer than 300 stitches
  - <code>too_many_color_changes</code> - more than 8
  - <code>high_jump_count</code> - more than 30 jumps
  - <code>width_mismatch</code> - transparent margins made the sewn width differ from the request

Warnings include a concrete suggestion (raise <code>min_region_px</code>, reduce
<code>max_colors</code>, enlarge the hoop, and so on). The HTML worksheet embeds the
stitch preview, thread order with codes and area percentages, dimensions, estimated
time and all warnings; it prints cleanly on A4/Letter.

---

## Tests

~~~bash
pytest -v
~~~

The suite (18 tests) verifies:

- Stage 2 respects the colour budget, produces a transparent background, removes every
  connected region below <code>min_region_px</code>, snaps to real thread codes and is
  byte-deterministic for the same input.
- Revision caching: <code>rev_2</code> (colour count) skips Stage 1; <code>rev_3</code>
  (stitch settings) executes only Stage 3 and reuses the exact Stage 2 PNG;
  <code>rev_4</code> branches from <code>rev_1</code> without touching history. Stage 1
  is monkeypatched to explode if it is called when it should have been reused.
- Direct posterize never runs Stage 1, then reuses Stage 2 for stitch-only changes.
- End-to-end API upload -> start -> background job -> poll -> revise -> export ZIP, with
  the PES read back by pyembroidery.
- All 9 MCP tools register, the UI resource is readable, and a raw Streamable HTTP
  <code>initialize</code> + <code>tools/list</code> handshake works.
- Bearer auth, signed upload tokens and path/error handling.

---

## Troubleshooting

**<code>zigzag: command not found</code> or the design says
<code>fallback-pyembroidery</code>.** ZigZag is not on <code>PATH</code>. Install it and
set <code>ZIGZAG_BIN</code>; or keep the fallback, which produces valid files. Check the
server log line <code>stage3: engine=...</code>.

**Every API call returns 401.** <code>API_AUTH_TOKEN</code> is set. Send
<code>Authorization: Bearer ...</code>, or clear the variable for local development.
The Studio will show a token bar when it receives a 401.

**Uploaded photo is not visible in ChatGPT.** <code>PUBLIC_BASE_URL</code> still points
at localhost. Set it to the exact public tunnel URL and restart. Upload links are
absolute.

**ChatGPT rejects the MCP URL.** It must be HTTPS and end in <code>/mcp</code>. Confirm
with <code>curl -i https://your-host/mcp</code> (expect a 4xx/JSON method error, not a
connection failure). Free quick-tunnel URLs expire when the process exits.

**Background removal eats the pet or leaves the floor.** AI artwork with a clean white
background works best with <code>auto_white</code>. For real photos use
<code>bg_removal: "rembg"</code> (install the <code>rembg</code> extra) and keep
<code>min_region_px</code> at 45-80.

**Hoop overflow warning.** With <code>auto_fit=true</code> (default), Stage 3 preserves the
artwork aspect ratio and scales the design to at most 92% of the selected hoop, so a tall
portrait is fitted before digitizing. Set <code>auto_fit=false</code> to keep the exact
<code>width_mm</code>; an oversized result then carries a <code>hoop_overflow</code> warning.

**Too many jumps.** Raise <code>min_region_px</code> or lower <code>max_colors</code>;
the preview draws jumps as dashed terracotta lines so you can see where they come from.

**OpenCV import error on a server.** Install the headless extra and the system
<code>libglib2.0-0</code> package (already in the Dockerfile).

**Windows paths.** Use forward slashes or escaped backslashes in JSON configs, and
<code>.venv\Scripts\python.exe</code> as the command.

---

## Security and deployment notes

- All data stays on the machine: SQLite plus files under <code>DATA_DIR</code>.
- <code>/files</code> resolves paths and rejects traversal outside <code>DATA_DIR</code>.
- Signed upload tokens are HMAC-SHA256, single-purpose (uploads only) and expire.
- <code>ALLOW_LOCAL_PATHS</code> is a local convenience, not a public feature. Set it
  to <code>false</code> for any tunneled deployment.
- Remote image URLs are fetched server-side with a size cap. If the server is exposed
  to untrusted users, front it with your own egress policy; this project intentionally
  does not implement an SSRF allow-list because it is a local creative tool.
- The public MCP app disables the SDK's localhost-only DNS-rebinding guard so tunnels can
  connect. Therefore a public deployment must set <code>API_AUTH_TOKEN</code>.
- AI provider calls are made only by Stage 1. Stage 2/3 and direct posterize are fully
  local and never send the photo anywhere.

---

## Project layout

~~~text
pet-embroidery-mcp/
  pyproject.toml
  .env.example
  Dockerfile
  docker-compose.yml
  README.md
  app/
    config.py                 Pydantic Settings
    db.py                     SQLite schema + CRUD
    models.py                 Pydantic configs, revision tree, linter schemas
    prompts/presets.py        5 pet embroidery prompts + compose_prompt()
    providers/                base + lk888 + gemini + openai + fal + registry
    pipeline/
      stage1_stylize.py       AI stylization and refinement
      stage2_quantize.py      BG key, bilateral filter, CIELAB K-Means, speck merge, snapping
      stage3_digitize.py      ZigZagAdapter, fallback digitizer, preview, linter, worksheet
      palettes.py             Brother / DMC / Madeira thread tables + CIELAB nearest
      orchestrator.py         diff_and_plan_stages + async stage DAG
    workers/job_runner.py     async queue + progress
    services.py               shared service layer (storage, ingestion, revisions, export)
    mcp_server.py             9 MCP tools, UI resource, STDIO entrypoint
    main.py                   FastAPI app, /mcp mount, /api/v1, /files, /studio, auth
  static/widget/embroidery-studio.html
  tests/
    test_stage2_quantize.py
    test_pipeline_revisions.py
    test_api_and_mcp.py
~~~

---

## License

MIT. Thread colour tables are curated reference subsets; always verify the exact thread
code against your spool and test-sew a scrap before committing a gift to the machine.
