"""
Zero-AI Deterministic Composable Multi-Style Fragmovie Strategy Planner (v2.0).

Supports 7 Director Style Templates and free modular combination of camera primitives:
  - `CAM_TRAIL` ('orbit_120'): 1-body-back 120-deg High/Low vertical-arc orbit gliding into 1st-Person POV
  - `CAM_MVP_SHOWCASE` ('mvp_low_angle'): 0.35x slow-motion knee-height upward hero gaze + rear-side 3D MVP plaque
  - `CAM_GLOBAL_DROP` ('global_drop'): Ceiling-safe Spidercam global battlefield overview -> quintic dive into 1st-Person
  - `CAM_OTS_TRACK` ('ots_track'): Over-the-shoulder tactical stealth tracking push -> 1st-Person POV
  - `instant_pov`: Hard beat-cut straight into 1st-Person combat
  - `CAM_DUEL_3P`: Third-person dual-framing gunfight camera framing protagonist firing & opponent dropping together
  - `CAM_GLOBAL_OVERVIEW`: Mid-round tactical Spidercam battlefield cutaway across multi-enemy engagements
  - `ENEMY` / `PLAYER`: High-pressure victim POV & protagonist 1st-person POV
  - `CAM_BRIDGE_ORBIT`: Pre-time single-take 3D corridor fly-through across multi-kill rounds
  - `CAM_OUTRO_PULLBACK`: Finale aerial crane pullback gazing down at protagonist + fade to pure black.
"""

from dataclasses import dataclass, field
import math
import random

from .demo_analyzer import MapWalkedNavGraph, MultiKillHighlight
from .map_data import MAP_DISPLAY_NAMES, select_arena_camera
from .styles import DirectorConfig, STYLE_TEMPLATES


@dataclass
class HlaeTakeSpec:
    take_name: str
    mode: str
    # Supported modes:
    #   "POV" | "CAM_TRAIL" | "CAM_MVP_SHOWCASE" | "CAM_GLOBAL_DROP" | "CAM_GLOBAL_OVERVIEW"
    #   | "CAM_OTS_TRACK" | "CAM_DUEL_3P" | "CAM_BRIDGE_ORBIT" | "CAM_OUTRO_PULLBACK"
    #   | "CAM_ARENA" | "CAM_FLYTHROUGH"
    steam_id: str
    player_name: str
    kill_tick: int
    goto_tick: int | None
    start_tick: int
    end_tick: int
    clear_deathmsg: bool
    arena_cam: dict | None = None
    flythrough: dict | None = None
    orbit_cfg: dict | None = None
    outro_cfg: dict | None = None
    mvp_cfg: dict | None = None
    global_cfg: dict | None = None
    duel_cfg: dict | None = None
    show_deathnotices: bool = False
    show_full_hud: bool = False


@dataclass
class EditSegmentSpec:
    seg_id: str
    take_name: str
    kind: str
    # Supported segment kinds:
    #   "MVP_SHOWCASE" | "CAM_INTRO" | "CAM_GLOBAL_DROP" | "CAM_OTS_INTRO" | "CAM_GLOBAL_OVERVIEW"
    #   | "DUEL_3P" | "CAM_BRIDGE_ORBIT" | "CAM_OUTRO" | "CLUTCH_CAM" | "ENEMY" | "PLAYER" | "PLAYER_FINALE"
    t_in_ticks_from_take_start: int
    t_out_ticks_from_take_start: int
    impact_ticks_from_take_start: list[int] = field(default_factory=list)
    slowmo_window: tuple[float, float, float] | None = None
    uniform_speed: float = 1.0
    transition_out: str | None = "fadewhite"
    transition_dur: float = 0.14
    pov_title: str = ""
    pov_sub: str = ""
    kill_banner: str | None = None
    hero_title: str | None = None
    hero_sub: str | None = None
    danger_alert: str | None = None
    heartbeat: bool = False
    color_grade_id: str = "classic_vivid"
    impact_flash_boost: float = 0.13
    mvp_plaque_meta: dict | None = None
    round_num: int = 0
    is_pistol_round: bool = False
    owner_name: str = ""
    round_tier_tag: str = ""
    victim_name: str = ""
    player_auto_rank: str = ""
    player_auto_rank_tier: str = ""
    enable_timewarp_bridge: bool = True
    show_full_hud: bool = False


@dataclass
class RoundEditPlan:
    highlight: MultiKillHighlight
    takes: list[HlaeTakeSpec]
    segments: list[EditSegmentSpec]
    transition_summary: list[str] = field(default_factory=list)
    camera_summary: list[str] = field(default_factory=list)
    p1_entry_tick: int = 0
    style_id: str = "classic_tactical"


@dataclass
class InterHighlightBridgePlan:
    """
    Unified Single-Take 3D '移步换境 + 120°高低弧线环绕入眼' transition bridging Multi-Kill A -> Multi-Kill B
    directly inside Multi-Kill B's pre-action timeline (so target subject is already visible & moving!).
    """

    bridge_id: str
    from_highlight: MultiKillHighlight
    to_highlight: MultiKillHighlight
    take: HlaeTakeSpec
    segment: EditSegmentSpec


WEAPON_CN = {
    "glock": "GLOCK-18",
    "usp_silencer": "USP-S",
    "hkp2000": "P2000",
    "p250": "P250",
    "deagle": "沙漠之鹰",
    "elite": "双持贝瑞塔",
    "fiveseven": "FN57",
    "tec9": "TEC-9",
    "cz75a": "CZ75",
    "revolver": "R8左轮",
    "ak47": "AK-47",
    "m4a1": "M4A4",
    "m4a1_silencer": "M4A1-S",
    "awp": "AWP狙击枪",
    "ssg08": "SSG08鸟狙",
    "galilar": "加利尔AR",
    "famas": "法玛斯",
    "mp9": "MP9",
    "mac10": "MAC-10",
    "mp7": "MP7",
    "ump45": "UMP-45",
    "p90": "P90",
    "aug": "AUG",
    "sg556": "SG553",
    "mag7": "MAG-7警喷",
    "xm1014": "XM1014连喷",
    "nova": "NOVA新星",
    "sawedoff": "截短霰弹枪",
    "negev": "内格夫",
    "m249": "M249",
    "hegrenade": "高爆手雷",
    "inferno": "燃烧弹",
    "molotov": "燃烧瓶",
}

DEFAULT_INTERNAL_TRANSITION_POOL: list[tuple[str, float, str, float]] = [
    ("fadewhite", 0.14, "高能闪白", 0.42),
    ("hblur", 0.15, "水平动态模糊", 0.24),
    ("whip_blur_left", 0.15, "左向动模急甩", 0.17),
    ("whip_blur_right", 0.15, "右向动模急甩", 0.17),
]


def _pick_random_internal_transition(
    rng: random.Random,
    history: list[str],
    pool: list[tuple[str, float, str, float]] | None = None,
) -> tuple[str, float, str]:
    candidates = list(pool) if pool else list(DEFAULT_INTERNAL_TRANSITION_POOL)
    if len(history) >= 2 and history[-1] == history[-2] and len(candidates) > 1:
        filtered = [c for c in candidates if c[0] != history[-1]]
        if filtered:
            candidates = filtered

    total_w = sum(c[3] for c in candidates)
    r = rng.uniform(0.0, max(1e-6, total_w))
    acc = 0.0
    for code, dur, label, w in candidates:
        acc += w
        if r <= acc:
            history.append(code)
            return code, dur, label
    code, dur, label, _ = candidates[0]
    history.append(code)
    return code, dur, label


def fmt_weapon(w: str) -> str:
    wl = str(w).lower().strip()
    if wl.startswith("weapon_"):
        wl = wl[7:]
    if wl in WEAPON_CN:
        return WEAPON_CN[wl]
    # Handle platform custom skin prefixes/suffixes (e.g. '5e_2023pass3_ak47', 'm4a1_silencer_skin')
    for k in sorted(WEAPON_CN.keys(), key=len, reverse=True):
        cn = WEAPON_CN[k]
        if wl == k or wl.startswith(k + "_") or wl.endswith("_" + k) or (f"_{k}_" in wl):
            return cn
    base = wl.split("_")[-1] if wl.startswith("5e_") else wl.split("_", 1)[0]
    if base in WEAPON_CN:
        return WEAPON_CN[base]
    return wl.upper()


def qualifies_for_enemy_pov(kill: dict) -> bool:
    if kill.get("thrusmoke", False):
        return False
    if float(kill.get("victim_flash", 0.0)) >= 1.85:
        return False
    if kill.get("victim_pre_damaged_attacker", False):
        return True
    if float(kill.get("victim_aim_error_deg", 180.0)) <= 52.0 and float(kill.get("distance", 99.0)) <= 42.0:
        return True
    return False


def qualifies_for_duel_3p(kill: dict) -> bool:
    dcfg = kill.get("duel_3p_cfg")
    if isinstance(dcfg, dict) and dcfg.get("qualifies"):
        return True
    return False


