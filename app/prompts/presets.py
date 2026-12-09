"""Curated pet-portrait prompt library for embroidery-safe AI stylization.

Every preset is written for a *digitizer*, not for a painter: flat colour
regions, hard edges, no gradients, no soft shadows, no anti-aliased blends,
and a pure white background so Stage 2 can key it out deterministically.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


GLOBAL_EMBROIDERY_CONSTRAINTS = """HARD EMBROIDERY CONSTRAINTS (non-negotiable):
- Flat, solid colour fills only. Zero gradients, zero airbrush, zero soft shadows,
  zero glow, zero transparency and zero photographic texture.
- Hard, crisp boundaries between colour regions - each region must become one
  connected embroidery colour block.
- At most the stated number of distinct colours (pure white background excluded);
  every colour must be a realistic thread colour.
- No text, no letters, no numbers, no watermark, no signature, no frame unless the
  preset explicitly asks for one.
- Isolated subject on a pure #FFFFFF background with a clean margin; no background
  scenery, no floor, no props touching the subject.
- Preserve species, ear shape, eye expression, muzzle shape and the pet's distinct
  coat markings. The result must be instantly recognisable as this specific pet.
- Shapes must stay chunky enough to sew: minimum feature roughly 3 mm wide at a
  90 mm embroidery width. Avoid single-pixel whiskers, hair strands, gradients in
  the eyes and tiny jewellery.
- Front-facing or three-quarter portrait, centred, symmetrical enough to hoop.
"""

NEGATIVE_PROMPT = """AVOID: photorealistic rendering, 3D render, CGI, oil painting texture,
watercolour washes, sketchy hatching, cross-hatching, stippling, noise, JPEG artifacts,
blurred edges, feathered fur, semi-transparent overlays, drop shadows, vignette,
background gradients, multiple pets, human hands, collars with tiny text, asymmetry
that breaks the hoop, cropped ears, extra limbs, duplicated eyes, deformed muzzle.
"""


@dataclass(frozen=True)
class StylePreset:
    id: str
    name: str
    summary: str
    prompt: str
    name_zh: str = ""
    summary_zh: str = ""
    max_colors: int = 6
    stitch_style: str = "fill"
    outline_mode: str = "satin_border"
    tags: tuple[str, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "name_zh": self.name_zh or self.name,
            "summary": self.summary,
            "summary_zh": self.summary_zh or self.summary,
            "prompt": self.prompt,
            "recommended": {
                "max_colors": self.max_colors,
                "stitch_style": self.stitch_style,
                "outline_mode": self.outline_mode,
            },
            "tags": list(self.tags),
        }


STYLE_PRESETS: dict[str, StylePreset] = {
    "korean_soft": StylePreset(
        id="korean_soft",
        name="Korean Soft",
        name_zh="韩系柔绘",
        summary="Gentle Korean stationery-style portrait, identity-faithful, outline-free pastel blocks.",
        summary_zh="韩系文具插画风：忠实还原宠物原貌，无勾边，柔和粉彩色块。",
        max_colors=6,
        stitch_style="fill",
        outline_mode="none",
        tags=("korean", "soft", "no-outline", "cute"),
        prompt="""Two images may be provided. IMAGE 1 is the pet source photo; IMAGE 2 (when present)
is the style reference. TASK: redraw the pet from IMAGE 1 in a gentle Korean stationery
illustration style (borrow line quality, palette and softness from IMAGE 2 when present).
IDENTITY (from the source photo only): keep the pet's real species, natural proportions,
real head and ear shape, real eye shape and expression, true coat colours and every
distinctive marking - do not chibi-fy, do not enlarge the head, do not change markings;
the pet must remain recognisably itself.
STYLE: soft Korean pastel illustration - warm apricot-cream base coat, milky ivory highlights,
soft blush accents on cheeks and inner ears, gentle cocoa for ears and paws, small flat
black eyes with one white catchlight each. The style may borrow delicate accent colours
(sky blue, soft navy, muted brown) from the style reference where they clarify the design.
ABSOLUTELY NO OUTLINE: no contour stroke, no border line, no dark edge around the
silhouette or any colour shape; flat colour blocks meet edge to edge, outline-free like
watercolour-paper illustration. Flat shapes only, no gradients, no shading, no texture;
every colour region large and clean enough to embroider. Pure flat white background with
generous margin. Sweet, gentle, airy Korean cute style.""",
    ),
    "flat_patch": StylePreset(
        id="flat_patch",
        name="Flat Patch",
        name_zh="平涂布贴",
        summary="Bold applique-style pet portrait in 4-6 solid colours with a thick clean contour.",
        summary_zh="4–6 个纯色块的布贴风宠物肖像，轮廓粗净，适合新手。",
        max_colors=6,
        stitch_style="fill",
        outline_mode="satin_border",
        tags=("beginners", "applique", "bold", "classic"),
        prompt="""Create a flat applique-style embroidery patch of the pet in the reference photo.
