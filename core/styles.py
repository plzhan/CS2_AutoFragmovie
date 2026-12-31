"""
Composable Director Style Templates & Camera-Element Matrix (v2.0).

Decomposes CS2 fragmovie directing into orthogonal, user-combinable camera & post-production primitives:
  1) Intro Camera Primitive (`intro_mode`):
       - `orbit_120`: Classic 1-body-back 120-deg High/Low vertical-arc orbit -> 1st-Person POV
       - `mvp_low_angle`: Play-of-the-Match 0.34x slow-mo low-angle upward hero gaze + rear-side 3D tactical plaque
       - `global_drop`: Ceiling-safe Spidercam global battlefield overview -> quintic dive into 1st-Person POV
       - `ots_track`: Over-the-shoulder tactical stealth tracking push -> 1st-Person POV
       - `instant_pov`: Zero-preamble hard beat-cut straight into 1st-Person combat
  2) Mid-Combat Multi-Angle Primitives:
       - `enable_mvp_showcase`: Play-of-the-Match slow-mo upward hero intro with rear-side ID/weapon/stats plaque
       - `enable_duel_3p`: Third-person dual-framing gunfight camera (`CAM_DUEL_3P`) showing hero & opponent together
       - `enable_global_overview`: Battlefield high-angle tactical cutaway (`CAM_GLOBAL_OVERVIEW`)
       - `enable_enemy_pov`: High-pressure enemy victim 1st-person POV (`ENEMY`)
  3) Spatial Continuity & Finale Primitives:
       - `enable_inter_bridge`: Pre-time single-take 3D corridor fly-through (`CAM_BRIDGE_ORBIT`) across multi-kills
       - `enable_outro_pullback`: Finale aerial crane pullback gazing down at protagonist + fade to pure black
  4) Editing Grammar & Visual Identity:
       - `transition_pool`: Weighted intra-round cut transitions (`fadewhite`, `hblur`, `whip_blur_*`, `zoomin`, `fade`)
       - `color_grade_id`: Built-in zero-dependency FFmpeg cinema color grading LUT chain
       - `slowmo_factor`, `cluster_gap_sec`, `impact_flash_boost`, `recommended_bgm_query`.
"""

from dataclasses import dataclass, field


INTRO_MODE_LABELS: dict[str, str] = {
    "orbit_120": "退身位 120° 高低弧线环绕入眼 (经典)",
    "mvp_low_angle": "🏆 全场最佳 · 低机位仰视慢镜 + 后侧立体铭牌",
    "global_drop": "🦅 全局战场高空鸟瞰 ➔ 抛物线俯冲入眼",
    "ots_track": "🎥 近身越肩战术潜行推进无缝入眼 (OTS)",
    "instant_pov": "⚡ 极简零前奏 · 重拍直接瞬切第一视角",
}
INTRO_LABEL_TO_MODE: dict[str, str] = {v: k for k, v in INTRO_MODE_LABELS.items()}

INTER_NODE_MODE_LABELS: dict[str, str] = {
    "flash_cut": "⚡ 高能闪切衔接 (默认推荐 · 跨回合干脆分明)",
    "whip_cut": "💨 动模甩镜快切 (无闪白横向急甩衔接)",
    "bridge_3d": "🌐 3D 空间移步换境 (跨场景走廊穿梭入眼)",
}

HUD_CORNER_LABELS: dict[str, str] = {
    "bottom_right": "右下角极简回合+段位角标 (推荐 · 避开右上原生击杀栏)",
    "top_right": "右上角极简回合+段位角标",
    "off": "纯净无角标画面 (关闭一切文字叠加)",
}

RANK_PREFIX_OPTIONS: list[tuple[str, str]] = [
    ("", "无前缀 (标准段位)"),
    ("精英", "精英 (如: 精英 C+)"),
    ("巅峰", "巅峰 (如: 巅峰 A+)"),
    ("大师", "大师 (如: 大师 B+)"),
    ("战神", "战神 (如: 战神 2200+)"),
    ("传奇", "传奇 (如: 传奇 2400+)"),
    ("魔王", "魔王 (如: 魔王 S)"),
]