def preview_highlight_camera_tags(
    hl: MultiKillHighlight,
    director_cfg: DirectorConfig,
    is_match_mvp: bool = False,
    enemy_pov_mode: str = "auto",
) -> str:
    """Builds a human-friendly live preview string of the active camera recipe for UI highlight cards."""
    parts: list[str] = []
    if is_match_mvp and (director_cfg.enable_mvp_showcase or director_cfg.intro_mode == "mvp_low_angle"):
        parts.append("🏆全场最佳仰拍慢镜+铭牌")
    elif director_cfg.intro_mode == "mvp_low_angle":
        parts.append("🏆英雄低机位仰拍")
    elif director_cfg.intro_mode == "global_drop":
        sky = (hl.global_cam_profile or {}).get("is_open_sky", True)
        parts.append("🦅全局高空俯冲入眼" if sky else "🦅室内广角战术俯冲")
    elif director_cfg.intro_mode == "ots_track":
        parts.append("🎥越肩潜行推进")
    elif director_cfg.intro_mode == "instant_pov":
        parts.append("⚡零前奏瞬切主视角")
    else:
        parts.append("🎯120°高低弧入眼")

    if hl.is_preaim_or_entry and hl.kill_count <= 2:
        parts.append("⌖预瞄搜点长前摇")

    if director_cfg.enable_duel_3p:
        duel_cnt = sum(1 for k in hl.kills if qualifies_for_duel_3p(k))
        if duel_cnt > 0:
            use_cnt = min(duel_cnt, max(1, director_cfg.max_duel_3p_per_round))
            parts.append(f"⚔️对枪3P同框×{use_cnt}")

    if director_cfg.enable_global_overview and director_cfg.intro_mode != "global_drop":
        parts.append("🦅全局战场态势")

    epov_cnt = sum(1 for k in hl.kills if qualifies_for_enemy_pov(k))
    if enemy_pov_mode == "force":
        use_epov = max(1, epov_cnt if hl.kill_count >= 2 else 1)
        parts.append(f"👁必带受害者POV×{use_epov}")
    elif enemy_pov_mode == "auto" and director_cfg.enable_enemy_pov and epov_cnt > 0:
        parts.append(f"👁受害者POV×{epov_cnt}")

    if director_cfg.enable_outro_pullback:
        parts.append("🌅高空拉升收尾")
    return " + ".join(parts)


def _build_mvp_plaque_metadata(hl: MultiKillHighlight, is_match_mvp: bool = True) -> dict:
    map_cn = MAP_DISPLAY_NAMES.get(hl.map_name.lower(), hl.map_name.upper())
    wpns = " / ".join(fmt_weapon(w) for w in hl.weapons[:2]) or "主战武器"
    k_tier = {
        1: ("预瞄破点 1K" if hl.is_preaim_or_entry else "精准单杀 1K"),
        2: ("突破双杀 2K" if hl.is_preaim_or_entry else "双杀连斩 2K"),
        3: "三杀爆发 3K",
        4: "四杀统治 4K",
        5: "五杀封神 ACE",
    }.get(hl.kill_count, f"{hl.kill_count}杀高光")
    first_loc = next((k["callout"] for k in hl.kills if k.get("callout")), "核心战区")
    rating = (
        "SSS+"
        if hl.kill_count >= 5
        else ("SSS" if (hl.kill_count == 4 or hl.is_clutch) else ("SS+" if (hl.kill_count == 3 or hl.is_preaim_or_entry) else "SS"))
    )
    clutch_txt = f"  |  1v{hl.clutch_v_count} 残局逆转" if hl.is_clutch and hl.clutch_v_count >= 1 else ""
    tac_txt = f"  |  {hl.tactical_tags[0]}" if (not clutch_txt and hl.tactical_tags) else ""
    return {
        "header_cn": "全场最佳  //  PLAY OF THE MATCH" if is_match_mvp else "本局高光主角  //  ROUND MVP",
        "player_name": hl.player_name,
        "team_side": hl.team_side,
        "team_cn": "CT · 反恐精英" if hl.team_side == "CT" else "T · 恐怖分子",
        "weapons_label": wpns,
        "primary_weapon_raw": hl.weapons[0] if hl.weapons else "ak47",
        "round_label": f"第 {hl.round_num:02d} 回合{' · 手枪局' if hl.is_pistol_round else ''}  |  {k_tier}",
        "stats_label": f"爆头率 {hl.hs_rate_str}" + clutch_txt + tac_txt,
        "arena_label": f"{map_cn} · {first_loc}",
        "rating": rating,
        "score": int(round(hl.score)),
    }