Treat it like a die-cut felt patch: 4-6 large, solid, clearly separated colour blocks that
map directly to thread spools. Simplify the fur into bold graphic fur blocks rather than
individual hairs. Use one warm mid-tone for the main coat, one lighter tone for highlights
and muzzle, one darker tone for ears, paws and shadow shapes, plus black and white for the
eyes, nose and small markings. Draw a thick, even, dark contour around the whole silhouette
and around the eye and nose shapes. The contour must be smooth and closed, suitable for a
satin-stitch border. Eyes are simple flat almond or round shapes with one clean catch-light
dot each; no gradient irises. Keep the head large in frame with ears fully visible, and keep
a generous white margin. Style: modern pet-portrait sticker, vector-like, confident shapes,
high contrast, no shading. Finish with the pure white background and nothing else.""",
    ),
    "minimal_lineart": StylePreset(
        id="minimal_lineart",
        name="Minimal Line Art",
        name_zh="极简线稿",
        summary="One-colour continuous line portrait for running-stitch or redwork embroidery.",
        summary_zh="单色等宽线稿，适合单线跑针或红线绣，针数少、速度快。",
        max_colors=2,
        stitch_style="contour",
        outline_mode="single_run",
        tags=("lineart", "minimal", "redwork", "fast-stitch"),
        prompt="""Create a single-colour minimal line-art portrait of the pet in the reference photo,
designed for one-colour running-stitch embroidery. Use only uniform-thickness black lines
on a pure white background: no fills, no grey shading, no hatching, no stippling, no halftone.
The line weight must be consistent and heavy enough to sew (about 1.5-2 mm at a 90 mm design
width). Build the portrait from a small number of confident, continuous or semi-continuous
curves: one outline for the head and ears, two or three internal curves describing the eyes,
nose, muzzle and the strongest coat markings. Preserve the pet's exact ear shape, eye
expression and distinctive markings through line placement only. Leave breathing room
between lines so the running stitch never overlaps itself. Avoid fur texture marks, whisker
clusters and any detail thinner than the main line weight. The result should read clearly
at 5 cm wide: elegant, graphic, almost like a one-line tattoo or a rubber stamp.""",
    ),
    "vintage_badge": StylePreset(
        id="vintage_badge",
        name="Vintage Badge",
        name_zh="复古徽章",
        summary="Retro crest with a circular satin-friendly border and up to 6 muted thread colours.",
        summary_zh="圆形或盾形复古徽章，粗边框，最多 6 个低饱和线色。",
        max_colors=6,
        stitch_style="fill",
        outline_mode="satin_border",
        tags=("badge", "retro", "patch", "gift"),
        prompt="""Design a vintage embroidered badge of the pet in the reference photo.
Composition: a perfect circle (or a compact shield) centred on a pure white background.
Inside the badge, the pet's head is centred and fills roughly two thirds of the circle,
facing forward with both ears visible. Add a bold, even border ring around the badge,
thick enough to be sewn as a satin stitch, plus one thin inner ring for structure.
Use at most 6 muted retro thread colours: aged cream, deep forest green, dusty rust,
mustard ochre, charcoal and warm off-white. Flat graphic shapes only, screen-print
style posterisation with hard edges; no gradients, no textures, no distress overlay,
no fine engraving lines. Keep all internal details chunky and readable. No text, no
banner, no stars unless they are large solid shapes. The badge must be symmetrical
enough to hoop and sew as a patch, with generous white margin around the outer ring.""",
    ),
    "kawaii_chibi": StylePreset(
        id="kawaii_chibi",
        name="Kawaii Chibi",
        name_zh="可爱 Q 版",
        summary="Cute chibi proportions, big clean colour blocks and a thick dark outline.",
        summary_zh="Q 版比例、大块纯色、粗深色描边，适合送礼和儿童。",
        max_colors=6,
        stitch_style="fill",
        outline_mode="satin_border",
        tags=("cute", "chibi", "gift", "kids"),
        prompt="""Turn the pet in the reference photo into a kawaii chibi embroidery design.