RANK_PLATFORM_TIERS: dict[str, list[tuple[str, str, str]]] = {
    "pw": [
        ("none", "暂不标记段位", "silver"),
        ("D", "D", "silver"),
        ("D+", "D+", "silver"),
        ("C", "C", "cyan"),
        ("C+", "C+", "cyan"),
        ("B", "B", "purple"),
        ("B+", "B+", "purple"),
        ("A", "A", "red"),
        ("A+", "A+", "red"),
        ("S", "S (完美魔王段)", "gold"),
        ("S+", "S+ (巅峰荣耀)", "gold"),
    ],
    "5e": [
        ("none", "暂不标记段位", "silver"),
        ("D", "D", "silver"),
        ("D+", "D+", "silver"),
        ("C", "C", "cyan"),
        ("C+", "C+", "cyan"),
        ("B", "B", "purple"),
        ("B+", "B+", "purple"),
        ("A", "A", "red"),
        ("A+", "A+", "red"),
        ("S", "S", "gold"),
        ("S+", "S+", "gold"),
        ("1400+", "1400+ 分段", "sky"),
        ("1600+", "1600+ 分段", "cyan"),
        ("1800+", "1800+ 分段", "cyan"),
        ("2000+", "2000+ 分段", "purple"),
        ("2200+", "2200+ 分段", "purple"),
        ("2400+", "2400+ 分段", "red"),
        ("2600+", "2600+ 分段", "gold"),
        ("2800+", "2800+ 分段", "gold"),
        ("5EPL", "5EPL 职业精英", "gold"),
    ],
    "official": [
        ("none", "暂不标记段位", "silver"),
        ("白银", "白银", "silver"),
        ("黄金新星", "黄金新星", "sky"),
        ("麦穗AK", "麦穗AK", "cyan"),
        ("单AK", "单AK", "cyan"),
        ("双AK", "双AK", "cyan"),
        ("菊花 DMG", "菊花 DMG", "purple"),
        ("小老鹰 LE", "小老鹰 LE", "purple"),
        ("大老鹰 LEM", "大老鹰 LEM", "red"),
        ("小地球 SMFC", "小地球 SMFC", "red"),
        ("大地球 GE", "大地球 GE", "gold"),
        ("优先 5000+", "优先 5,000+", "sky"),
        ("优先 10000+", "优先 10,000+", "cyan"),
        ("优先 15000+", "优先 15,000+", "purple"),
        ("优先 20000+", "优先 20,000+", "purple"),
        ("优先 25000+", "优先 25,000+", "red"),
        ("优先 30000+", "优先 30,000+", "gold"),
    ],
}


def infer_rank_tier_color(rank_text: str) -> str:
    rt = (rank_text or "").strip().upper()
    if not rt or rt == "NONE":
        return "silver"
    for plat_list in RANK_PLATFORM_TIERS.values():
        for code, _, col in plat_list:
            if code.upper() == rt:
                return col
    if any(k in rt for k in ("S+", "魔王", "大地球", "GE", "5EPL", "30000", "30,000", "2800", "2600")):
        return "gold"
    if rt == "S" or rt.endswith(" S"):
        return "gold"
    if any(k in rt for k in ("A+", "大老鹰", "小地球", "LEM", "SMFC", "25000", "25,000", "2400")) or rt.endswith("A"):
        return "red"
    if any(k in rt for k in ("B+", "菊花", "小老鹰", "DMG", "LE", "20000", "20,000", "15000", "15,000", "2200", "2000")) or rt.endswith("B"):
        return "purple"
    if any(k in rt for k in ("C+", "AK", "1800", "1600", "10000", "10,000")) or rt.endswith("C"):
        return "cyan"
    if any(k in rt for k in ("黄金", "1400", "5000", "5,000")):
        return "sky"
    return "silver"


def resolve_effective_rank_badge(
    settings: dict,
    auto_rank_text: str = "",
    auto_rank_tier: str = "",
) -> tuple[str, str]:
    """
    Resolves `(badge_text, tier_color_key)` for a highlight's protagonist:
      - `off`: hidden `("", "")`
      - `auto`: uses Demo-embedded rank (`auto_rank_text`) when present (Official MM/Premier),
                otherwise falls back to user's structured rank dropdown (`rank_prefix` + `rank_tier`)
      - `manual`: always uses user's structured rank dropdown (`rank_prefix` + `rank_tier`).
    """
    mode = str(settings.get("rank_badge_mode", "auto") or "auto").strip()
    if mode == "off":
        return "", ""
    if mode == "auto" and (auto_rank_text or "").strip():
        at = auto_rank_text.strip()
        return at, (auto_rank_tier or infer_rank_tier_color(at))

    tier = str(settings.get("rank_tier", "C+") or "").strip()
    if not tier or tier.lower() == "none":
        return "", ""
    prefix = str(settings.get("rank_prefix", "") or "").strip()
    full_txt = f"{prefix} {tier}".strip() if prefix else tier
    col = infer_rank_tier_color(tier)
    if prefix in ("魔王", "巅峰") and col in ("cyan", "purple", "red"):
        col = "gold" if prefix == "魔王" else col
    return full_txt, col