def build_round_edit_plan(
    hl: MultiKillHighlight,
    prefix: str,
    enable_enemy_pov: bool = True,
    enable_3d_cam: bool = True,
    slowmo_factor: float = 0.48,
    director_cfg: DirectorConfig | None = None,
    nav_graph: MapWalkedNavGraph | None = None,
    is_match_mvp: bool = False,
    enemy_pov_mode: str = "auto",
    show_full_hud: bool | None = None,
    rng_seed: int | None = None,
) -> RoundEditPlan:
    """
    Generates HLAE TakeList & Edit Storyboard for any 1K / 2K / 3K / 4K / 5K tactical node
    under any DirectorConfig, supporting per-node Victim 1st-Person POV control (`enemy_pov_mode`:
    'force' = guaranteed >=1 victim POV, 'off' = disabled on this node, 'auto' = style heuristic).
    """
    if director_cfg is None:
        dcfg = DirectorConfig.from_style_template("classic_tactical")
        dcfg.enable_enemy_pov = bool(enable_enemy_pov)
        dcfg.slowmo_factor = float(slowmo_factor)
        if not enable_3d_cam:
            dcfg.intro_mode = "instant_pov"
            dcfg.enable_inter_bridge = False
            dcfg.enable_outro_pullback = False
            dcfg.enable_mvp_showcase = False
            dcfg.enable_duel_3p = False
            dcfg.enable_global_overview = False
    else:
        dcfg = director_cfg

    rng = random.Random(rng_seed) if rng_seed is not None else random.SystemRandom()
    tr = hl.tickrate
    s_ticks = lambda sec: int(round(sec * tr))
    kills = hl.kills
    n_kills = len(kills)

    slow_val = float(dcfg.slowmo_factor)
    grade_id = dcfg.color_grade_id
    flash_boost = float(dcfg.impact_flash_boost)
    t_pool = list(dcfg.transition_pool) if dcfg.transition_pool else list(DEFAULT_INTERNAL_TRANSITION_POOL)
    # Intra-round cuts NEVER use white flash (`fadewhite`) so white flash-cuts stay 100% exclusive to NEW ROUND boundaries!
    intra_t_pool = [c for c in t_pool if c[0] != "fadewhite"] or [
        ("hblur", 0.12, "水平动态模糊", 0.50),
        ("fade", 0.12, "平滑无痕衔接", 0.50),
    ]

    # 1) Record ONE unified continuous Protagonist 1st-Person POV take across the whole round's kill span!
    #    Long time gaps inside the same round are smoothly accelerated via Time-Warp Speed-Ramp (`⏩ 同局转点加速`)
    #    instead of splitting into disconnected takes or inserting disorienting flash-cuts mid-round.
    clusters: list[list[dict]] = [list(kills)]
    wide_gap_second_kill: dict | None = None
    for idx_kg in range(1, n_kills):
        if (kills[idx_kg]["tick"] - kills[idx_kg - 1]["tick"]) / max(1.0, tr) >= 4.8:
            wide_gap_second_kill = kills[idx_kg]
            break

    pre_buf_sec = 3.10 if (n_kills <= 2 or hl.is_preaim_or_entry) else 2.35
    first_kt_all = kills[0]["tick"]
    last_kt_all = kills[-1]["tick"]
    p_start_t = max(
        hl.round_start_tick + 32,
        max(hl.round_freeze_tick - s_ticks(0.5), first_kt_all - s_ticks(pre_buf_sec)),
    )
    p_end_t = last_kt_all + s_ticks(2.50)
    p_goto_t = max(hl.round_start_tick + 32, p_start_t - s_ticks(3.5))
    player_takes: list[HlaeTakeSpec] = [
        HlaeTakeSpec(
            take_name=f"{prefix}_plz_c1",
            mode="POV",
            steam_id=hl.player_steamid,
            player_name=hl.player_name,
            kill_tick=last_kt_all,
            goto_tick=p_goto_t,
            start_tick=p_start_t,
            end_tick=p_end_t,
            clear_deathmsg=True,
        )
    ]

    # 3) Select top Third-Person Duel ('CAM_DUEL_3P') kills first so Enemy POV & Duel 3P complement rather than collide
    duel_takes: list[HlaeTakeSpec] = []
    kill_idx_to_duel_take: dict[int, HlaeTakeSpec] = {}
    if dcfg.enable_duel_3p:
        qual_duels = [k for k in kills if qualifies_for_duel_3p(k)]
        qual_duels.sort(key=lambda x: float((x.get("duel_3p_cfg") or {}).get("score", 0.0)), reverse=True)
        max_d = max(1, int(dcfg.max_duel_3p_per_round))
        chosen_duels = qual_duels[:max_d]
        for dk in sorted(chosen_duels, key=lambda x: x["kill_index"]):
            ki = dk["kill_index"]
            kt = dk["tick"]
            dt_name = f"{prefix}_duel3p_k{ki}"
            st = max(hl.round_start_tick + 36, kt - s_ticks(1.75))
            et = kt + s_ticks(1.35)
            gt = max(hl.round_start_tick + 28, st - s_ticks(2.4))
            d_cfg = dict(dk.get("duel_3p_cfg") or {})
            d_cfg["kill_tick"] = int(kt)
            dspec = HlaeTakeSpec(
                take_name=dt_name,
                mode="CAM_DUEL_3P",
                steam_id=dk["victim_steamid"],
                player_name=dk["victim_name"],
                kill_tick=kt,
                goto_tick=gt,
                start_tick=st,
                end_tick=et,
                clear_deathmsg=(ki == 1),
                duel_cfg=d_cfg,
                show_deathnotices=True,
            )
            duel_takes.append(dspec)
            kill_idx_to_duel_take[ki] = dspec

    # 4) Enemy 1st-Person Victim POV takes (respecting per-card `enemy_pov_mode`: 'force' | 'off' | 'auto')
    enemy_takes: list[HlaeTakeSpec] = []
    kill_idx_to_enemy_take: dict[int, HlaeTakeSpec] = {}
    has_non_pov_intro = dcfg.intro_mode != "instant_pov" or dcfg.enable_mvp_showcase
    if enemy_pov_mode == "off":
        want_epov, force_epov = False, False
    elif enemy_pov_mode == "force":
        want_epov, force_epov = True, True
    else:
        want_epov, force_epov = bool(dcfg.enable_enemy_pov), False

    def _make_enemy_take(k_obj: dict) -> HlaeTakeSpec:
        ki_loc = k_obj["kill_index"]
        kt_loc = k_obj["tick"]
        st_loc = max(hl.round_freeze_tick, kt_loc - s_ticks(1.95))
        et_loc = kt_loc + s_ticks(0.85)
        gt_loc = max(hl.round_start_tick + 32, st_loc - s_ticks(2.5))
        return HlaeTakeSpec(
            take_name=f"{prefix}_enemy_k{ki_loc}",
            mode="POV",
            steam_id=k_obj["victim_steamid"],
            player_name=k_obj["victim_name"],
            kill_tick=kt_loc,
            goto_tick=gt_loc,
            start_tick=st_loc,
            end_tick=et_loc,
            clear_deathmsg=True,
        )

    if want_epov:
        for k in kills:
            ki = k["kill_index"]
            if has_non_pov_intro and ki == 1 and not (force_epov and n_kills == 1):
                continue
            if ki in kill_idx_to_duel_take and dcfg.style_id != "allstar_director_cut" and not force_epov:
                continue
            if qualifies_for_enemy_pov(k):
                espec = _make_enemy_take(k)
                enemy_takes.append(espec)
                kill_idx_to_enemy_take[ki] = espec

        # Guarantee at least 1 Victim 1st-Person POV when user explicitly checked '👁 受害者视角' ('force') on this card!
        if force_epov and not enemy_takes and kills:
            def _victim_pov_rank(k_cand: dict) -> tuple:
                ki_c = k_cand["kill_index"]
                # If kill #2+ is too tightly glued (<0.65s) to previous kill, prefer kill #1 or wide-gap kill so sub-group splits cleanly
                prev_dt = 99.0
                if ki_c > 1:
                    prev_dt = (k_cand["tick"] - kills[ki_c - 2]["tick"]) / max(1.0, tr)
                glued_penalty = 1 if (ki_c > 1 and prev_dt < 0.65) else 0
                intro_overlap_pen = 1 if (has_non_pov_intro and ki_c == 1 and n_kills > 1 and glued_penalty == 0) else 0
                return (
                    1 if k_cand.get("thrusmoke", False) else 0,
                    glued_penalty,
                    intro_overlap_pen,
                    round(float(k_cand.get("victim_flash", 0.0)), 2),
                    0 if k_cand.get("victim_pre_damaged_attacker", False) else 1,
                    float(k_cand.get("victim_aim_error_deg", 180.0)),
                )

            best_vk = min(kills, key=_victim_pov_rank)
            espec_f = _make_enemy_take(best_vk)
            enemy_takes.append(espec_f)
            kill_idx_to_enemy_take[best_vk["kill_index"]] = espec_f

    # 5) 3D Camera Takes: MVP Showcase, Opening Intro, Mid-Round Global Overview, Clutch Cam, Finale Pullback
    cam_takes: list[HlaeTakeSpec] = []
    mvp_cam_take: HlaeTakeSpec | None = None
    intro_cam_take: HlaeTakeSpec | None = None
    mid_global_take: HlaeTakeSpec | None = None
    mid_global_before_cluster: int = -1
    outro_cam_take: HlaeTakeSpec | None = None
    clutch_cam_take: HlaeTakeSpec | None = None

    k1_tick = kills[0]["tick"]
    last_kill_tick = kills[-1]["tick"]
    if hl.is_preaim_or_entry and n_kills <= 2:
        lead_sec = 1.65 if dcfg.intro_mode == "instant_pov" else 1.85
    elif n_kills == 1:
        lead_sec = 1.32 if dcfg.intro_mode == "instant_pov" else 1.48
    else:
        lead_sec = 0.86 if dcfg.intro_mode == "instant_pov" else 1.08
    p1_entry_tick = max(player_takes[0].start_tick + s_ticks(0.16), k1_tick - s_ticks(lead_sec))
    outro_handover_tick = last_kill_tick + s_ticks(1.08)
    cam_summary: list[str] = []

    # 5a) Play-of-the-Match / Round MVP Low-Angle Upward Slow-Mo Showcase ('CAM_MVP_SHOWCASE')
    want_mvp_here = (dcfg.intro_mode == "mvp_low_angle") or (dcfg.enable_mvp_showcase and is_match_mvp)
    if want_mvp_here:
        mvp_prof = dict(hl.mvp_profile or {
            "mvp_side": 1,
            "start_radius": 78.0,
            "end_radius": 64.0,
            "start_angle_deg": 35.0,
            "end_angle_deg": 50.0,
            "z_offset_from_eye": -31.0,
            "look_z_offset_from_eye": -7.0,
            "framing_yaw_shift_deg": -14.2,
        })
        # Capture ~1.14s of live pre-combat movement -> stretched at 0.35x into ~3.25s slow-mo hero reveal!
        mvp_end_t = max(hl.round_start_tick + 90, p1_entry_tick - s_ticks(0.12))
        mvp_start_t = max(hl.round_start_tick + 36, mvp_end_t - s_ticks(1.16))
        if mvp_end_t - mvp_start_t < s_ticks(0.85):
            mvp_end_t = min(k1_tick - s_ticks(0.25), mvp_start_t + s_ticks(1.00))
        m_st = max(hl.round_start_tick + 28, mvp_start_t - s_ticks(0.14))
        m_et = mvp_end_t + s_ticks(0.14)
        m_gt = max(hl.round_start_tick + 20, m_st - s_ticks(2.3))
        mvp_prof["mvp_start_tick"] = int(mvp_start_t)
        mvp_prof["mvp_end_tick"] = int(mvp_end_t)

        mvp_cam_take = HlaeTakeSpec(
            take_name=f"{prefix}_cam_mvp",
            mode="CAM_MVP_SHOWCASE",
            steam_id=hl.player_steamid,
            player_name=hl.player_name,
            kill_tick=k1_tick,
            goto_tick=m_gt,
            start_tick=m_st,
            end_tick=m_et,
            clear_deathmsg=True,
            mvp_cfg=mvp_prof,
        )
        cam_takes.append(mvp_cam_take)
        cam_summary.append("🏆全场最佳低机位仰拍慢镜")

    # 5b) Opening Camera Primitive (when intro_mode is orbit_120, global_drop, or ots_track)
    eff_intro = dcfg.intro_mode
    if eff_intro == "mvp_low_angle":
        # mvp_cam_take above serves as the opening shot directly
        pass
    elif eff_intro == "global_drop":
        drop_dur_sec = 2.35
        dr_st = max(hl.round_start_tick + 40, p1_entry_tick - s_ticks(drop_dur_sec))
        dr_et = p1_entry_tick
        if dr_et - dr_st < s_ticks(1.50):
            dr_et = min(k1_tick - s_ticks(0.40), dr_st + s_ticks(1.75))
            p1_entry_tick = max(player_takes[0].start_tick, dr_et)
        c_st = max(hl.round_start_tick + 30, dr_st - s_ticks(0.15))
        c_et = dr_et + s_ticks(0.15)
        c_gt = max(hl.round_start_tick + 22, c_st - s_ticks(2.4))

        g_prof = dict(hl.global_cam_profile or {
            "is_open_sky": True,
            "start_pos": [hl.opening_pos[0] - 180.0, hl.opening_pos[1] - 180.0, hl.opening_pos[2] + 165.0],
            "pan_pos": [hl.opening_pos[0] - 140.0, hl.opening_pos[1] - 150.0, hl.opening_pos[2] + 150.0],
            "focus_look": [hl.opening_pos[0], hl.opening_pos[1], hl.opening_pos[2] - 16.0],
            "fov": 88.0,
        })
        g_prof["drop_start_tick"] = int(dr_st)
        g_prof["drop_end_tick"] = int(dr_et)
        intro_cam_take = HlaeTakeSpec(
            take_name=f"{prefix}_cam_intro",
            mode="CAM_GLOBAL_DROP",
            steam_id=hl.player_steamid,
            player_name=hl.player_name,
            kill_tick=k1_tick,
            goto_tick=c_gt,
            start_tick=c_st,
            end_tick=c_et,
            clear_deathmsg=True,
            global_cfg=g_prof,
        )
        cam_takes.append(intro_cam_take)
        cam_summary.append("🦅全局鸟瞰俯冲入眼")

    elif eff_intro == "ots_track":
        ots_dur_sec = 1.85
        ot_st = max(hl.round_start_tick + 40, p1_entry_tick - s_ticks(ots_dur_sec))
        ot_et = p1_entry_tick
        if ot_et - ot_st < s_ticks(1.25):
            ot_et = min(k1_tick - s_ticks(0.40), ot_st + s_ticks(1.45))
            p1_entry_tick = max(player_takes[0].start_tick, ot_et)
        c_st = max(hl.round_start_tick + 30, ot_st - s_ticks(0.14))
        c_et = ot_et + s_ticks(0.14)
        c_gt = max(hl.round_start_tick + 22, c_st - s_ticks(2.3))

        prof = hl.orbit_profile or {"orbit_dir": 1}
        ots_cfg = {
            "shoulder_dir": int(prof.get("orbit_dir", 1)),
            "ots_start_tick": int(ot_st),
            "ots_end_tick": int(ot_et),
        }
        intro_cam_take = HlaeTakeSpec(
            take_name=f"{prefix}_cam_intro",
            mode="CAM_OTS_TRACK",
            steam_id=hl.player_steamid,
            player_name=hl.player_name,
            kill_tick=k1_tick,
            goto_tick=c_gt,
            start_tick=c_st,
            end_tick=c_et,
            clear_deathmsg=True,
            orbit_cfg=ots_cfg,
        )
        cam_takes.append(intro_cam_take)
        cam_summary.append("🎥越肩潜行推进")

    elif eff_intro == "orbit_120":
        orbit_dur_sec = 2.25
        orb_st = max(hl.round_start_tick + 40, p1_entry_tick - s_ticks(orbit_dur_sec))
        orb_et = p1_entry_tick
        if orb_et - orb_st < s_ticks(1.45):
            orb_et = min(k1_tick - s_ticks(0.45), orb_st + s_ticks(1.70))
            p1_entry_tick = max(player_takes[0].start_tick, orb_et)

        c_st = max(hl.round_start_tick + 32, orb_st - s_ticks(0.16))
        c_et = orb_et + s_ticks(0.16)
        c_gt = max(hl.round_start_tick + 24, c_st - s_ticks(2.5))

        prof = hl.orbit_profile or {"orbit_dir": 1, "radii": [118.0] * 9}
        arc_mode = rng.choice(["high_to_low", "low_to_high"])
        orbit_cfg = {
            "orbit_dir": int(prof.get("orbit_dir", 1)),
            "radii": prof.get("radii", [118.0] * 9),
            "arc_mode": arc_mode,
            "sweep_deg": 120.0,
            "orbit_start_tick": int(orb_st),
            "orbit_end_tick": int(orb_et),
        }
        intro_cam_take = HlaeTakeSpec(
            take_name=f"{prefix}_cam_intro",
            mode="CAM_TRAIL",
            steam_id=hl.player_steamid,
            player_name=hl.player_name,
            kill_tick=k1_tick,
            goto_tick=c_gt,
            start_tick=c_st,
            end_tick=c_et,
            clear_deathmsg=True,
            orbit_cfg=orbit_cfg,
        )
        cam_takes.append(intro_cam_take)
        cam_summary.append("🎯120°高低弧入眼")
    else:
        cam_summary.append("⚡零前奏瞬切主视角")

    # 5c) Pre-Action Global Battlefield Overview ('CAM_GLOBAL_OVERVIEW') when explicitly enabled alongside non-global intro
    if dcfg.enable_global_overview and eff_intro != "global_drop":
        mid_global_before_cluster = 0
        g_end_t = max(hl.round_start_tick + 70, p1_entry_tick - s_ticks(0.20))
        g_start_t = max(hl.round_start_tick + 36, g_end_t - s_ticks(1.35))
        mg_st = max(hl.round_start_tick + 28, g_start_t - s_ticks(0.12))
        mg_et = g_end_t + s_ticks(0.12)
        mg_gt = max(hl.round_start_tick + 20, mg_st - s_ticks(2.2))
        mid_g_prof = dict(hl.global_cam_profile or {})
        mid_g_prof["overview_start_tick"] = int(g_start_t)
        mid_g_prof["overview_end_tick"] = int(g_end_t)
        mid_global_take = HlaeTakeSpec(
            take_name=f"{prefix}_cam_global_est",
            mode="CAM_GLOBAL_OVERVIEW",
            steam_id=hl.player_steamid,
            player_name=hl.player_name,
            kill_tick=k1_tick,
            goto_tick=mg_gt,
            start_tick=mg_st,
            end_tick=mg_et,
            clear_deathmsg=True,
            global_cfg=mid_g_prof,
        )
        cam_takes.append(mid_global_take)
        cam_summary.append("🦅战前全局战场俯瞰")
    _ = wide_gap_second_kill

    # 5d) 1vN Clutch Arena Alert Camera
    if dcfg.has_any_3d_cam and hl.is_clutch and hl.clutch_v_count >= 2 and hl.last_teammate_death:
        ctick = hl.clutch_start_tick
        post_clutch_kills = [k for k in kills if k["tick"] > ctick and k["kill_index"] > 1]
        if post_clutch_kills:
            lad = hl.last_teammate_death
            arena = select_arena_camera(hl.map_name, lad["X"], lad["Y"])
            if arena:
                cl_st = max(hl.round_freeze_tick, ctick - s_ticks(0.60))
                cl_et = ctick + s_ticks(1.65)
                cl_gt = max(hl.round_start_tick + 32, cl_st - s_ticks(2.2))
                clutch_cam_take = HlaeTakeSpec(
                    take_name=f"{prefix}_cam_clutch",
                    mode="CAM_ARENA",
                    steam_id=hl.player_steamid,
                    player_name=hl.player_name,
                    kill_tick=ctick,
                    goto_tick=cl_gt,
                    start_tick=cl_st,
                    end_tick=cl_et,
                    clear_deathmsg=True,
                    arena_cam=arena,
                )
                cam_takes.append(clutch_cam_take)

    # 5e) Finale Aerial Crane Pullback ('CAM_OUTRO_PULLBACK')
    if dcfg.enable_outro_pullback:
        oprof = hl.outro_profile or {"pull_yaw": 0.0, "pull_dist": 220.0, "pull_height": 145.0}
        out_st = outro_handover_tick - s_ticks(0.14)
        out_et = outro_handover_tick + s_ticks(2.60)
        out_gt = max(hl.round_start_tick + 32, out_st - s_ticks(2.2))
        outro_cfg = {
            "pull_yaw": float(oprof.get("pull_yaw", 0.0)),
            "pull_dist": float(oprof.get("pull_dist", 220.0)),
            "pull_height": float(oprof.get("pull_height", 145.0)),
            "pull_start_tick": int(outro_handover_tick),
            "pull_end_tick": int(out_et - s_ticks(0.08)),
        }
        outro_cam_take = HlaeTakeSpec(
            take_name=f"{prefix}_cam_outro",
            mode="CAM_OUTRO_PULLBACK",
            steam_id=hl.player_steamid,
            player_name=hl.player_name,
            kill_tick=last_kill_tick,
            goto_tick=out_gt,
            start_tick=out_st,
            end_tick=out_et,
            clear_deathmsg=False,
            outro_cfg=outro_cfg,
        )
        cam_takes.append(outro_cam_take)

    if duel_takes:
        cam_summary.append(f"⚔️对枪第三视角×{len(duel_takes)}")
    if enemy_takes:
        cam_summary.append(f"👁敌方视角×{len(enemy_takes)}")

    # 6) Assemble Storyboard Segments
    segments: list[EditSegmentSpec] = []
    trans_history: list[str] = []
    trans_summary: list[str] = []

    map_cn = MAP_DISPLAY_NAMES.get(hl.map_name.lower(), hl.map_name.upper())
    k_title_cn = {
        1: ("预瞄破点 ENTRY PICK" if hl.is_preaim_or_entry else "精准单杀 SINGLE PICK"),
        2: ("突破双杀 DOUBLE KILL" if hl.is_preaim_or_entry else "双杀连斩 DOUBLE KILL"),
        3: "三杀集锦 TRIPLE KILL",
        4: "四杀集锦 QUADRA KILL",
        5: "五杀封神 ACE",
    }.get(hl.kill_count, f"{hl.kill_count}杀高光")
    r_tag = f"第 {hl.round_num} 回合{'手枪局' if hl.is_pistol_round else ''}"
    loc0 = kills[0]["callout"]

    # 6a) Optional Opening MVP Low-Angle Slow-Mo Showcase Segment
    if mvp_cam_take is not None and mvp_cam_take.mvp_cfg is not None:
        mc = mvp_cam_take.mvp_cfg
        in_rel = max(0, mc["mvp_start_tick"] - mvp_cam_take.start_tick)
        out_rel = max(in_rel + s_ticks(0.85), mc["mvp_end_tick"] - mvp_cam_take.start_tick)
        plaque_meta = _build_mvp_plaque_metadata(hl, is_match_mvp=is_match_mvp or (dcfg.intro_mode == "mvp_low_angle"))
        mvp_trans = "zoomin" if intro_cam_take is None else "fade"
        segments.append(
            EditSegmentSpec(
                seg_id=f"{prefix}_s00_mvp",
                take_name=mvp_cam_take.take_name,
                kind="MVP_SHOWCASE",
                t_in_ticks_from_take_start=in_rel,
                t_out_ticks_from_take_start=out_rel,
                uniform_speed=0.35,  # ~1.12s game time -> ~3.2s silky frame-interpolated low-angle upward slow-mo!
                transition_out=mvp_trans,
                transition_dur=0.22,
                pov_title=f"★ 全场最佳特写 · {hl.player_name} · 低机位仰视慢镜",
                color_grade_id=grade_id,
                impact_flash_boost=flash_boost,
                mvp_plaque_meta=plaque_meta,
            )
        )

    # 6b) Optional Pre-Action Global Overview Establishing Segment (when single cluster + non-global intro)
    if mid_global_take is not None and mid_global_before_cluster == 0 and mid_global_take.global_cfg is not None:
        gc = mid_global_take.global_cfg
        in_rel = max(0, gc["overview_start_tick"] - mid_global_take.start_tick)
        out_rel = max(in_rel + s_ticks(0.85), gc["overview_end_tick"] - mid_global_take.start_tick)
        segments.append(
            EditSegmentSpec(
                seg_id=f"{prefix}_s00_global_est",
                take_name=mid_global_take.take_name,
                kind="CAM_GLOBAL_OVERVIEW",
                t_in_ticks_from_take_start=in_rel,
                t_out_ticks_from_take_start=out_rel,
                transition_out="zoomin",
                transition_dur=0.18,
                pov_title=f"◈ 全局战场态势 · {map_cn}{(' · ' + loc0) if loc0 else ''} · 交火布局俯瞰",
                color_grade_id=grade_id,
                impact_flash_boost=flash_boost,
            )
        )

    # 6c) Opening Camera Segment (orbit_120 / global_drop / ots_track)
    if intro_cam_take is not None:
        show_hero_text = mvp_cam_take is None  # Avoid redundant giant hero title right after MVP plaque
        if intro_cam_take.mode == "CAM_GLOBAL_DROP" and intro_cam_take.global_cfg is not None:
            gc = intro_cam_take.global_cfg
            in_rel = max(0, gc["drop_start_tick"] - intro_cam_take.start_tick)
            out_rel = max(in_rel + s_ticks(1.4), gc["drop_end_tick"] - intro_cam_take.start_tick + s_ticks(0.08))
            sky_tag = "高空全局鸟瞰俯冲" if gc.get("is_open_sky", True) else "广角战术俯冲"
            segments.append(
                EditSegmentSpec(
                    seg_id=f"{prefix}_s01_intro",
                    take_name=intro_cam_take.take_name,
                    kind="CAM_GLOBAL_DROP",
                    t_in_ticks_from_take_start=in_rel,
                    t_out_ticks_from_take_start=out_rel,
                    transition_out="fade",
                    transition_dur=0.18,
                    pov_title=f"◈ {map_cn} · {r_tag}{(' · ' + loc0) if loc0 else ''} · {sky_tag}入眼",
                    hero_title=(f"{hl.player_name}  ·  {r_tag}{k_title_cn.split()[0]}" if show_hero_text else None),
                    hero_sub=(f"ROUND {hl.round_num}  |  {hl.hs_rate_str}  |  {hl.badge_title}" if show_hero_text else None),
                    color_grade_id=grade_id,
                    impact_flash_boost=flash_boost,
                )
            )
        elif intro_cam_take.mode == "CAM_OTS_TRACK" and intro_cam_take.orbit_cfg is not None:
            oc = intro_cam_take.orbit_cfg
            in_rel = max(0, oc["ots_start_tick"] - intro_cam_take.start_tick)
            out_rel = max(in_rel + s_ticks(1.1), oc["ots_end_tick"] - intro_cam_take.start_tick + s_ticks(0.08))
            segments.append(
                EditSegmentSpec(
                    seg_id=f"{prefix}_s01_intro",
                    take_name=intro_cam_take.take_name,
                    kind="CAM_OTS_INTRO",
                    t_in_ticks_from_take_start=in_rel,
                    t_out_ticks_from_take_start=out_rel,
                    transition_out="fade",
                    transition_dur=0.18,
                    pov_title=f"▶ {map_cn} · {r_tag}{(' · ' + loc0) if loc0 else ''} · 越肩战术潜行入眼",
                    hero_title=(f"{hl.player_name}  ·  {r_tag}{k_title_cn.split()[0]}" if show_hero_text else None),
                    hero_sub=(f"ROUND {hl.round_num}  |  {hl.hs_rate_str}  |  {hl.badge_title}" if show_hero_text else None),
                    color_grade_id=grade_id,
                    impact_flash_boost=flash_boost,
                )
            )
        elif intro_cam_take.orbit_cfg is not None:
            oc = intro_cam_take.orbit_cfg
            in_rel = max(0, oc["orbit_start_tick"] - intro_cam_take.start_tick)
            out_rel = max(in_rel + s_ticks(1.3), oc["orbit_end_tick"] - intro_cam_take.start_tick + s_ticks(0.08))
            arc_cn = "高位俯冲弧" if oc.get("arc_mode") == "high_to_low" else "低位掠升弧"
            segments.append(
                EditSegmentSpec(
                    seg_id=f"{prefix}_s01_intro",
                    take_name=intro_cam_take.take_name,
                    kind="CAM_INTRO",
                    t_in_ticks_from_take_start=in_rel,
                    t_out_ticks_from_take_start=out_rel,
                    transition_out="fade",
                    transition_dur=0.18,
                    pov_title=f"{map_cn} · {r_tag}{(' · ' + loc0) if loc0 else ''} · 3D 120°{arc_cn}入眼",
                    hero_title=(f"{hl.player_name}  ·  {r_tag}{k_title_cn.split()[0]}" if show_hero_text else None),
                    hero_sub=(f"ROUND {hl.round_num}  |  {hl.hs_rate_str}  |  {hl.badge_title}" if show_hero_text else None),
                    color_grade_id=grade_id,
                    impact_flash_boost=flash_boost,
                )
            )

    clutch_inserted = False
    first_post_clutch_ki = None
    if hl.is_clutch and hl.clutch_v_count >= 2:
        after = [k["kill_index"] for k in kills if k["tick"] > hl.clutch_start_tick and k["kill_index"] > 1]
        if after:
            first_post_clutch_ki = after[0]

    for c_idx, cl in enumerate(clusters):
        p_take = player_takes[c_idx]

        # Insert Mid-Round Global Battlefield Overview right before Cluster 2 if scheduled
        if mid_global_take is not None and mid_global_before_cluster == c_idx and c_idx > 0 and mid_global_take.global_cfg is not None:
            gc = mid_global_take.global_cfg
            in_rel = max(0, gc["overview_start_tick"] - mid_global_take.start_tick)
            out_rel = max(in_rel + s_ticks(0.80), gc["overview_end_tick"] - mid_global_take.start_tick)
            c_loc = cl[0].get("callout") or "交火区"
            trans_summary.append("战术俯冲推进")
            segments.append(
                EditSegmentSpec(
                    seg_id=f"{prefix}_s_global_c{c_idx + 1}",
                    take_name=mid_global_take.take_name,
                    kind="CAM_GLOBAL_OVERVIEW",
                    t_in_ticks_from_take_start=in_rel,
                    t_out_ticks_from_take_start=out_rel,
                    transition_out="zoomin",
                    transition_dur=0.16,
                    pov_title=f"◈ 全局战场态势 · {map_cn} · {c_loc} 战术推进",
                    color_grade_id=grade_id,
                    impact_flash_boost=flash_boost,
                )
            )

        sub_groups: list[list[dict]] = []
        for k in cl:
            if not sub_groups:
                sub_groups.append([k])
            else:
                prev_k = sub_groups[-1][-1]
                dt = (k["tick"] - prev_k["tick"]) / tr
                has_epov = k["kill_index"] in kill_idx_to_enemy_take
                has_special = has_epov or (k["kill_index"] in kill_idx_to_duel_take)
                eff_gap = min(0.65, dcfg.sub_cut_gap_sec) if (force_epov and has_epov) else dcfg.sub_cut_gap_sec
                if dt >= eff_gap and has_special:
                    sub_groups.append([k])
                elif (k["kill_index"] in kill_idx_to_duel_take) and dt >= 0.72:
                    sub_groups.append([k])
                else:
                    sub_groups[-1].append(k)

        for sg_idx, sg in enumerate(sub_groups):
            first_k = sg[0]
            last_k = sg[-1]
            is_very_last = (c_idx == len(clusters) - 1) and (sg_idx == len(sub_groups) - 1)
            is_first_player_shot = (c_idx == 0) and (sg_idx == 0)
            is_clutch_turn_here = (
                not clutch_inserted
                and first_post_clutch_ki is not None
                and any(k["kill_index"] == first_post_clutch_ki for k in sg)
            )

            if is_clutch_turn_here and clutch_cam_take is not None:
                clutch_inserted = True
                t_code, t_dur, t_lbl = _pick_random_internal_transition(rng, trans_history, intra_t_pool)
                trans_summary.append(t_lbl)
                cam_lbl = clutch_cam_take.arena_cam["name"] if clutch_cam_take.arena_cam else "残局视角"
                segments.append(
                    EditSegmentSpec(
                        seg_id=f"{prefix}_s_clutch_{first_k['kill_index']}",
                        take_name=clutch_cam_take.take_name,
                        kind="CLUTCH_CAM",
                        t_in_ticks_from_take_start=s_ticks(0.10),
                        t_out_ticks_from_take_start=clutch_cam_take.end_tick - clutch_cam_take.start_tick - s_ticks(0.10),
                        transition_out=t_code,
                        transition_dur=t_dur,
                        pov_title=f"{map_cn} · {cam_lbl} · 队友阵亡陷入 1v{hl.clutch_v_count} 绝境",
                        danger_alert=f"⚠ 绝境残局 1v{hl.clutch_v_count}  ·  孤身迎敌",
                        heartbeat=True,
                        color_grade_id=grade_id,
                        impact_flash_boost=flash_boost,
                    )
                )

            # Optional Enemy Victim 1st-Person POV lead-in
            lead_enemy_k = next((k for k in sg if k["kill_index"] in kill_idx_to_enemy_take), None)
            if lead_enemy_k is not None:
                et = kill_idx_to_enemy_take[lead_enemy_k["kill_index"]]
                ekt_rel = lead_enemy_k["tick"] - et.start_tick
                lead_e_sec = 1.05 if dcfg.style_id == "phonk_hypercut" else 1.32
                e_in = max(0, ekt_rel - s_ticks(lead_e_sec))
                e_out = min(et.end_tick - et.start_tick, ekt_rel + s_ticks(0.50 if is_very_last else 0.44))
                e_spd = max(0.35, min(1.0, slow_val + (0.04 if not is_very_last else -0.04)))
                e_sw = (0.06, 0.26, e_spd) if slow_val < 0.95 else None

                desc_parts = ["CT" if hl.team_side == "T" else "T"]
                if lead_enemy_k["callout"]:
                    desc_parts.append(lead_enemy_k["callout"])
                if lead_enemy_k["victim_pre_damaged_attacker"]:
                    desc_parts.append(f"先手命中 {lead_enemy_k['pre_damage_amount']} 伤反被秒")
                else:
                    desc_parts.append(f"正面交火 {lead_enemy_k['distance']:.1f}m")

                e_tcode, e_tdur, e_tlbl = _pick_random_internal_transition(rng, trans_history, intra_t_pool)
                trans_summary.append(e_tlbl)

                segments.append(
                    EditSegmentSpec(
                        seg_id=f"{prefix}_s_ek{lead_enemy_k['kill_index']}",
                        take_name=et.take_name,
                        kind="ENEMY",
                        t_in_ticks_from_take_start=e_in,
                        t_out_ticks_from_take_start=e_out,
                        impact_ticks_from_take_start=[ekt_rel],
                        slowmo_window=e_sw,
                        transition_out=e_tcode,
                        transition_dur=e_tdur,
                        pov_title=f"敌方第一视角 · {lead_enemy_k['victim_name']}",
                        pov_sub="[" + " · ".join(desc_parts) + "]",
                        victim_name=str(lead_enemy_k["victim_name"]),
                        heartbeat=(hl.is_clutch and lead_enemy_k["attacker_hp"] <= 30),
                        color_grade_id=grade_id,
                        impact_flash_boost=flash_boost,
                    )
                )

            # Check if this sub-group features a Third-Person Dual-Framing Gunfight ('CAM_DUEL_3P')!
            # Note: On a 1K (`n_kills == 1`), never suppress the protagonist's 1st-Person POV crosshair showcase;
            # instead play a concise 3P duel lead-in and cut into the full 1st-Person pre-aim & headshot finale!
            duel_k_in_sg = next((k for k in sg if k["kill_index"] in kill_idx_to_duel_take), None)
            if duel_k_in_sg is not None and len(sg) == 1 and n_kills >= 2:
                # Single-kill duel showcase: render the complete gunfight peek, muzzle flash & opponent drop in 3P!
                dt_spec = kill_idx_to_duel_take[duel_k_in_sg["kill_index"]]
                dkt_rel = duel_k_in_sg["tick"] - dt_spec.start_tick
                d_in = max(0, dkt_rel - s_ticks(1.18))
                if is_very_last and outro_cam_take is not None:
                    d_out = min(dt_spec.end_tick - dt_spec.start_tick, (outro_handover_tick - dt_spec.start_tick) + s_ticks(0.10))
                else:
                    d_out = min(dt_spec.end_tick - dt_spec.start_tick, dkt_rel + s_ticks(0.95 if is_very_last else 0.72))

                d_spd = max(0.35, min(1.0, slow_val - 0.04))
                d_sw = (0.10, 0.34, d_spd) if slow_val < 0.95 else None
                wpn_label = fmt_weapon(duel_k_in_sg["weapon"])
                ki = duel_k_in_sg["kill_index"]
                loc_txt = f"{duel_k_in_sg['callout']} · " if duel_k_in_sg["callout"] else ""
                hs_txt = "一发爆头" if duel_k_in_sg["headshot"] else "对枪击杀"
                d_banner = f"◆ 3P DUEL  {ki}/{n_kills}  ·  {loc_txt}{wpn_label} {hs_txt} ({duel_k_in_sg['distance']:.1f}m)"
                if is_very_last and n_kills >= 5:
                    d_banner = f"★ ACE  5/5  ·  {wpn_label} 第三人称终结对决  ·  {hl.hs_rate_str} ★"

                if is_very_last:
                    d_tcode = "fade" if outro_cam_take is not None else None
                    d_tdur = 0.24 if outro_cam_take is not None else 0.0
                else:
                    d_tcode, d_tdur, d_tlbl = _pick_random_internal_transition(rng, trans_history, intra_t_pool)
                    trans_summary.append(d_tlbl)

                segments.append(
                    EditSegmentSpec(
                        seg_id=f"{prefix}_s_duel3p_k{ki}",
                        take_name=dt_spec.take_name,
                        kind="DUEL_3P",
                        t_in_ticks_from_take_start=d_in,
                        t_out_ticks_from_take_start=max(d_in + s_ticks(0.75), d_out),
                        impact_ticks_from_take_start=[dkt_rel],
                        slowmo_window=d_sw,
                        transition_out=d_tcode,
                        transition_dur=d_tdur,
                        pov_title=f"◆ 对枪第三视角 · {hl.player_name} VS {duel_k_in_sg['victim_name']}",
                        pov_sub=f"[{loc_txt}双人同框博弈 · 距离 {duel_k_in_sg['distance']:.1f}m · {wpn_label}]",
                        kill_banner=d_banner,
                        hero_title=(
                            f"{'ACE 五杀封神' if n_kills >= 5 else f'{n_kills}杀高光终结'}  ·  {hl.badge_title}"
                            if is_very_last
                            else None
                        ),
                        heartbeat=(hl.is_clutch and duel_k_in_sg["attacker_hp"] <= 30),
                        color_grade_id=grade_id,
                        impact_flash_boost=flash_boost,
                    )
                )
                continue

            # If multi-kill spray transfer starts with a Duel 3P kill (`sg[0]`), OR if this is a 1K (`n_kills == 1`) with Duel 3P,
            # show the gunfight in 3P first, then whip-cut into 1st-Person POV!
            sg_for_player = sg
            had_1k_duel_lead = False
            if duel_k_in_sg is not None and (
                (duel_k_in_sg["kill_index"] == sg[0]["kill_index"] and len(sg) >= 2) or (n_kills == 1)
            ):
                dt_spec = kill_idx_to_duel_take[duel_k_in_sg["kill_index"]]
                dkt_rel = duel_k_in_sg["tick"] - dt_spec.start_tick
                d_in = max(0, dkt_rel - s_ticks(1.08))
                d_out = min(dt_spec.end_tick - dt_spec.start_tick, dkt_rel + s_ticks(0.38))
                d_spd = max(0.35, min(1.0, slow_val))
                d_sw = (0.08, 0.22, d_spd) if slow_val < 0.95 else None
                wpn_label0 = fmt_weapon(duel_k_in_sg["weapon"])
                ki0 = duel_k_in_sg["kill_index"]
                loc_txt0 = f"{duel_k_in_sg['callout']} · " if duel_k_in_sg["callout"] else ""
                d_tcode, d_tdur, d_tlbl = _pick_random_internal_transition(rng, trans_history, intra_t_pool)
                trans_summary.append(d_tlbl)
                segments.append(
                    EditSegmentSpec(
                        seg_id=f"{prefix}_s_duel3p_lead_k{ki0}",
                        take_name=dt_spec.take_name,
                        kind="DUEL_3P",
                        t_in_ticks_from_take_start=d_in,
                        t_out_ticks_from_take_start=max(d_in + s_ticks(0.65), d_out),
                        impact_ticks_from_take_start=[dkt_rel],
                        slowmo_window=d_sw,
                        transition_out=d_tcode,
                        transition_dur=d_tdur,
                        pov_title=f"◆ 对枪第三视角 · {hl.player_name} VS {duel_k_in_sg['victim_name']}",
                        pov_sub=f"[{loc_txt0}破点对枪博弈 · {duel_k_in_sg['distance']:.1f}m · {wpn_label0}]",
                        kill_banner=f"◆ 3P DUEL  {ki0}/{n_kills}  ·  {wpn_label0} 对枪破点!",
                        color_grade_id=grade_id,
                        impact_flash_boost=flash_boost,
                    )
                )
                if len(sg) >= 2:
                    sg_for_player = sg[1:]
                    first_k = sg_for_player[0]
                    last_k = sg_for_player[-1]
                else:
                    had_1k_duel_lead = True

            # Standard Protagonist 1st-Person POV Segment
            min_tick_allowed = p_take.start_tick
            if sg_idx > 0:
                prev_sg_last_tick = sub_groups[sg_idx - 1][-1]["tick"]
                min_tick_allowed = max(min_tick_allowed, prev_sg_last_tick + s_ticks(0.32))
            elif len(sg_for_player) < len(sg):
                min_tick_allowed = max(min_tick_allowed, sg[0]["tick"] + s_ticks(0.20))

            if (
                is_first_player_shot
                and intro_cam_take is not None
                and len(sg_for_player) == len(sg)
                and lead_enemy_k is None
                and not had_1k_duel_lead
            ):
                raw_p_in_tick = max(min_tick_allowed, p1_entry_tick - s_ticks(0.10))
            else:
                if first_k.get("is_preaim_entry") or (hl.is_preaim_or_entry and n_kills <= 2):
                    p_in_lead = 1.40 if dcfg.style_id == "phonk_hypercut" else 1.78
                elif n_kills == 1:
                    p_in_lead = 1.15 if dcfg.style_id == "phonk_hypercut" else 1.42
                else:
                    p_in_lead = 0.85 if dcfg.style_id == "phonk_hypercut" else (1.05 if sg_idx == 0 else 0.90)
                raw_p_in_tick = max(min_tick_allowed, first_k["tick"] - s_ticks(p_in_lead))

            if is_very_last:
                if outro_cam_take is not None:
                    raw_p_out_tick = min(p_take.end_tick, outro_handover_tick + s_ticks(0.12))
                else:
                    raw_p_out_tick = min(p_take.end_tick, last_k["tick"] + s_ticks(2.45))
            elif sg_idx < len(sub_groups) - 1:
                nxt_tick = sub_groups[sg_idx + 1][0]["tick"]
                gap_to_nxt_sec = (nxt_tick - last_k["tick"]) / max(1.0, tr)
                if gap_to_nxt_sec >= 3.60:
                    # Keep the protagonist's rotation walk up to `nxt_tick - 1.25s` so `_compute_subclip_pieces`
                    # smoothly time-warps (`⏩ 同局转点加速`) across the rotation right into the cutaway!
                    raw_p_out_tick = min(p_take.end_tick, max(last_k["tick"] + s_ticks(1.25), nxt_tick - s_ticks(1.25)))
                else:
                    raw_p_out_tick = min(p_take.end_tick, min(last_k["tick"] + s_ticks(1.28), nxt_tick - s_ticks(0.50)))
            else:
                raw_p_out_tick = min(p_take.end_tick, last_k["tick"] + s_ticks(1.15))

            impacts_rel = [k["tick"] - p_take.start_tick for k in sg_for_player]
            p_spd = max(0.35, min(1.0, (slow_val - 0.06) if is_very_last else slow_val))
            p_sw = (0.08, 0.34 if is_very_last else 0.24, p_spd) if slow_val < 0.95 else None

            wpn_label = fmt_weapon(last_k["weapon"])
            hp_val = last_k["attacker_hp"]
            hp_str = f"仅剩 {hp_val} HP!" if hp_val <= 25 else f"{hp_val} HP"

            if len(sg_for_player) == 1:
                ki = last_k["kill_index"]
                tag_map = {1: "FIRST KILL", 2: "DOUBLE KILL", 3: "TRIPLE KILL", 4: "QUADRA KILL", 5: "ACE FINALE"}
                loc_txt = f"{last_k['callout']} " if last_k["callout"] else ""
                hs_txt = "一发爆头" if last_k["headshot"] else "精准击杀"
                banner = f"{tag_map.get(ki, f'KILL {ki}')}  {ki}/{n_kills}  ·  {loc_txt}{wpn_label} {hs_txt} ({last_k['distance']:.1f}m)"
            else:
                k_range = f"{sg_for_player[0]['kill_index']}~{sg_for_player[-1]['kill_index']}/{n_kills}"
                banner = f"MULTI-KILL  {k_range}  ·  {wpn_label} 连杀爆发!"

            if is_very_last and n_kills >= 5:
                banner = f"★ ACE  5/5  ·  {hl.hs_rate_str}  ·  {hl.badge_title} ★"
            elif is_very_last and n_kills == 1 and hl.is_preaim_or_entry:
                loc_b = f"{last_k['callout']} · " if last_k.get("callout") else ""
                tac_b = " · ".join(hl.tactical_tags[:2]) or "预瞄搜点突破"
                banner = f"★ PRE-AIM ENTRY  1/1  ·  {loc_b}{wpn_label} {tac_b} ★"
            elif is_very_last:
                banner = f"★ {n_kills}K HIGHLIGHT  {n_kills}/{n_kills}  ·  {hl.badge_title} ★"

            end_hero = None
            if is_very_last:
                if n_kills >= 5:
                    end_hero = f"ACE 五杀封神  ·  {hl.badge_title}"
                elif n_kills == 1 and hl.is_preaim_or_entry:
                    end_hero = f"预瞄搜点破点  ·  {hl.badge_title}"
                elif n_kills == 2 and hl.is_preaim_or_entry:
                    end_hero = f"双杀搜点突破  ·  {hl.badge_title}"
                else:
                    end_hero = f"{n_kills}杀高光终结  ·  {hl.badge_title}"

            seg_hero_title = end_hero
            if not segments:
                seg_hero_title = seg_hero_title or f"{hl.player_name}  ·  {r_tag} {n_kills}杀高光"

            if is_very_last:
                p_tcode = "fade" if outro_cam_take is not None else None
                p_tdur = 0.24 if outro_cam_take is not None else 0.0
            else:
                p_tcode, p_tdur, p_tlbl = _pick_random_internal_transition(rng, trans_history, intra_t_pool)
                trans_summary.append(p_tlbl)

            segments.append(
                EditSegmentSpec(
                    seg_id=f"{prefix}_s_pk{first_k['kill_index']}_{last_k['kill_index']}",
                    take_name=p_take.take_name,
                    kind="PLAYER_FINALE" if is_very_last else "PLAYER",
                    t_in_ticks_from_take_start=raw_p_in_tick - p_take.start_tick,
                    t_out_ticks_from_take_start=max(raw_p_in_tick - p_take.start_tick + s_ticks(0.55), raw_p_out_tick - p_take.start_tick),
                    impact_ticks_from_take_start=impacts_rel,
                    slowmo_window=p_sw,
                    transition_out=p_tcode,
                    transition_dur=p_tdur,
                    pov_title=f"主视角 · {hl.player_name}",
                    pov_sub=f"[{hl.team_side} · {wpn_label} · {hp_str}]",
                    kill_banner=banner,
                    hero_title=seg_hero_title,
                    heartbeat=(hl.is_clutch and hp_val <= 30),
                    color_grade_id=grade_id,
                    impact_flash_boost=flash_boost,
                )
            )

    if outro_cam_take is not None and outro_cam_take.outro_cfg is not None:
        ocfg = outro_cam_take.outro_cfg
        in_rel = max(0, ocfg["pull_start_tick"] - outro_cam_take.start_tick - s_ticks(0.06))
        out_rel = max(in_rel + s_ticks(2.2), outro_cam_take.end_tick - outro_cam_take.start_tick)
        segments.append(
            EditSegmentSpec(
                seg_id=f"{prefix}_s99_outro",
                take_name=outro_cam_take.take_name,
                kind="CAM_OUTRO",
                t_in_ticks_from_take_start=in_rel,
                t_out_ticks_from_take_start=out_rel,
                transition_out=None,
                transition_dur=0.0,
                pov_title=f"{map_cn} · {hl.player_name} · 终章拉升俯瞰",
                hero_title=(
                    f"ACE 五杀封神  ·  {hl.player_name}"
                    if n_kills >= 5
                    else (f"预瞄破点收官  ·  {hl.player_name}" if (n_kills == 1 and hl.is_preaim_or_entry) else f"{n_kills}杀完美收官  ·  {hl.player_name}")
                ),
                hero_sub=f"ROUND {hl.round_num}  |  {hl.hs_rate_str}  |  {hl.badge_title}",
                color_grade_id=grade_id,
                impact_flash_boost=flash_boost,
            )
        )

    short_tier_tag = {
        1: ("预瞄破点 · 1K" if hl.is_preaim_or_entry else "精准单杀 · 1K"),
        2: ("搜点突破 · 2K" if hl.is_preaim_or_entry else "双杀连斩 · 2K"),
        3: "三杀集锦 · 3K",
        4: "四杀统治 · 4K",
        5: "五杀封神 · ACE",
    }.get(hl.kill_count, f"{hl.kill_count}杀高光")
    use_full_hud = bool(getattr(dcfg, "enable_full_hud", False)) if show_full_hud is None else bool(show_full_hud)
    for seg_item in segments:
        seg_item.round_num = int(hl.round_num)
        seg_item.is_pistol_round = bool(hl.is_pistol_round)
        seg_item.owner_name = str(hl.player_name)
        seg_item.round_tier_tag = short_tier_tag
        seg_item.player_auto_rank = str(getattr(hl, "player_auto_rank", "") or "")
        seg_item.player_auto_rank_tier = str(getattr(hl, "player_auto_rank_tier", "") or "")
        seg_item.show_full_hud = use_full_hud

    used_take_names = {s.take_name for s in segments}
    all_takes = [
        t for t in (player_takes + duel_takes + enemy_takes + cam_takes)
        if t.take_name in used_take_names
    ]
    for tk_hud in all_takes:
        tk_hud.show_full_hud = bool(use_full_hud and tk_hud.mode == "POV")

    # Tight-trim POV & CAM_DUEL_3P take recording windows around actually-used segment slices
    # (+0.34s head buffer for beat-snap lead extension, +0.18s tail buffer) & tighten goto_tick preroll to 1.10s!
    head_pad = s_ticks(0.34)
    tail_pad = s_ticks(0.18)
    preroll_ticks = s_ticks(1.10)
    segs_by_take: dict[str, list[EditSegmentSpec]] = {}
    for seg in segments:
        segs_by_take.setdefault(seg.take_name, []).append(seg)

    for tk in all_takes:
        t_segs = segs_by_take.get(tk.take_name, [])
        if t_segs and tk.mode in ("POV", "CAM_DUEL_3P"):
            min_rel_in = min(s.t_in_ticks_from_take_start for s in t_segs)
            max_rel_out = max(s.t_out_ticks_from_take_start for s in t_segs)
            shift_in = max(0, min_rel_in - head_pad)
            new_end = min(tk.end_tick, tk.start_tick + max_rel_out + tail_pad)
            new_start = tk.start_tick + shift_in
            if new_end - new_start >= s_ticks(0.45):
                if shift_in > 0:
                    tk.start_tick = int(new_start)
                    for s in t_segs:
                        s.t_in_ticks_from_take_start -= shift_in
                        s.t_out_ticks_from_take_start -= shift_in
                        s.impact_ticks_from_take_start = [imp - shift_in for imp in s.impact_ticks_from_take_start]
                tk.end_tick = int(new_end)
        if tk.goto_tick is not None:
            tk.goto_tick = int(max(hl.round_start_tick + 20, tk.start_tick - preroll_ticks))

    return RoundEditPlan(
        highlight=hl,
        takes=all_takes,
        segments=segments,
        transition_summary=trans_summary,
        camera_summary=cam_summary,
        p1_entry_tick=p1_entry_tick,
        style_id=dcfg.style_id,
    )


