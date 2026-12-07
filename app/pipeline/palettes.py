"""Built-in thread colour tables and CIELAB nearest-thread snapping.

The tables are curated subsets of common Brother, DMC and Madeira ranges - enough
for pet portraits without turning the design into a 100-colour thread painting.
Values are sRGB hex colours as published for the respective thread lines.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

import numpy as np

# (code, name, hex)
BROTHER_THREADS: tuple[tuple[str, str, str], ...] = (
    ("001", "White", "#FFFFFF"),
    ("002", "Black", "#000000"),
    ("003", "Sun Yellow", "#F4D03F"),
    ("004", "Pumpkin", "#F39C12"),
    ("005", "Red", "#C0392B"),
    ("006", "Pink", "#F1948A"),
    ("007", "Purple", "#8E44AD"),
    ("008", "Royal Blue", "#2E4A9E"),
    ("009", "Light Blue", "#85C1E9"),
    ("010", "Emerald Green", "#229954"),
    ("011", "Light Green", "#A9DFBF"),
    ("012", "Brown", "#8B5A2B"),
    ("013", "Dark Brown", "#4E342E"),
    ("014", "Gray", "#95A5A6"),
    ("015", "Charcoal", "#34495E"),
    ("016", "Ivory", "#FFF8E7"),
    ("017", "Navy", "#1B2631"),
    ("018", "Gold", "#D4AC0D"),
    ("019", "Burgundy", "#7B241C"),
    ("020", "Peach", "#F5CBA7"),
    ("021", "Lavender", "#D2B4DE"),
    ("022", "Teal", "#148F77"),
    ("023", "Olive", "#7D6608"),
    ("024", "Rust", "#A04000"),
    ("025", "Camel", "#C19A6B"),
    ("026", "Mint", "#ABEBC6"),
    ("027", "Coral", "#EC7063"),
    ("028", "Sky", "#5DADE2"),
    ("029", "Plum", "#6C3483"),
    ("030", "Mustard", "#B7950B"),
    ("031", "Sand", "#E8D5B7"),
    ("032", "Chocolate", "#5D4037"),
    ("033", "Graphite", "#566573"),
    ("034", "Cream", "#FAF0D7"),
    ("035", "Rose", "#D98880"),
    ("036", "Forest", "#1E5631"),
    ("037", "Turquoise", "#1ABC9C"),
    ("038", "Apricot", "#F0B27A"),
    ("039", "Silver", "#BDC3C7"),
    ("040", "Copper", "#B87333"),
)

DMC_THREADS: tuple[tuple[str, str, str], ...] = (
    ("BLANC", "White", "#FFFFFF"),
    ("310", "Black", "#000000"),
    ("321", "Red", "#C72B3B"),
    ("326", "Rose Deep", "#B03A48"),
    ("334", "Baby Blue", "#7BA7CC"),
    ("340", "Blue Violet", "#ADA7C9"),
    ("347", "Salmon Dark", "#C44D4D"),
    ("349", "Coral Dark", "#C43B3B"),
    ("352", "Coral Light", "#F5A08C"),
    ("400", "Mahogany", "#A0522D"),
    ("413", "Pewter", "#7F8C8D"),
    ("415", "Pearl Gray", "#C8C8C8"),
    ("433", "Brown", "#8B5A2B"),
    ("434", "Brown Light", "#A9744F"),
    ("437", "Tan", "#D9B382"),
    ("451", "Shell Gray", "#9E8B8B"),
    ("500", "Green Dark", "#2F4F3A"),
    ("501", "Green Blue", "#3D6B5A"),
    ("503", "Blue Green", "#8FBCBB"),
    ("550", "Violet Dark", "#5B2C6F"),
    ("552", "Violet", "#803B9C"),
    ("553", "Violet Light", "#A66BBE"),
    ("580", "Olive Dark", "#6B6B2A"),
    ("597", "Turquoise", "#5DA9A4"),
    ("611", "Drab Brown", "#7A6A4F"),
    ("612", "Drab Light", "#C2B280"),
    ("613", "Drab Pale", "#E4DCC8"),
    ("632", "Desert Sand", "#C9A88A"),
    ("640", "Beige Gray Dark", "#8A7F70"),
    ("644", "Beige Gray Light", "#D8D0C0"),
    ("646", "Charcoal", "#4A4A4A"),
    ("666", "Christmas Red", "#D6293A"),
    ("676", "Old Gold Light", "#E4C27A"),
    ("680", "Old Gold Dark", "#B8860B"),
    ("699", "Green", "#1E6B3A"),
    ("700", "Green Bright", "#2E8B57"),
    ("701", "Green Light", "#3FA34D"),
    ("703", "Chartreuse", "#8DB600"),
    ("704", "Chartreuse Bright", "#A8C545"),
    ("720", "Orange Spice", "#D2691E"),
    ("721", "Orange Spice Light", "#E9967A"),
    ("725", "Topaz", "#F0A030"),
    ("726", "Topaz Light", "#F7C948"),
    ("729", "Old Gold Medium", "#D4A017"),
    ("738", "Tan Very Light", "#E6D5B8"),
    ("739", "Tan Ultra Light", "#F2E8D5"),
    ("743", "Yellow Medium", "#F7D117"),
    ("744", "Yellow Pale", "#FFF0A0"),
    ("745", "Yellow Light Pale", "#FFE9B8"),
    ("754", "Peach Light", "#F2C6A0"),
    ("758", "Terra Cotta Light", "#D98E73"),
    ("760", "Salmon", "#D97C7C"),
    ("775", "Baby Blue Very Light", "#D6EAF8"),
    ("776", "Pink Medium", "#F2A6B3"),
    ("780", "Topaz Ultra Dark", "#8A5A00"),
    ("781", "Topaz Dark", "#A66B00"),
    ("797", "Royal Blue", "#1F3A93"),
    ("798", "Delft Blue", "#2E5FA3"),
    ("799", "Delft Blue Medium", "#5B84C4"),
    ("800", "Delft Blue Pale", "#C6D9F0"),
    ("801", "Coffee Brown Dark", "#5A3A22"),
    ("814", "Garnet Dark", "#7B1F2B"),
    ("815", "Garnet Medium", "#8E2434"),
    ("816", "Garnet", "#9B2A3A"),
    ("817", "Venetian Red", "#B03A3A"),
    ("818", "Baby Pink", "#F7C6C7"),
    ("819", "Baby Pink Light", "#FBE0E0"),
    ("820", "Royal Blue Very Dark", "#1A2A5E"),
    ("822", "Beige Gray Light", "#E8E0D0"),
    ("823", "Navy Blue Dark", "#1B2A4A"),
    ("824", "Blue Very Dark", "#21407A"),
    ("825", "Blue Dark", "#2E5A8A"),
    ("826", "Blue Medium", "#4A7BA7"),
    ("828", "Blue Ultra Very Light", "#D4E6F1"),
    ("829", "Olive Very Dark", "#5A5A2A"),
    ("830", "Olive Dark", "#6E6E3A"),
    ("831", "Olive Medium", "#8A8A4A"),
    ("832", "Olive Light", "#A8A85A"),
    ("833", "Olive Very Light", "#C8C88A"),
    ("838", "Beige Brown Very Dark", "#4A3A2A"),
    ("839", "Beige Brown Dark", "#5A4632"),
    ("840", "Beige Brown Medium", "#7A6248"),
    ("841", "Beige Brown Light", "#A88E70"),
    ("842", "Beige Brown Very Light", "#D8C8B0"),
    ("844", "Beige Gray Ultra Dark", "#3A3A3A"),
    ("869", "Hazel Nut Brown Very Dark", "#3E2A1A"),
    ("898", "Coffee Brown Very Dark", "#3A2418"),
    ("900", "Burnt Orange Dark", "#A33A00"),
    ("904", "Parrot Green Very Dark", "#1E4A1E"),
    ("906", "Parrot Green Medium", "#3E8A2A"),
    ("907", "Parrot Green Light", "#7AC74F"),
    ("936", "Avocado Very Dark", "#3A4A1A"),
    ("986", "Forest Green Very Dark", "#1E3A1E"),
    ("987", "Forest Green Dark", "#2A5A2A"),
    ("988", "Forest Green Light", "#4A8A4A"),
    ("989", "Forest Green Light", "#6AAA6A"),
    ("3345", "Hunter Green Dark", "#1E4A2A"),
    ("3346", "Hunter Green", "#3A7A4A"),
    ("3347", "Yellow Green Medium", "#6A9A3A"),
    ("3348", "Yellow Green Light", "#B8D88A"),
    ("3362", "Pine Green Dark", "#2A4A3A"),
    ("3363", "Pine Green Medium", "#3A6A4A"),
    ("3364", "Pine Green Light", "#7AA88A"),
    ("3721", "Shell Pink Dark", "#A8505A"),
    ("3722", "Shell Pink Medium", "#BC6A72"),
    ("3726", "Antique Mauve Dark", "#8A5A6A"),
    ("3727", "Antique Mauve Light", "#D8A8B0"),
    ("3776", "Mahogany Light", "#B05A32"),
    ("3778", "Terra Cotta Light", "#D98A78"),
    ("3799", "Pewter Very Dark", "#3A3A42"),
    ("3843", "Electric Blue", "#1F6FA8"),
    ("3844", "Bright Turquoise Dark", "#0E7A8A"),
    ("3845", "Bright Turquoise Medium", "#12A8B0"),
    ("3846", "Bright Turquoise Light", "#4AD0D0"),
    ("3852", "Straw Very Dark", "#B08A2A"),
    ("3853", "Autumn Gold", "#E0A030"),
    ("3854", "Autumn Gold Light", "#F0C060"),
    ("3855", "Autumn Gold Pale", "#F7E0A0"),
    ("3865", "Winter White", "#FBF6EC"),
)

MADEIRA_THREADS: tuple[tuple[str, str, str], ...] = (
    ("1000", "White", "#FFFFFF"),
    ("1001", "Cream", "#FBF2D5"),
    ("1005", "Black", "#000000"),
    ("1010", "Ivory", "#FFF8E7"),
    ("1011", "Silver", "#C0C0C0"),
    ("1012", "Pearl Gray", "#D8D8D8"),
    ("1013", "Gray", "#8A8A8A"),
    ("1014", "Charcoal", "#3C3C3C"),
    ("1020", "Peach", "#F5C6A0"),
    ("1021", "Apricot", "#F0B070"),
    ("1022", "Coral", "#E87070"),
    ("1023", "Salmon", "#D86A6A"),
    ("1024", "Rose", "#C85070"),
    ("1025", "Pink", "#F0A0B8"),
    ("1026", "Pale Pink", "#F8D0DC"),
    ("1030", "Red", "#C02030"),
    ("1031", "Burgundy", "#7A1A2A"),
    ("1032", "Wine", "#6A2038"),
    ("1040", "Orange", "#E87820"),
    ("1041", "Pumpkin", "#D06010"),
    ("1042", "Rust", "#A04018"),
    ("1050", "Yellow", "#F8D020"),
    ("1051", "Gold", "#D8A020"),
    ("1052", "Mustard", "#B08020"),
    ("1060", "Light Green", "#A8D890"),
    ("1061", "Mint", "#70C8A0"),
    ("1062", "Green", "#308040"),
    ("1063", "Emerald", "#187040"),
    ("1064", "Forest", "#205030"),
    ("1065", "Olive", "#707030"),
    ("1070", "Turquoise", "#30B0B0"),
    ("1071", "Teal", "#187878"),
    ("1072", "Sky", "#80C0E8"),
    ("1073", "Blue", "#3060B0"),
    ("1074", "Royal Blue", "#203890"),
    ("1075", "Navy", "#182050"),
    ("1080", "Lavender", "#C0A0D8"),
    ("1081", "Purple", "#7040A0"),
    ("1082", "Plum", "#502060"),
    ("1090", "Beige", "#D8C0A0"),
    ("1091", "Sand", "#C0A070"),
    ("1092", "Tan", "#B08050"),
    ("1093", "Camel", "#A07848"),
    ("1094", "Brown", "#806040"),
    ("1095", "Chocolate", "#503020"),
    ("1096", "Espresso", "#302018"),
    ("1100", "White Bright", "#FFFFFF"),
)


THREAD_TABLES: dict[str, tuple[tuple[str, str, str], ...]] = {
    "brother": BROTHER_THREADS,
    "dmc": DMC_THREADS,
    "madeira": MADEIRA_THREADS,
}

BRAND_LABELS: dict[str, str] = {
    "brother": "Brother（兄弟）",
    "dmc": "DMC",
    "madeira": "Madeira（马德拉）",
    "none": "不吸附（保留聚类原色）",
}


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    raw = value.strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def rgb_to_hex(rgb: Sequence[int] | Iterable[int]) -> str:
    r, g, b = (max(0, min(255, int(round(v)))) for v in rgb)
    return f"#{r:02X}{g:02X}{b:02X}"


def rgb_to_lab(rgb: Sequence[int] | np.ndarray) -> np.ndarray:
    """Vectorised sRGB -> CIELAB (D65). Accepts (...,3) arrays or a single triple."""

    arr = np.asarray(rgb, dtype=np.float64)
    original_shape = arr.shape
    arr = arr.reshape(-1, 3) / 255.0
    linear = np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)
    linear = linear * 100.0

    x = linear[:, 0] * 0.4124564 + linear[:, 1] * 0.3575761 + linear[:, 2] * 0.1804375
    y = linear[:, 0] * 0.2126729 + linear[:, 1] * 0.7151522 + linear[:, 2] * 0.0721750
    z = linear[:, 0] * 0.0193339 + linear[:, 1] * 0.1191920 + linear[:, 2] * 0.9503041

    ref_x, ref_y, ref_z = 95.047, 100.0, 108.883
    xyz = np.stack([x / ref_x, y / ref_y, z / ref_z], axis=1)
    delta = 6.0 / 29.0

    def f(t: np.ndarray) -> np.ndarray:
        return np.where(t > delta**3, np.cbrt(t), t / (3 * delta**2) + 4.0 / 29.0)

    fx, fy, fz = f(xyz[:, 0]), f(xyz[:, 1]), f(xyz[:, 2])
    lab = np.stack(
        [
            116.0 * fy - 16.0,
            500.0 * (fx - fy),
            200.0 * (fy - fz),
        ],
        axis=1,
    )
    if len(original_shape) == 1:
        return lab[0]
    return lab.reshape(original_shape)


def _thread_records(brand: str) -> list[dict[str, Any]]:
    table = THREAD_TABLES.get(brand)
    if not table:
        return []
    records = []
    for code, name, hex_value in table:
        rgb = hex_to_rgb(hex_value)
        records.append(
            {
                "code": code,
                "name": name,
                "hex": rgb_to_hex(rgb),
                "rgb": rgb,
                "lab": rgb_to_lab(rgb),
            }
        )
    return records


_THREAD_CACHE: dict[str, list[dict[str, Any]]] = {}


def threads_for_brand(brand: str) -> list[dict[str, Any]]:
    key = (brand or "none").lower()
    if key not in _THREAD_CACHE:
        _THREAD_CACHE[key] = _thread_records(key)
    return _THREAD_CACHE[key]


def nearest_thread(rgb: Sequence[int], brand: str) -> dict[str, Any] | None:
    records = threads_for_brand(brand)
    if not records:
        return None
    lab = rgb_to_lab(rgb)
    best: dict[str, Any] | None = None
    best_distance = float("inf")
    for record in records:
        distance = float(np.linalg.norm(lab - record["lab"]))
        if distance < best_distance:
            best_distance = distance
            best = record
    if best is None:
        return None
    return {
        "code": best["code"],
        "name": best["name"],
        "hex": best["hex"],
        "rgb": best["rgb"],
        "distance": round(best_distance, 3),
    }


def snap_palette(colors: Sequence[Sequence[int]], brand: str) -> list[dict[str, Any]]:
    """Snap a sequence of RGB cluster colours to real thread colours.

    Returns one record per input colour, including brands without a table
    (thread fields set to None and the cluster colour echoed as hex).
    """

    output: list[dict[str, Any]] = []
    for rgb in colors:
        thread = nearest_thread(rgb, brand)
        if thread is None:
            output.append(
                {
                    "cluster_hex": rgb_to_hex(rgb),
                    "thread_code": None,
                    "thread_name": None,
                    "thread_hex": rgb_to_hex(rgb),
                    "rgb": tuple(int(v) for v in rgb),
                    "distance": 0.0,
                }
            )
        else:
            output.append(
                {
                    "cluster_hex": rgb_to_hex(rgb),
                    "thread_code": thread["code"],
                    "thread_name": thread["name"],
                    "thread_hex": thread["hex"],
                    "rgb": thread["rgb"],
                    "distance": thread["distance"],
                }
            )
    return output