COLOR_GRADE_LABELS: dict[str, str] = {
    "classic_vivid": "原版实战锐利色彩 (Classic Vivid)",
    "mvp_warm_gold": "暖金传奇荣耀色调 (MVP Warm Gold)",
    "esports_clean_cyan": "冷青赛事导播色调 (Esports Broadcast)",
    "duel_gunmetal": "冷峻银翼金属高反差 (Gunmetal Action)",
    "phonk_cyber_neon": "暗黑霓虹紫青氛围 (Cyber Phonk)",
    "cinema_film_warm": "战地纪实暖青胶片 (War Cinema Film)",
    "allstar_anamorphic": "旗舰大片通透宽动态 (Blockbuster HDR)",
}
COLOR_LABEL_TO_ID: dict[str, str] = {v: k for k, v in COLOR_GRADE_LABELS.items()}

COLOR_GRADE_CHAINS: dict[str, dict[str, str]] = {
    "classic_vivid": {
        "player": "eq=contrast=1.06:saturation=1.15:brightness=-0.003,unsharp=5:5:0.40:5:5:0.0,vignette=PI/5.8",
        "enemy": "eq=contrast=1.06:saturation=0.94:brightness=-0.010,vignette=PI/5.2",
        "cam": "eq=contrast=1.08:saturation=1.14:brightness=-0.008,vignette=PI/5.0",
        "duel": "eq=contrast=1.09:saturation=1.12:brightness=-0.005,unsharp=5:5:0.42:5:5:0.0,vignette=PI/5.0",
        "mvp": "colorbalance=rh=0.045:gh=0.020:bh=-0.035,eq=contrast=1.09:saturation=1.14:brightness=-0.005,vignette=PI/4.6",
    },
    "mvp_warm_gold": {
        "player": "colorbalance=rh=0.045:gh=0.018:bh=-0.035:rs=-0.015:bs=0.020,eq=contrast=1.09:saturation=1.14:brightness=-0.004,unsharp=5:5:0.44:5:5:0.0,vignette=PI/5.2",
        "enemy": "colorbalance=rs=-0.020:bs=0.030,eq=contrast=1.08:saturation=0.92:brightness=-0.012,vignette=PI/4.9",
        "cam": "colorbalance=rh=0.055:gh=0.024:bh=-0.042:rs=-0.020:bs=0.025,eq=contrast=1.10:saturation=1.15:brightness=-0.006,vignette=PI/4.7",
        "duel": "colorbalance=rh=0.050:gh=0.020:bh=-0.038,eq=contrast=1.11:saturation=1.12:brightness=-0.005,unsharp=5:5:0.48:5:5:0.0,vignette=PI/4.7",
        "mvp": "colorbalance=rh=0.065:gh=0.028:bh=-0.048:rs=-0.022:bs=0.030,eq=contrast=1.11:saturation=1.16:brightness=-0.005,unsharp=5:5:0.48:5:5:0.0,vignette=PI/4.4",
    },
    "esports_clean_cyan": {
        "player": "colorbalance=rs=-0.030:gs=0.012:bs=0.040:rh=0.010:gh=0.014:bh=0.020,eq=contrast=1.07:saturation=1.12:gamma=1.02,unsharp=5:5:0.48:5:5:0.0,vignette=PI/6.2",
        "enemy": "colorbalance=rs=0.020:bs=0.015,eq=contrast=1.07:saturation=0.95:brightness=-0.008,vignette=PI/5.6",
        "cam": "colorbalance=rs=-0.035:gs=0.016:bs=0.048,eq=contrast=1.08:saturation=1.14:gamma=1.02,unsharp=5:5:0.38:5:5:0.0,vignette=PI/5.6",
        "duel": "colorbalance=rs=-0.028:gs=0.012:bs=0.042,eq=contrast=1.09:saturation=1.10,unsharp=5:5:0.46:5:5:0.0,vignette=PI/5.5",
        "mvp": "colorbalance=rs=-0.030:gs=0.015:bs=0.045:rh=0.035:gh=0.018,eq=contrast=1.09:saturation=1.14,vignette=PI/4.8",
    },
    "duel_gunmetal": {
        "player": "colorbalance=rs=-0.028:bs=0.032:rm=-0.012:bm=0.018,eq=contrast=1.12:saturation=0.92:brightness=-0.007,unsharp=5:5:0.54:5:5:0.0,vignette=PI/4.8",
        "enemy": "colorbalance=rs=0.018:bs=0.020,eq=contrast=1.12:saturation=0.84:brightness=-0.014,vignette=PI/4.5",
        "cam": "colorbalance=rs=-0.032:bs=0.038,eq=contrast=1.13:saturation=0.90:brightness=-0.009,vignette=PI/4.6",
        "duel": "colorbalance=rs=-0.030:bs=0.036:rh=0.020:bh=-0.012,eq=contrast=1.14:saturation=0.94:brightness=-0.007,unsharp=5:5:0.56:5:5:0.0,vignette=PI/4.5",
        "mvp": "colorbalance=rs=-0.025:bs=0.035:rh=0.040:gh=0.015,eq=contrast=1.13:saturation=0.98,unsharp=5:5:0.50:5:5:0.0,vignette=PI/4.4",
    },
    "phonk_cyber_neon": {
        "player": "colorbalance=rs=0.028:gs=-0.022:bs=0.062:rh=0.018:gh=0.018:bh=0.048,eq=contrast=1.15:saturation=1.22:brightness=-0.013,unsharp=5:5:0.52:5:5:0.0,vignette=PI/4.3",
        "enemy": "colorbalance=rs=0.045:gs=-0.030:bs=0.040,eq=contrast=1.15:saturation=1.05:brightness=-0.018,vignette=PI/4.1",
        "cam": "colorbalance=rs=0.032:gs=-0.024:bs=0.068,eq=contrast=1.16:saturation=1.24:brightness=-0.014,vignette=PI/4.2",
        "duel": "colorbalance=rs=0.030:gs=-0.020:bs=0.065,eq=contrast=1.16:saturation=1.20:brightness=-0.012,unsharp=5:5:0.54:5:5:0.0,vignette=PI/4.2",
        "mvp": "colorbalance=rs=0.035:gs=-0.020:bs=0.068:rh=0.045:gh=0.015,eq=contrast=1.15:saturation=1.22,vignette=PI/4.2",
    },
    "cinema_film_warm": {
        "player": "colorbalance=rs=-0.024:gs=0.008:bs=0.028:rh=0.038:gh=0.016:bh=-0.024,eq=contrast=1.05:saturation=1.04:gamma=1.03,unsharp=5:5:0.32:5:5:0.0,vignette=PI/5.0",
        "enemy": "colorbalance=rs=-0.018:bs=0.022,eq=contrast=1.05:saturation=0.92:gamma=1.02,vignette=PI/4.8",
        "cam": "colorbalance=rs=-0.026:gs=0.010:bs=0.032:rh=0.042:gh=0.018:bh=-0.026,eq=contrast=1.06:saturation=1.06:gamma=1.03,vignette=PI/4.8",
        "duel": "colorbalance=rs=-0.024:gs=0.008:bs=0.030:rh=0.040:gh=0.018:bh=-0.024,eq=contrast=1.07:saturation=1.05,vignette=PI/4.8",
        "mvp": "colorbalance=rs=-0.024:bs=0.030:rh=0.050:gh=0.022:bh=-0.032,eq=contrast=1.08:saturation=1.08,vignette=PI/4.5",
    },
    "allstar_anamorphic": {
        "player": "colorbalance=rs=-0.028:gs=0.006:bs=0.038:rh=0.042:gh=0.018:bh=-0.028,eq=contrast=1.10:saturation=1.16:brightness=-0.005,unsharp=5:5:0.46:5:5:0.0,vignette=PI/4.9",
        "enemy": "colorbalance=rs=0.015:bs=0.028,eq=contrast=1.09:saturation=0.94:brightness=-0.012,vignette=PI/4.7",
        "cam": "colorbalance=rs=-0.032:gs=0.008:bs=0.044:rh=0.046:gh=0.020:bh=-0.030,eq=contrast=1.11:saturation=1.17:brightness=-0.006,vignette=PI/4.7",
        "duel": "colorbalance=rs=-0.030:gs=0.006:bs=0.040:rh=0.045:gh=0.018:bh=-0.028,eq=contrast=1.12:saturation=1.14:brightness=-0.005,unsharp=5:5:0.50:5:5:0.0,vignette=PI/4.6",
        "mvp": "colorbalance=rs=-0.028:bs=0.040:rh=0.062:gh=0.026:bh=-0.044,eq=contrast=1.12:saturation=1.18:brightness=-0.004,unsharp=5:5:0.50:5:5:0.0,vignette=PI/4.4",
    },
}