def build_inter_multikill_bridges(
    nav_graph: MapWalkedNavGraph | None,
    plans: list[RoundEditPlan],
    enable_3d_cam: bool = True,
    director_cfg: DirectorConfig | None = None,
    rng_seed: int | None = None,
) -> list[InterHighlightBridgePlan]:
    """
    Builds Unified Single-Take 'CAM_BRIDGE_ORBIT' transitions BETWEEN consecutive multi-kill rounds.
    Adapts flight speed and color grade to the active `DirectorConfig`.
    """
    use_bridge = director_cfg.enable_inter_bridge if director_cfg is not None else enable_3d_cam
    if not use_bridge or nav_graph is None or len(plans) < 2:
        return []

    grade_id = director_cfg.color_grade_id if director_cfg is not None else "classic_vivid"
    style_id = director_cfg.style_id if director_cfg is not None else "classic_tactical"
    speed_mult = 0.78 if style_id == "phonk_hypercut" else (1.14 if style_id == "immersive_onetake" else 1.0)

    rng = random.Random(rng_seed) if rng_seed is not None else random.SystemRandom()
    bridges: list[InterHighlightBridgePlan] = []
    arc_choices = ["high_to_low", "low_to_high"]

    for idx in range(len(plans) - 1):
        p_from = plans[idx]
        p_to = plans[idx + 1]
        hl_from = p_from.highlight
        hl_to = p_to.highlight
        tr = hl_to.tickrate
        s_ticks = lambda sec: int(round(sec * tr))

        last_k = hl_from.kills[-1]
        start_eye = (
            last_k["attacker_pos"][0],
            last_k["attacker_pos"][1],
            last_k["attacker_pos"][2] + 64.0,
        )
        start_ang = last_k["attacker_angles"]

        ex, ey, ez = hl_to.orbit_entry_pos if any(hl_to.orbit_entry_pos) else hl_to.opening_pos
        epitch, eyaw = hl_to.orbit_entry_angles if any(hl_to.orbit_entry_angles) else hl_to.opening_angles
        prof = hl_to.orbit_profile or {"orbit_dir": 1, "radii": [118.0] * 9}

        sc_pos = float(prof.get("score_pos", 100.0))
        sc_neg = float(prof.get("score_neg", 100.0))
        rad_pos = prof.get("radii_pos") or prof.get("radii") or [118.0] * 9
        rad_neg = prof.get("radii_neg") or prof.get("radii") or [118.0] * 9

        psi_rad = math.radians(eyaw)
        p_entry_pos = (
            ex + float(rad_pos[0]) * math.cos(psi_rad + math.pi / 3.0),
            ey + float(rad_pos[0]) * math.sin(psi_rad + math.pi / 3.0),
        )
        p_entry_neg = (
            ex + float(rad_neg[0]) * math.cos(psi_rad - math.pi / 3.0),
            ey + float(rad_neg[0]) * math.sin(psi_rad - math.pi / 3.0),
        )
        d_pos = math.hypot(p_entry_pos[0] - start_eye[0], p_entry_pos[1] - start_eye[1])
        d_neg = math.hypot(p_entry_neg[0] - start_eye[0], p_entry_neg[1] - start_eye[1])

        if sc_pos >= sc_neg * 1.35:
            chosen_dir, chosen_radii = 1, rad_pos
        elif sc_neg >= sc_pos * 1.35:
            chosen_dir, chosen_radii = -1, rad_neg
        else:
            if d_pos <= d_neg:
                chosen_dir, chosen_radii = 1, rad_pos
            else:
                chosen_dir, chosen_radii = -1, rad_neg

        arc_mode = arc_choices[(idx + rng.randint(0, 1)) % 2]
        z_arc_init = 52.0 if arc_mode == "high_to_low" else -26.0
        r0 = float(chosen_radii[0])
        phi0 = psi_rad + chosen_dir * (math.pi / 3.0)
        end_eye = (ex + r0 * math.cos(phi0), ey + r0 * math.sin(phi0), ez + z_arc_init)
        look_yaw = math.degrees(math.atan2(ey - end_eye[1], ex - end_eye[0]))
        look_pitch = -math.degrees(math.atan2((ez - 10.0) - end_eye[2], max(40.0, r0)))
        end_ang = (look_pitch, look_yaw)

        c_from = last_k.get("callout") or f"第{hl_from.round_num}回合终结点"
        c_to = hl_to.kills[0].get("callout") or f"第{hl_to.round_num}回合起始点"

        fly = nav_graph.build_inter_highlight_flythrough(
            start_eye_pos=start_eye,
            start_angles=start_ang,
            end_eye_pos=end_eye,
            end_angles=end_ang,
            from_callout=c_from,
            to_callout=c_to,
        )

        p1_entry = p_to.p1_entry_tick or (hl_to.kills[0]["tick"] - s_ticks(1.08))
        arc = float(fly.get("arc_length", 800.0))
        fly_part_sec = min(2.25, max(1.20, (1.10 + arc / 3400.0) * speed_mult))
        orbit_part_sec = 1.85 * speed_mult
        total_bridge_sec = fly_part_sec + orbit_part_sec

        b_start_tick = max(hl_to.round_start_tick + 36, p1_entry - s_ticks(total_bridge_sec))
        b_end_tick = p1_entry
        if b_end_tick - b_start_tick < s_ticks(2.20):
            b_end_tick = min(hl_to.kills[0]["tick"] - s_ticks(0.40), b_start_tick + s_ticks(2.45))

        t_st = max(hl_to.round_start_tick + 28, b_start_tick - s_ticks(0.12))
        t_et = b_end_tick + s_ticks(0.14)
        t_gt = max(hl_to.round_start_tick + 20, t_st - s_ticks(2.3))

        fly_ratio = round(fly_part_sec / max(1.0, total_bridge_sec), 3)
        bridge_orbit_cfg = {
            "orbit_dir": chosen_dir,
            "radii": chosen_radii,
            "arc_mode": arc_mode,
            "sweep_deg": 120.0,
            "bridge_start_tick": int(b_start_tick),
            "bridge_end_tick": int(b_end_tick),
            "fly_ratio": fly_ratio,
        }

        b_id = f"bridge_{idx + 1:02d}_r{hl_from.round_num:02d}_to_r{hl_to.round_num:02d}"
        take_name = f"{b_id}_fly_orbit"
        ft_take = HlaeTakeSpec(
            take_name=take_name,
            mode="CAM_BRIDGE_ORBIT",
            steam_id=hl_to.player_steamid,
            player_name=hl_to.player_name,
            kill_tick=hl_to.kills[0]["tick"],
            goto_tick=t_gt,
            start_tick=t_st,
            end_tick=t_et,
            clear_deathmsg=True,
            flythrough=fly,
            orbit_cfg=bridge_orbit_cfg,
        )

        k_from_cn = {
            1: ("破点单杀" if hl_from.is_preaim_or_entry else "单杀"),
            2: ("突破双杀" if hl_from.is_preaim_or_entry else "双杀"),
            3: "三杀",
            4: "四杀",
            5: "五杀ACE",
        }.get(hl_from.kill_count, f"{hl_from.kill_count}杀")
        k_to_cn = {
            1: ("破点单杀" if hl_to.is_preaim_or_entry else "单杀"),
            2: ("突破双杀" if hl_to.is_preaim_or_entry else "双杀"),
            3: "三杀",
            4: "四杀",
            5: "五杀ACE",
        }.get(hl_to.kill_count, f"{hl_to.kill_count}杀")
        arc_cn = "高位俯冲弧" if arc_mode == "high_to_low" else "低位掠升弧"
        r_to_tag = f"第 {hl_to.round_num} 回合{'手枪局' if hl_to.is_pistol_round else ''}"
        route_txt = f"R{hl_from.round_num} {k_from_cn} [{c_from}]  ➔  R{hl_to.round_num} {k_to_cn} [{c_to}] · 120°{arc_cn}入眼"

        in_rel = max(0, b_start_tick - t_st)
        out_rel = max(in_rel + s_ticks(2.0), b_end_tick - t_st + s_ticks(0.08))

        ft_seg = EditSegmentSpec(
            seg_id=f"{b_id}_seg",
            take_name=take_name,
            kind="CAM_BRIDGE_ORBIT",
            t_in_ticks_from_take_start=in_rel,
            t_out_ticks_from_take_start=out_rel,
            transition_out="fade",
            transition_dur=0.18,
            pov_title=f"移步换境  ·  {route_txt}",
            hero_title=f"{hl_to.player_name}  ·  {r_to_tag}{k_to_cn}集锦",
            hero_sub=f"ROUND {hl_to.round_num}  |  {hl_to.hs_rate_str}  |  {hl_to.badge_title}",
            color_grade_id=grade_id,
            round_num=int(hl_to.round_num),
            is_pistol_round=bool(hl_to.is_pistol_round),
            owner_name=str(hl_to.player_name),
            round_tier_tag=f"跨局移步 · {k_to_cn}",
            player_auto_rank=str(getattr(hl_to, "player_auto_rank", "") or ""),
            player_auto_rank_tier=str(getattr(hl_to, "player_auto_rank_tier", "") or ""),
        )
        bridges.append(
            InterHighlightBridgePlan(
                bridge_id=b_id,
                from_highlight=hl_from,
                to_highlight=hl_to,
                take=ft_take,
                segment=ft_seg,
            )
        )

    return bridges
