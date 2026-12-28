"""
CS2 Active Duty Map Callout 3D Bounding Boxes & Preset Arena Cameras.
Zero-AI deterministic lookup for 5E & Perfect World Arena matches.
"""

MAP_DISPLAY_NAMES = {
    "de_dust2": "炙热沙城 II (Dust2)",
    "de_mirage": "荒漠迷城 (Mirage)",
    "de_inferno": "炼狱小镇 (Inferno)",
    "de_ancient": "远古遗迹 (Ancient)",
    "de_anubis": "阿努比斯 (Anubis)",
    "de_nuke": "核子危机 (Nuke)",
    "de_overpass": "死亡游乐园 (Overpass)",
    "de_train": "列车停放站 (Train)",
    "de_vertigo": "殒命大厦 (Vertigo)",
}

# Bounding boxes: (xmin, xmax, ymin, ymax, zmin, zmax, callout_cn)
MAP_CALLOUT_ZONES = {
    "de_dust2": [
        (-1600, -1100, 2500, 2850, 70, 240, "B狗洞"),
        (-1550, -1100, 2000, 2400, -40, 110, "B门"),
        (-2150, -1350, 1750, 2950, -50, 180, "B包点"),
        (-2200, -1300, 750, 1750, -10, 160, "B一层通"),
        (-1350, -750, 950, 1600, -180, 10, "B下通楼梯"),
        (-650, 150, 1700, 2650, -180, 30, "警家/CT中路"),
        (-550, 350, 50, 1700, -140, 80, "中门外"),
        (150, 850, 150, 750, -30, 130, "中门/XBOX"),
        (-550, 150, -900, 150, -30, 140, "中路"),
        (150, 680, 750, 2050, -20, 200, "A小道"),
        (680, 1650, 2150, 3150, 40, 250, "A平台包点"),
        (950, 1850, 350, 2150, -130, 120, "A大道"),
        (550, 1550, -350, 550, -40, 150, "A门"),
        (-1350, -200, -1100, -450, 30, 220, "匪家出生点"),
    ],
    "de_mirage": [
        (-1450, -350, -2450, -1450, -260, 20, "A包点"),
        (-350, 650, -2350, -1250, -120, 160, "A二楼/A厅"),
        (-1250, -250, -1150, -150, -260, -20, "中路/拱门下"),
        (-1450, -850, -900, -300, -220, 40, "VIP窗口"),
        (-2550, -1550, -50, 900, -220, 80, "B包点"),
        (-2350, -1150, 450, 1050, -80, 160, "B二楼"),
        (-1550, -850, -150, 650, -200, 50, "B小道"),
        (-2550, -1750, -850, -50, -260, 30, "超市"),
    ],
    "de_inferno": [
        (100, 850, 1300, 2950, 80, 300, "香蕉道"),
        (50, 950, 2550, 3550, 100, 320, "B包点"),
        (1550, 2650, 150, 1250, 80, 320, "A包点"),
        (1850, 2650, -450, 250, 80, 320, "大坑"),
        (450, 1650, -350, 750, 40, 260, "中路/连接"),
        (1150, 2150, -750, 50, 160, 380, "A二楼"),
    ],
    "de_ancient": [
        (-1650, -650, 350, 1450, -30, 220, "A包点"),
        (-650, 350, -550, 750, -80, 180, "中路/甜甜圈"),
        (450, 1550, 250, 1450, -30, 220, "B包点"),
        (450, 1450, -850, 250, -60, 180, "B长廊/黑屋"),
    ],
    "de_anubis": [
        (-1650, -550, 850, 1950, -40, 220, "B包点"),
        (-550, 450, -250, 1150, -180, 160, "中路/水下"),
        (550, 1650, 850, 2050, -40, 220, "A包点"),
    ],
    "de_nuke": [
        (250, 1150, -1550, -450, -460, -220, "A包点内场"),
        (250, 1150, -1550, -450, -820, -480, "B包点地下"),
        (-650, 1550, -2550, -1550, -480, -100, "外场"),
        (450, 1450, -550, 250, -650, -300, "铁板"),
    ],
    "de_overpass": [
        (-2850, -1950, 150, 1250, 320, 580, "A包点"),
        (-1550, -650, 150, 1150, 20, 240, "B包点"),
        (-2650, -1650, -1350, -250, 280, 520, "喷泉/游乐场"),
    ],
    "de_vertigo": [
        (-1350, -350, -1150, -150, 11680, 11950, "A包点高台"),
        (-2350, -1450, -450, 650, 11680, 11950, "B包点平台"),
        (-1550, -650, -250, 650, 11680, 11950, "中路连接"),
    ],
}

INDOOR_CALLOUT_KEYWORDS = (
    "一层通",
    "下通",
    "狗洞",
    "二楼",
    "A厅",
    "超市",
    "黑屋",
    "长廊",
    "水下",
    "内场",
    "地下",
    "铁板",
    "连接",
    "管道",
)


def is_indoor_callout(callout: str) -> bool:
    """Returns True when a callout corresponds to an enclosed/roofed interior zone where high sky-lift must be capped."""
    if not callout:
        return False
    return any(kw in callout for kw in INDOOR_CALLOUT_KEYWORDS)

# Preset high-angle collision-free Arena Cameras per map zone for 1vN Clutch bridge shots:
# Each entry: {"anchor": (x, y), "start": (x, y, z), "end": (x, y, z), "look": (x, y, z), "fov": 82.0}
MAP_ARENA_CAMERAS = {
    "de_dust2": [
        {
            "name": "B包点全景",
            "anchor": (-1650.0, 2150.0),
            "start": (-1825.0, 2278.0, 118.0),
            "end": (-1710.0, 2258.0, 100.0),
            "look": (-1695.0, 1820.0, 45.0),
            "fov": 82.0,
        },
        {
            "name": "A平台全景",
            "anchor": (1150.0, 2500.0),
            "start": (1360.0, 2660.0, 215.0),
            "end": (1240.0, 2690.0, 205.0),
            "look": (1060.0, 2340.0, 115.0),
            "fov": 82.0,
        },
        {
            "name": "中路全景",
            "anchor": (-150.0, 450.0),
            "start": (-280.0, 820.0, 115.0),
            "end": (-190.0, 760.0, 108.0),
            "look": (210.0, 280.0, 30.0),
            "fov": 80.0,
        },
    ],
}


def lookup_callout(map_name: str, x: float, y: float, z: float) -> str:
    """Return accurate Chinese callout for 3D coordinates, or empty string if unmapped."""
    zones = MAP_CALLOUT_ZONES.get((map_name or "").lower(), [])
    for xmin, xmax, ymin, ymax, zmin, zmax, label in zones:
        if xmin <= x <= xmax and ymin <= y <= ymax and zmin <= z <= zmax:
            return label
    # Second pass ignoring Z height if slightly jumping/crouching
    for xmin, xmax, ymin, ymax, _, _, label in zones:
        if xmin <= x <= xmax and ymin <= y <= ymax:
            return label
    return ""


def select_arena_camera(map_name: str, x: float, y: float) -> dict | None:
    """Pick closest preset collision-free 3D arena camera if within 1100 units of action."""
    cams = MAP_ARENA_CAMERAS.get((map_name or "").lower(), [])
    best = None
    best_dist = 1100.0
    for c in cams:
        ax, ay = c["anchor"]
        d = ((x - ax) ** 2 + (y - ay) ** 2) ** 0.5
        if d < best_dist:
            best_dist = d
            best = c
    return best