@dataclass(frozen=True)
class DirectorStyleProfile:
    style_id: str
    short_btn_label: str
    title_cn: str
    badge: str
    accent_hex: str
    tagline: str
    recipe_chain: str
    intro_mode: str
    enable_mvp_showcase: bool
    enable_duel_3p: bool
    max_duel_3p_per_round: int
    enable_global_overview: bool
    enable_enemy_pov: bool
    enable_inter_bridge: bool
    enable_outro_pullback: bool
    color_grade_id: str
    default_slowmo: float
    cluster_gap_sec: float
    sub_cut_gap_sec: float
    impact_flash_boost: float
    recommended_bgm_query: str
    inter_node_mode: str = "flash_cut"
    # (transition_code, duration_sec, cn_label, probability_weight)
    transition_pool: tuple[tuple[str, float, str, float], ...] = field(default_factory=tuple)


STYLE_TEMPLATES: dict[str, DirectorStyleProfile] = {
    "classic_tactical": DirectorStyleProfile(
        style_id="classic_tactical",
        short_btn_label="🎯 经典实战破点",
        title_cn="🎯 经典实战破点（原版默认模板）",
        badge="原版经典",
        accent_hex="#00C2FF",
        tagline="经典实战节奏：开篇退身位 120° 高低弧环绕入眼 + 主/敌第一视角穿插 + 节点间极速高能闪切 + 全片配乐一气呵成。",
        recipe_chain="开场: 120°高低弧入眼 ➔ 交火: 主视角 + 👁敌方受击POV ➔ 节点切换: ⚡高能闪切 ➔ 终章: 高空拉升黑屏",
        intro_mode="orbit_120",
        enable_mvp_showcase=False,
        enable_duel_3p=False,
        max_duel_3p_per_round=0,
        enable_global_overview=False,
        enable_enemy_pov=True,
        enable_inter_bridge=False,
        enable_outro_pullback=True,
        color_grade_id="classic_vivid",
        default_slowmo=0.48,
        cluster_gap_sec=3.30,
        sub_cut_gap_sec=1.75,
        impact_flash_boost=0.13,
        recommended_bgm_query="phonk",
        inter_node_mode="flash_cut",
        transition_pool=(
            ("fadewhite", 0.14, "高能闪白", 0.42),
            ("hblur", 0.15, "水平动态模糊", 0.24),
            ("whip_blur_left", 0.15, "左向动模急甩", 0.17),
            ("whip_blur_right", 0.15, "右向动模急甩", 0.17),
        ),
    ),
    "mvp_blockbuster": DirectorStyleProfile(
        style_id="mvp_blockbuster",
        short_btn_label="🏆 全场最佳仰拍",
        title_cn="🏆 全场最佳 · 英雄仰拍大片",
        badge="MVP慢镜铭牌",
        accent_hex="#FFB800",
        tagline="守望先锋 POTG / Major MVP 仪式感：低机位 0.34x 慢镜仰视主角持枪英姿，主角身后侧空间立体标注 ID、枪械与战绩！",
        recipe_chain="开篇: 🏆低机位慢镜仰视(+后侧立体铭牌) ➔ 推进切入第一视角 ➔ 决胜: ⚔️对枪第三视角慢镜 ➔ 暖金荣耀调色",
        intro_mode="mvp_low_angle",
        enable_mvp_showcase=True,
        enable_duel_3p=True,
        max_duel_3p_per_round=1,
        enable_global_overview=False,
        enable_enemy_pov=True,
        enable_inter_bridge=False,
        enable_outro_pullback=True,
        color_grade_id="mvp_warm_gold",
        default_slowmo=0.40,
        cluster_gap_sec=3.20,
        sub_cut_gap_sec=1.70,
        impact_flash_boost=0.16,
        recommended_bgm_query="高燃",
        inter_node_mode="flash_cut",
        transition_pool=(
            ("zoomin", 0.16, "英雄空间推进", 0.34),
            ("fadewhite", 0.14, "荣耀高能闪白", 0.32),
            ("whip_blur_left", 0.15, "左向动模急甩", 0.17),
            ("whip_blur_right", 0.15, "右向动模急甩", 0.17),
        ),
    ),
    "tactical_godseye": DirectorStyleProfile(
        style_id="tactical_godseye",
        short_btn_label="🦅 上帝全局战术",
        title_cn="🦅 上帝全局战术 · 赛事导播流",
        badge="全局高空俯冲",
        accent_hex="#38BDF8",
        tagline="ESL / BLAST 职业赛事导播视角：开场全局高空锁定交火战区全貌再极速俯冲入眼，团战穿插全局战场态势俯瞰！",
        recipe_chain="开场: 🦅全局战场鸟瞰俯冲入眼 ➔ 交火: 主视角 + 🦅中场全局态势机位 + 👁敌方POV ➔ 冷青赛事导播调色",
        intro_mode="global_drop",
        enable_mvp_showcase=False,
        enable_duel_3p=False,
        max_duel_3p_per_round=0,
        enable_global_overview=True,
        enable_enemy_pov=True,
        enable_inter_bridge=False,
        enable_outro_pullback=True,
        color_grade_id="esports_clean_cyan",
        default_slowmo=0.54,
        cluster_gap_sec=3.10,
        sub_cut_gap_sec=1.65,
        impact_flash_boost=0.10,
        recommended_bgm_query="drum and bass",
        inter_node_mode="flash_cut",
        transition_pool=(
            ("zoomin", 0.16, "战术俯冲推进", 0.38),
            ("hblur", 0.15, "导播水平动模", 0.30),
            ("fade", 0.16, "导播平滑切镜", 0.18),
            ("fadewhite", 0.13, "击杀闪白", 0.14),
        ),
    ),
    "duel_cinematic_3p": DirectorStyleProfile(
        style_id="duel_cinematic_3p",
        short_btn_label="⚔️ 对枪第三视角",
        title_cn="⚔️ 双雄对决 · 第三人称博弈流",
        badge="对枪双人同框",
        accent_hex="#F97316",
        tagline="动作电影级空间枪战：越肩潜行推进开场，正面对枪智能切入侧后方第三人称双人同框视角，同步呈现急停开火与敌方倒地！",
        recipe_chain="开场: 🎥越肩战术潜行推进 ➔ 对枪: ⚔️第三人称双人同框慢镜 + 主/敌POV快切 ➔ 动模甩镜 ➔ 冷峻银翼金属调色",
        intro_mode="ots_track",
        enable_mvp_showcase=False,
        enable_duel_3p=True,
        max_duel_3p_per_round=2,
        enable_global_overview=False,
        enable_enemy_pov=True,
        enable_inter_bridge=False,
        enable_outro_pullback=True,
        color_grade_id="duel_gunmetal",
        default_slowmo=0.44,
        cluster_gap_sec=2.90,
        sub_cut_gap_sec=1.50,
        impact_flash_boost=0.14,
        recommended_bgm_query="dark trap",
        inter_node_mode="flash_cut",
        transition_pool=(
            ("whip_blur_left", 0.14, "左向战术甩镜", 0.32),
            ("whip_blur_right", 0.14, "右向战术甩镜", 0.32),
            ("hblur", 0.14, "横向动模切镜", 0.22),
            ("fadewhite", 0.13, "枪火闪白", 0.14),
        ),
    ),
    "phonk_hypercut": DirectorStyleProfile(
        style_id="phonk_hypercut",
        short_btn_label="⚡ 暗黑疾速Phonk",
        title_cn="⚡ 暗黑疾速 Phonk · 暴力重拍卡点",
        badge="零前奏暴力快剪",
        accent_hex="#A855F7",
        tagline="百万播放俄系 Drift Phonk 高燃短平快爽片：零拖沓重拍直接瞬切开火，高频动模急甩 + 频闪曝光冲击 + 暗黑霓虹紫青调色！",
        recipe_chain="开场: ⚡零前奏重拍瞬切第一视角 ➔ 交火: 高密爆头快剪 + 暴毙敌方POV + 终结3P特写 ➔ 0.11s极速甩镜 ➔ 霓虹暗黑调色",
        intro_mode="instant_pov",
        enable_mvp_showcase=False,
        enable_duel_3p=True,
        max_duel_3p_per_round=1,
        enable_global_overview=False,
        enable_enemy_pov=True,
        enable_inter_bridge=False,
        enable_outro_pullback=True,
        color_grade_id="phonk_cyber_neon",
        default_slowmo=0.58,
        cluster_gap_sec=2.55,
        sub_cut_gap_sec=1.35,
        impact_flash_boost=0.22,
        recommended_bgm_query="phonk",
        inter_node_mode="flash_cut",
        transition_pool=(
            ("whip_blur_left", 0.11, "极速左甩动模", 0.30),
            ("whip_blur_right", 0.11, "极速右甩动模", 0.30),
            ("fadewhite", 0.11, "重拍频闪冲击", 0.28),
            ("zoomin", 0.12, "脉冲推进", 0.12),
        ),
    ),
    "immersive_onetake": DirectorStyleProfile(
        style_id="immersive_onetake",
        short_btn_label="🎥 沉浸一镜到底",
        title_cn="🎥 一镜到底 · 沉浸战地纪实",
        badge="零闪白长镜头",
        accent_hex="#10B981",
        tagline="《1917》伪一镜到底战地沉浸感：近身越肩长推融进第一视角连续作战，全程禁用刺眼闪白，跨回合超柔顺3D走廊穿梭！",
        recipe_chain="开场: 🎥长距离越肩跟随融进主视角 ➔ 交火: 主角连贯沉浸长镜头(0闪白) ➔ 节点切换: 💨柔滑甩镜快切 ➔ 战地胶片调色",
        intro_mode="ots_track",
        enable_mvp_showcase=False,
        enable_duel_3p=False,
        max_duel_3p_per_round=0,
        enable_global_overview=False,
        enable_enemy_pov=False,
        enable_inter_bridge=False,
        enable_outro_pullback=True,
        color_grade_id="cinema_film_warm",
        default_slowmo=0.76,
        cluster_gap_sec=4.60,
        sub_cut_gap_sec=3.20,
        impact_flash_boost=0.07,
        recommended_bgm_query="cyberpunk",
        inter_node_mode="whip_cut",
        transition_pool=(
            ("fade", 0.22, "无痕空间叠化", 0.56),
            ("hblur", 0.18, "轻柔动模衔接", 0.44),
        ),
    ),
    "allstar_director_cut": DirectorStyleProfile(
        style_id="allstar_director_cut",
        short_btn_label="👑 全明星满配版",
        title_cn="👑 全明星满配 · 旗舰导演剪辑版",
        badge="四维机位满配",
        accent_hex="#F43F5E",
        tagline="集齐全部高阶镜头原语的旗舰大片模板：全场最佳低仰角慢镜开篇 + 全局高空俯冲 + 对枪第三视角 + 敌方POV + 节点间高能闪切！",
        recipe_chain="总开篇: 🏆全场最佳仰拍(+后侧铭牌) ➔ 首局: 🦅全局高空俯冲 ➔ 交火: 主视角+⚔️对枪3P+👁敌方POV+🦅全局态势 ➔ ⚡节点间闪切",
        intro_mode="global_drop",
        enable_mvp_showcase=True,
        enable_duel_3p=True,
        max_duel_3p_per_round=1,
        enable_global_overview=True,
        enable_enemy_pov=True,
        enable_inter_bridge=False,
        enable_outro_pullback=True,
        color_grade_id="allstar_anamorphic",
        default_slowmo=0.44,
        cluster_gap_sec=3.05,
        sub_cut_gap_sec=1.55,
        impact_flash_boost=0.16,
        recommended_bgm_query="高燃",
        inter_node_mode="flash_cut",
        transition_pool=(
            ("zoomin", 0.15, "空间推进衔接", 0.26),
            ("fadewhite", 0.14, "高能闪白冲击", 0.26),
            ("whip_blur_left", 0.14, "左向动模急甩", 0.24),
            ("whip_blur_right", 0.14, "右向动模急甩", 0.24),
        ),
    ),
}