Use cute, rounded proportions: an oversized head, small compact body, shortened paws and
large expressive eyes. Keep the pet's species, ear shape and coat colours unmistakable so
the owner still recognises their animal. Use 5-6 solid pastel or saturated thread colours,
each as one clean shape, with a thick dark outline around the body and around every major
colour block. Eyes are big flat ovals with two large white catch-lights, no gradients.
Add at most one simple accessory that the pet actually wears in the photo (collar, bandana
or bow); simplify it to one or two solid colours and remove tiny tags or text. No blush
gradients - use a single flat blush shape if desired. Compose on a pure white background
with a soft, even white margin. Style: sticker sheet, flat vector, thick contour, cheerful
and highly stitchable; avoid thin limbs, individual fur strands and busy patterns.""",
    ),
    "painterly_thread_blocks": StylePreset(
        id="painterly_thread_blocks",
        name="Painterly Thread Blocks",
        name_zh="线绘色块",
        summary="Layered directional colour bands with hard boundaries for tatami thread painting.",
        summary_zh="分层方向性硬边色带，适合多角度榻榻米填充的线绘风格。",
        max_colors=8,
        stitch_style="fill",
        outline_mode="satin_border",
        tags=("thread-painting", "detailed", "realistic", "advanced"),
        prompt="""Create a thread-painting style embroidery design of the pet in the reference photo.
Build the portrait from layered, directional flat colour bands that follow the anatomy of
the fur - each band is a solid thread colour with a hard, crisp boundary, no soft airbrush
blending. Use 7-8 neighbouring thread tones to suggest volume and light across the coat,
but keep every zone as one flat colour region that can be filled with a single tatami
angle. Group colours into clearly separated shapes; no isolated single pixels and no
hairline streaks. Keep the strongest facial features - eye shape, nose, muzzle line and
ear silhouette - accurate and bold. Background stays pure #FFFFFF. Add a clean dark contour
around the full silhouette only, not around every band. Style: contemporary thread painting,
layered paper cut feel, high contrast, readable from one metre away. Avoid gradients,
blurred transitions, fur noise and any photographic lighting.""",
    ),
}

PAINTERLY_DEFAULT_PROMPT = """IDENTITY LOCK - use the pet in the reference photo as the only identity anchor:
preserve its exact species/breed, head shape, ear shape and position, eye colour and shape, nose,
muzzle, fur colours and every distinctive marking. Do not idealise, recolour or invent markings.
Keep the head perfectly frontal: both eyes look straight at the viewer, both ear tips are visible,
no profile and no head turn.

SOUL AND ACTION - read this pet's expression, posture and personality from the photo, then freeze
one vivid, characteristic moment. Predict what this particular animal would naturally do next
(for example a curious paw-lift, a head tilt, a mid-pounce, a pleased squint or a demanding stare)
and stage that action subtly so the frontal face and silhouette stay almost identical to the
reference. The action must reveal its temperament, not change its identity.

STYLE - painterly thread blocks: 7-8 neighbouring flat thread tones, hard-edged directional colour
bands following the fur, one clean dark contour around the silhouette and the major facial
features, flat eyes with a single catchlight each. Pure white background, generous white margin,
centred composition, full head and both ear tips inside the frame. A single simple prop (a feather,
a leaf) is allowed only if it clarifies the action and is itself a flat, stitchable shape.
Embroidery-safe: every colour region large enough to stitch, no isolated pixels, no hairline
streaks. No gradients, airbrush, photo texture, keychain, hand, cord, fabric, background pattern
or lettering."""

GENERATION_MODES: dict[str, dict[str, Any]] = {
    "ai_flat_patch": {
        "id": "ai_flat_patch",
        "name": "AI 风格化（预设）",
        "description": "用精选的刺绣安全预设调用图像提供商，然后量化和数字化。",
        "runs_stage1": True,
    },
    "ai_custom_prompt": {
        "id": "ai_custom_prompt",
        "name": "AI 风格化（自定义提示词）",
        "description": "与预设模式相同，但由 custom_prompt / prompt_delta 控制画面方向。",
        "runs_stage1": True,
    },
    "ai_planned": {
        "id": "ai_planned",
        "name": "AI 规划先行（自动线色/针法）",
        "description": "先分析原图自动推荐真实线色与针法，锁定调色板后再生图，出稿前做视觉校验。",
        "runs_stage1": True,
    },
    "direct_posterize": {
        "id": "direct_posterize",
        "name": "直接海报化（不调用 AI）",
        "description": "完全跳过付费 AI：对原图抠背景后做算法海报化。",
        "runs_stage1": False,
    },
}


def get_preset(preset_id: str) -> StylePreset:
    return STYLE_PRESETS.get(preset_id or "", STYLE_PRESETS["korean_soft"])


def locked_palette_section(thread_plan: dict[str, Any] | None) -> str:
    """Instruction block that pins Stage-1 output to the planned real thread colours."""
    if not thread_plan or not thread_plan.get("palette"):
        return ""
    lines = []
    for rec in thread_plan["palette"]:
        hex_val = rec.get("thread_hex") or rec.get("cluster_hex")
        name = rec.get("thread_name") or "thread"
        code = rec.get("thread_code") or ""
        role = rec.get("role") or "mid"
        lines.append(f"- {hex_val}  {name} ({code})  role={role}")
    palette_block = "\n".join(lines)
    return f"""LOCKED THREAD PALETTE (plan-first, non-negotiable):
The artwork MUST be composed of EXACTLY these flat thread colours and no others:
{palette_block}

COLOUR AUTHORITY: this palette OVERRIDES every other colour instruction in this prompt,
including any hues, pastels or colour names suggested by the style description above.
Reproduce the pet's true coat colours using ONLY the threads listed here.

RULES:
1. Use ONLY the hex colours listed above as solid flat regions. Do not invent intermediate
   hues, tints, gradients or anti-aliased blends between them.
2. Respect the roles: base = main coat, highlight = light areas, shadow = dark areas.
3. Every colour region must be a single clean shape large enough to embroider.
4. Background stays pure #FFFFFF (it is not part of the palette).
5. The downstream digitizer will snap to these exact threads; any off-palette colour is a defect."""


def compose_prompt(
    preset: str,
    custom_prompt: str = "",
    prompt_delta: str = "",
    edit_mode: str = "from_raw",
    thread_plan: dict[str, Any] | None = None,
) -> str:
    """Compose the final Stage-1 instruction.

    from_raw         -> full preset prompt, used with the original pet photo.
    refine_previous  -> edit the previous stage1 artwork with a local delta, while
                        still using the original photo for identity reference.
    """

    chosen = get_preset(preset)
    custom = (custom_prompt or "").strip()
    delta = (prompt_delta or "").strip()
    locked = locked_palette_section(thread_plan)
    if not custom and edit_mode != "refine_previous" and chosen.id == "painterly_thread_blocks":
        custom = PAINTERLY_DEFAULT_PROMPT

    if edit_mode == "refine_previous":
        change = delta or custom or "Refine the artwork while keeping it embroidery-safe."
        return f"""REFINEMENT TASK - EDIT THE PROVIDED PREVIOUS ARTWORK.

You are given the previous embroidery-ready artwork and (when available) the original pet photo
for identity reference. Apply ONLY the requested change:

REQUESTED CHANGE:
{change}

RULES FOR THIS EDIT:
1. Preserve the existing composition, pose, canvas framing, colour count and art style.
2. Change only the region or attribute named above. Do not restyle the whole animal.
3. Keep every edited shape flat, solid and thick enough to embroider; merge small details
   into the surrounding colour block instead of adding new tiny regions.
4. Keep the background pure #FFFFFF, keep the same silhouettes and keep the pet recognisable.
5. Do not add text, frames, props, gradients or soft shading.

BASE STYLE REMINDER ({chosen.name}):
{chosen.prompt}

{locked}

{GLOBAL_EMBROIDERY_CONSTRAINTS}
{NEGATIVE_PROMPT}
"""

    sections = [
        f"TASK: {chosen.name.upper()} EMBROIDERY ARTWORK OF THE PET IN THE REFERENCE PHOTO.",
        chosen.prompt,
    ]
    if custom:
        sections.append(f"ADDITIONAL ART DIRECTION FROM THE USER (must stay embroidery-safe):\n{custom}")
    if delta:
        sections.append(f"ACCENT / DETAIL TO EMPHASISE: {delta}")
    if locked:
        sections.append(locked)
    sections.append(GLOBAL_EMBROIDERY_CONSTRAINTS)
    sections.append(NEGATIVE_PROMPT)
    budget = (thread_plan or {}).get("max_colors") or chosen.max_colors
    sections.append(
        f"COLOUR BUDGET: at most {budget} distinct flat colours excluding pure white."
    )
    return "\n\n".join(sections)


def describe_presets() -> list[dict[str, Any]]:
    return [preset.as_dict() for preset in STYLE_PRESETS.values()]