ORDERED_STYLE_IDS: list[str] = [
    "classic_tactical",
    "mvp_blockbuster",
    "tactical_godseye",
    "duel_cinematic_3p",
    "phonk_hypercut",
    "immersive_onetake",
    "allstar_director_cut",
]


@dataclass
class DirectorConfig:
    """
    Resolved runtime director configuration combining a base `DirectorStyleProfile` template
    with any modular camera/color/slow-mo overrides toggled by the user in the UI.
    """

    style_id: str = "classic_tactical"
    intro_mode: str = "orbit_120"
    enable_mvp_showcase: bool = False
    enable_duel_3p: bool = False
    max_duel_3p_per_round: int = 1
    enable_global_overview: bool = False
    enable_enemy_pov: bool = True
    enable_full_hud: bool = False
    enable_inter_bridge: bool = False
    inter_node_mode: str = "flash_cut"
    enable_outro_pullback: bool = True
    color_grade_id: str = "classic_vivid"
    slowmo_factor: float = 0.48
    cluster_gap_sec: float = 3.30
    sub_cut_gap_sec: float = 1.75
    impact_flash_boost: float = 0.13
    transition_pool: list[tuple[str, float, str, float]] = field(default_factory=list)

    @property
    def profile(self) -> DirectorStyleProfile:
        return STYLE_TEMPLATES.get(self.style_id, STYLE_TEMPLATES["classic_tactical"])

    @property
    def has_any_3d_cam(self) -> bool:
        return (
            self.intro_mode != "instant_pov"
            or self.enable_mvp_showcase
            or self.enable_duel_3p
            or self.enable_global_overview
            or self.enable_inter_bridge
            or self.enable_outro_pullback
        )

    @classmethod
    def from_style_template(cls, style_id: str) -> "DirectorConfig":
        prof = STYLE_TEMPLATES.get(style_id, STYLE_TEMPLATES["classic_tactical"])
        return cls(
            style_id=prof.style_id,
            intro_mode=prof.intro_mode,
            enable_mvp_showcase=prof.enable_mvp_showcase,
            enable_duel_3p=prof.enable_duel_3p,
            max_duel_3p_per_round=max(1, prof.max_duel_3p_per_round) if prof.enable_duel_3p else 1,
            enable_global_overview=prof.enable_global_overview,
            enable_enemy_pov=prof.enable_enemy_pov,
            enable_inter_bridge=prof.enable_inter_bridge,
            inter_node_mode=prof.inter_node_mode,
            enable_outro_pullback=prof.enable_outro_pullback,
            color_grade_id=prof.color_grade_id,
            slowmo_factor=prof.default_slowmo,
            cluster_gap_sec=prof.cluster_gap_sec,
            sub_cut_gap_sec=prof.sub_cut_gap_sec,
            impact_flash_boost=prof.impact_flash_boost,
            transition_pool=list(prof.transition_pool),
        )

    @classmethod
    def from_settings(cls, settings: dict) -> "DirectorConfig":
        sid = str(settings.get("style_id", "classic_tactical") or "classic_tactical")
        base = cls.from_style_template(sid)
        prof = base.profile

        if "intro_mode" in settings and settings["intro_mode"] in INTRO_MODE_LABELS:
            base.intro_mode = settings["intro_mode"]
        if "enable_mvp_showcase" in settings:
            base.enable_mvp_showcase = bool(settings["enable_mvp_showcase"])
        if "enable_duel_3p" in settings:
            base.enable_duel_3p = bool(settings["enable_duel_3p"])
            base.max_duel_3p_per_round = max(1, prof.max_duel_3p_per_round) if base.enable_duel_3p else 0
        if "enable_global_overview" in settings:
            base.enable_global_overview = bool(settings["enable_global_overview"])
        if "enable_enemy_pov" in settings:
            base.enable_enemy_pov = bool(settings["enable_enemy_pov"])
        if "enable_full_hud" in settings:
            base.enable_full_hud = bool(settings["enable_full_hud"])
        if "inter_node_mode" in settings and settings["inter_node_mode"] in INTER_NODE_MODE_LABELS:
            base.inter_node_mode = str(settings["inter_node_mode"])
            base.enable_inter_bridge = base.inter_node_mode == "bridge_3d"
        else:
            if "enable_3d_cam" in settings:
                base.enable_inter_bridge = bool(settings["enable_3d_cam"])
            if "enable_inter_bridge" in settings:
                base.enable_inter_bridge = bool(settings["enable_inter_bridge"])
            base.inter_node_mode = "bridge_3d" if base.enable_inter_bridge else prof.inter_node_mode
        if "enable_outro_pullback" in settings:
            base.enable_outro_pullback = bool(settings["enable_outro_pullback"])
        if "color_grade_id" in settings and settings["color_grade_id"] in COLOR_GRADE_CHAINS:
            base.color_grade_id = settings["color_grade_id"]
        if "slowmo_factor" in settings:
            base.slowmo_factor = float(settings["slowmo_factor"])

        # If user enabled MVP showcase manually on a template whose intro was orbit_120, keep both harmonious
        return base


def get_segment_color_grade(color_grade_id: str, seg_kind: str) -> str:
    table = COLOR_GRADE_CHAINS.get(color_grade_id, COLOR_GRADE_CHAINS["classic_vivid"])
    if seg_kind == "MVP_SHOWCASE":
        return table["mvp"]
    if seg_kind == "DUEL_3P":
        return table["duel"]
    if seg_kind == "ENEMY":
        return table["enemy"]
    if seg_kind in (
        "CAM_INTRO",
        "CAM_GLOBAL_DROP",
        "CAM_GLOBAL_OVERVIEW",
        "CAM_OTS_INTRO",
        "CAM_BRIDGE_ORBIT",
        "CAM_FLYTHROUGH",
        "CLUTCH_CAM",
        "CAM_OUTRO",
    ):
        return table["cam"]
    return table["player"]
