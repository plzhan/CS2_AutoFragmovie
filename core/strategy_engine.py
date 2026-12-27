"""
Zero-AI Deterministic Multi-POV, 180-Deg Orbit Intro & Inter-MultiKill '移步换境' Strategy Planner.
Key Architecture:
  1) Opening Shot ('CAM_INTRO' / 'CAM_TRAIL'):
     - Steps back 1 full body-length (~115-120 units), executes a smooth 180-degree orbit around the protagonist's
       open side (front -> profile -> behind), and pushes seamlessly into the protagonist's First-Person POV!
  2) Intra-MultiKill Transitions (inside a 3K / 4K / 5K):
     - NO '移步换境' fly-throughs inside a single multi-kill round (keeps gunfight rhythm tight and explosive).
     - Randomly assigns internal transitions across High-Impact White Flash ('fadewhite') and Kinetic Motion-Blur
       Whips ('hblur', 'whip_blur_left', 'whip_blur_right').
  3) Inter-MultiKill Transitions (between separate multi-kill clips in a merged collection, e.g. 3K -> [移步换境] -> 4K):
     - Uses the whole-map Walked 3D NavGraph to fly collision-free across the map from Multi-Kill A's ending scene
       directly into Multi-Kill B's opening scene!
"""

from dataclasses import dataclass, field
import math
import random

from .demo_analyzer import MapWalkedNavGraph, MultiKillHighlight
from .map_data import MAP_DISPLAY_NAMES, select_arena_camera


@dataclass
class HlaeTakeSpec:
    take_name: str
    mode: str  # "POV" | "CAM_TRAIL" | "CAM_ARENA" | "CAM_FLYTHROUGH"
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


@dataclass
class EditSegmentSpec:
    seg_id: str
    take_name: str
    kind: str  # "CAM_INTRO" | "CAM_FLYTHROUGH" | "CLUTCH_CAM" | "ENEMY" | "PLAYER" | "PLAYER_FINALE"
    t_in_ticks_from_take_start: int
    t_out_ticks_from_take_start: int
    impact_ticks_from_take_start: list[int] = field(default_factory=list)
    slowmo_window: tuple[float, float, float] | None = None
    transition_out: str | None = "fadewhite"
    transition_dur: float = 0.14
    pov_title: str = ""
    pov_sub: str = ""
    kill_banner: str | None = None
    hero_title: str | None = None
    hero_sub: str | None = None
    danger_alert: str | None = None
    heartbeat: bool = False


@dataclass
class RoundEditPlan:
    highlight: MultiKillHighlight
    takes: list[HlaeTakeSpec]
    segments: list[EditSegmentSpec]
    transition_summary: list[str] = field(default_factory=list)


@dataclass
class InterHighlightBridgePlan:
    """3D '移步换境' spatial map-corridor transition bridging Multi-Kill A -> Multi-Kill B."""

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
}

# Weighted randomized internal transition pool: Flash-White + Kinetic Motion Blur Whips
INTERNAL_TRANSITION_POOL: list[tuple[str, float, str, float]] = [
    ("fadewhite", 0.14, "高能闪白", 0.42),
    ("hblur", 0.15, "水平动态模糊", 0.24),
    ("whip_blur_left", 0.15, "左向动模急甩", 0.17),
    ("whip_blur_right", 0.15, "右向动模急甩", 0.17),
]


def _pick_random_internal_transition(rng: random.Random, history: list[str]) -> tuple[str, float, str]:
    """Randomly picks an internal cut style (flash-white or motion-blur) while avoiding monotonous 3-streaks."""
    candidates = INTERNAL_TRANSITION_POOL
    if len(history) >= 2 and history[-1] == history[-2]:
        filtered = [c for c in candidates if c[0] != history[-1]]
        if filtered:
            candidates = filtered

    total_w = sum(c[3] for c in candidates)
    r = rng.uniform(0.0, total_w)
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
    if wl in WEAPON_CN:
        return WEAPON_CN[wl]
    # Strip Perfect World / custom skin plugin suffixes like 'awp_txz21', 'ak47_vip', etc.
    for k, cn in WEAPON_CN.items():
        if wl.startswith(k + "_"):
            return cn
    base = wl.split("_", 1)[0]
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


def build_round_edit_plan(
    hl: MultiKillHighlight,
    prefix: str,
    enable_enemy_pov: bool = True,
    enable_3d_cam: bool = True,
    slowmo_factor: float = 0.48,
    rng_seed: int | None = None,
) -> RoundEditPlan:
    """
    Generates HLAE TakeList & Edit Storyboard for a single 3K / 4K / 5K round:
    - Opening 3D Third-Person 1-Body-Back 180-degree Orbit seamlessly diving into Protagonist First-Person POV!
    - Zero intra-round '移步换境' fly-throughs; internal cuts are randomly assigned across Flash-White & Motion-Blur!
    """
    rng = random.Random(rng_seed) if rng_seed is not None else random.SystemRandom()
    tr = hl.tickrate
    s_ticks = lambda sec: int(round(sec * tr))
    kills = hl.kills
    n_kills = len(kills)

    # Group kills within <= 3.3s into continuous Player POV capture clusters
    clusters: list[list[dict]] = []
    for k in kills:
        if not clusters:
            clusters.append([k])
        else:
            prev_k = clusters[-1][-1]
            dt = (k["tick"] - prev_k["tick"]) / tr
            if dt <= 3.30:
                clusters[-1].append(k)
            else:
                clusters.append([k])

    player_takes: list[HlaeTakeSpec] = []
    for c_idx, cl in enumerate(clusters):
        t_name = f"{prefix}_plz_c{c_idx + 1}"
        first_kt = cl[0]["tick"]
        last_kt = cl[-1]["tick"]
        is_finale_cluster = c_idx == len(clusters) - 1
        start_t = max(hl.round_start_tick + 32, max(hl.round_freeze_tick - s_ticks(0.5), first_kt - s_ticks(2.25)))
        end_t = last_kt + s_ticks(2.65 if is_finale_cluster else 1.45)
        goto_t = max(hl.round_start_tick + 32, start_t - s_ticks(3.5)) if c_idx == 0 else None

        player_takes.append(
            HlaeTakeSpec(
                take_name=t_name,
                mode="POV",
                steam_id=hl.player_steamid,
                player_name=hl.player_name,
                kill_tick=last_kt,
                goto_tick=goto_t,
                start_tick=start_t,
                end_tick=end_t,
                clear_deathmsg=(c_idx == 0),
            )
        )

    # When 3D 180-deg Orbit Intro is enabled, Kill 1 connects directly from the 180-deg orbit into Protagonist 1st-Person POV!
    # Enemy POVs intercut freely on Kills 2..N (or on Kills 1..N when 3D cam is disabled).
    enemy_takes: list[HlaeTakeSpec] = []
    kill_idx_to_enemy_take: dict[int, HlaeTakeSpec] = {}
    if enable_enemy_pov:
        for k in kills:
            ki = k["kill_index"]
            if enable_3d_cam and ki == 1:
                continue
            if qualifies_for_enemy_pov(k):
                kt = k["tick"]
                et_name = f"{prefix}_enemy_k{ki}"
                st = max(hl.round_freeze_tick, kt - s_ticks(1.95))
                et = kt + s_ticks(0.85)
                gt = max(hl.round_start_tick + 32, st - s_ticks(2.5))
                espec = HlaeTakeSpec(
                    take_name=et_name,
                    mode="POV",
                    steam_id=k["victim_steamid"],
                    player_name=k["victim_name"],
                    kill_tick=kt,
                    goto_tick=gt,
                    start_tick=st,
                    end_tick=et,
                    clear_deathmsg=True,
                )
                enemy_takes.append(espec)
                kill_idx_to_enemy_take[ki] = espec

    cam_takes: list[HlaeTakeSpec] = []
    intro_cam_take: HlaeTakeSpec | None = None
    clutch_cam_take: HlaeTakeSpec | None = None

    k1_tick = kills[0]["tick"]
    p1_entry_tick = max(player_takes[0].start_tick + s_ticks(0.15), k1_tick - s_ticks(1.08))

    if enable_3d_cam:
        # 1-Body-Back 180-degree Third-Person Orbit ending right at Protagonist's 1st-Person POV entry tick (`p1_entry_tick`)!
        orbit_dur_sec = 2.40
        orb_st = max(hl.round_start_tick + 40, p1_entry_tick - s_ticks(orbit_dur_sec))
        orb_et = p1_entry_tick
        if orb_et - orb_st < s_ticks(1.50):
            orb_et = min(k1_tick - s_ticks(0.45), orb_st + s_ticks(1.75))
            p1_entry_tick = max(player_takes[0].start_tick, orb_et)

        c_st = max(hl.round_start_tick + 32, orb_st - s_ticks(0.20))
        c_et = orb_et + s_ticks(0.16)
        c_gt = max(hl.round_start_tick + 24, c_st - s_ticks(2.5))

        prof = hl.orbit_profile or {"orbit_dir": 1, "radii": [118.0] * 9}
        orbit_cfg = {
            "orbit_dir": int(prof.get("orbit_dir", 1)),
            "radii": prof.get("radii", [118.0] * 9),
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

        # Optional 3D Clutch Arena Alert Camera only on genuine 1v2+ clutch turning point
        if hl.is_clutch and hl.clutch_v_count >= 2 and hl.last_teammate_death:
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

    # Assemble Storyboard Segments
    segments: list[EditSegmentSpec] = []
    trans_history: list[str] = []
    trans_summary: list[str] = []

    map_cn = MAP_DISPLAY_NAMES.get(hl.map_name.lower(), hl.map_name.upper())
    k_title_cn = {3: "三杀集锦 TRIPLE KILL", 4: "四杀集锦 QUADRA KILL", 5: "五杀封神 ACE"}.get(
        hl.kill_count, f"{hl.kill_count}杀高光"
    )

    if intro_cam_take is not None and intro_cam_take.orbit_cfg is not None:
        oc = intro_cam_take.orbit_cfg
        in_rel = max(0, oc["orbit_start_tick"] - intro_cam_take.start_tick)
        out_rel = max(in_rel + s_ticks(1.3), oc["orbit_end_tick"] - intro_cam_take.start_tick + s_ticks(0.06))
        r_tag = f"第 {hl.round_num} 回合{'手枪局' if hl.is_pistol_round else ''}"
        loc0 = kills[0]["callout"]
        segments.append(
            EditSegmentSpec(
                seg_id=f"{prefix}_s00_intro",
                take_name=intro_cam_take.take_name,
                kind="CAM_INTRO",
                t_in_ticks_from_take_start=in_rel,
                t_out_ticks_from_take_start=out_rel,
                transition_out="zoomin",  # Seamless 180-deg orbit push-in straight into Protagonist 1st-Person POV!
                transition_dur=0.14,
                pov_title=f"{map_cn} · {r_tag}{(' · ' + loc0) if loc0 else ''} · 3D 180°环绕切入主视角",
                hero_title=f"{hl.player_name}  ·  {r_tag}{k_title_cn.split()[0]}",
                hero_sub=f"ROUND {hl.round_num}  |  {hl.hs_rate_str}  |  {hl.badge_title}",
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

        sub_groups: list[list[dict]] = []
        for k in cl:
            if not sub_groups:
                sub_groups.append([k])
            else:
                prev_k = sub_groups[-1][-1]
                dt = (k["tick"] - prev_k["tick"]) / tr
                has_epov = k["kill_index"] in kill_idx_to_enemy_take
                if dt >= 1.75 and has_epov:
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
                t_code, t_dur, t_lbl = _pick_random_internal_transition(rng, trans_history)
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
                    )
                )

            # Enemy First-Person POV -> randomly assigned Flash-White or Kinetic Motion-Blur into Player POV!
            lead_enemy_k = first_k if first_k["kill_index"] in kill_idx_to_enemy_take else None
            if lead_enemy_k is not None:
                et = kill_idx_to_enemy_take[lead_enemy_k["kill_index"]]
                ekt_rel = lead_enemy_k["tick"] - et.start_tick
                e_in = max(0, ekt_rel - s_ticks(1.32))
                e_out = min(et.end_tick - et.start_tick, ekt_rel + s_ticks(0.55 if is_very_last else 0.46))
                e_spd = max(0.35, min(1.0, slowmo_factor + (0.04 if not is_very_last else -0.04)))
                e_sw = (0.06, 0.28, e_spd) if slowmo_factor < 0.95 else None

                desc_parts = ["CT" if hl.team_side == "T" else "T"]
                if lead_enemy_k["callout"]:
                    desc_parts.append(lead_enemy_k["callout"])
                if lead_enemy_k["victim_pre_damaged_attacker"]:
                    desc_parts.append(f"先手命中 {lead_enemy_k['pre_damage_amount']} 伤反被秒")
                else:
                    desc_parts.append(f"正面交火 {lead_enemy_k['distance']:.1f}m")

                e_tcode, e_tdur, e_tlbl = _pick_random_internal_transition(rng, trans_history)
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
                        heartbeat=(hl.is_clutch and lead_enemy_k["attacker_hp"] <= 30),
                    )
                )

            # Player First-Person POV
            min_tick_allowed = p_take.start_tick
            if sg_idx > 0:
                prev_sg_last_tick = sub_groups[sg_idx - 1][-1]["tick"]
                min_tick_allowed = max(min_tick_allowed, prev_sg_last_tick + s_ticks(0.35))

            if is_first_player_shot and intro_cam_take is not None:
                raw_p_in_tick = max(min_tick_allowed, p1_entry_tick)
            else:
                p_in_lead = 1.05 if sg_idx == 0 else 0.90
                raw_p_in_tick = max(min_tick_allowed, first_k["tick"] - s_ticks(p_in_lead))

            if is_very_last:
                raw_p_out_tick = min(p_take.end_tick, last_k["tick"] + s_ticks(2.45))
            elif sg_idx < len(sub_groups) - 1:
                nxt_tick = sub_groups[sg_idx + 1][0]["tick"]
                raw_p_out_tick = min(p_take.end_tick, min(last_k["tick"] + s_ticks(1.30), nxt_tick - s_ticks(0.55)))
            else:
                raw_p_out_tick = min(p_take.end_tick, last_k["tick"] + s_ticks(1.18))

            impacts_rel = [k["tick"] - p_take.start_tick for k in sg]
            p_spd = max(0.35, min(1.0, (slowmo_factor - 0.06) if is_very_last else slowmo_factor))
            p_sw = (0.08, 0.36 if is_very_last else 0.24, p_spd) if slowmo_factor < 0.95 else None

            wpn_label = fmt_weapon(last_k["weapon"])
            hp_val = last_k["attacker_hp"]
            hp_str = f"仅剩 {hp_val} HP!" if hp_val <= 25 else f"{hp_val} HP"

            if len(sg) == 1:
                ki = last_k["kill_index"]
                tag_map = {1: "FIRST KILL", 2: "DOUBLE KILL", 3: "TRIPLE KILL", 4: "QUADRA KILL", 5: "ACE FINALE"}
                loc_txt = f"{last_k['callout']} " if last_k["callout"] else ""
                hs_txt = "一发爆头" if last_k["headshot"] else "精准击杀"
                banner = f"{tag_map.get(ki, f'KILL {ki}')}  {ki}/{n_kills}  ·  {loc_txt}{wpn_label} {hs_txt} ({last_k['distance']:.1f}m)"
            else:
                k_range = f"{sg[0]['kill_index']}~{sg[-1]['kill_index']}/{n_kills}"
                banner = f"MULTI-KILL  {k_range}  ·  {wpn_label} 连杀爆发!"

            if is_very_last and n_kills >= 5:
                banner = f"★ ACE  5/5  ·  {hl.hs_rate_str}  ·  {hl.badge_title} ★"
            elif is_very_last:
                banner = f"★ {n_kills}K HIGHLIGHT  {n_kills}/{n_kills}  ·  {hl.hs_rate_str} ★"

            end_hero = None
            if is_very_last:
                end_hero = f"{'ACE 五杀封神' if n_kills >= 5 else f'{n_kills}杀高光终结'}  ·  {hl.badge_title}"

            seg_hero_title = end_hero
            if not segments:
                r_tag = f"第 {hl.round_num} 回合"
                seg_hero_title = seg_hero_title or f"{hl.player_name}  ·  {r_tag} {n_kills}杀高光"

            if is_very_last:
                p_tcode, p_tdur = None, 0.0
            else:
                p_tcode, p_tdur, p_tlbl = _pick_random_internal_transition(rng, trans_history)
                trans_summary.append(p_tlbl)

            segments.append(
                EditSegmentSpec(
                    seg_id=f"{prefix}_s_pk{first_k['kill_index']}_{last_k['kill_index']}",
                    take_name=p_take.take_name,
                    kind="PLAYER_FINALE" if is_very_last else "PLAYER",
                    t_in_ticks_from_take_start=raw_p_in_tick - p_take.start_tick,
                    t_out_ticks_from_take_start=raw_p_out_tick - p_take.start_tick,
                    impact_ticks_from_take_start=impacts_rel,
                    slowmo_window=p_sw,
                    transition_out=p_tcode,
                    transition_dur=p_tdur,
                    pov_title=f"主视角 · {hl.player_name}",
                    pov_sub=f"[{hl.team_side} · {wpn_label} · {hp_str}]",
                    kill_banner=banner,
                    hero_title=seg_hero_title,
                    heartbeat=(hl.is_clutch and hp_val <= 30),
                )
            )

    all_takes = player_takes + enemy_takes + cam_takes
    return RoundEditPlan(
        highlight=hl,
        takes=all_takes,
        segments=segments,
        transition_summary=trans_summary,
    )


def build_inter_multikill_bridges(
    nav_graph: MapWalkedNavGraph | None,
    plans: list[RoundEditPlan],
    enable_3d_cam: bool = True,
) -> list[InterHighlightBridgePlan]:
    """
    Builds 3D '移步换境' map-corridor traversal takes BETWEEN consecutive multi-kill rounds
    (e.g., Round 5 3K ending scene -> [移步换境] -> Round 23 4K opening scene)!
    Never creates intra-round fly-throughs; only bridges Multi-Kill i -> Multi-Kill i+1.
    """
    if not enable_3d_cam or nav_graph is None or len(plans) < 2:
        return []

    bridges: list[InterHighlightBridgePlan] = []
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

        # Target arrival: right into the opening camera pose of `p_to` (either front of 180-deg orbit or 1st-person opening)!
        ox, oy, oz = hl_to.opening_pos
        opitch, oyaw = hl_to.opening_angles
        intro_takes = [t for t in p_to.takes if t.mode == "CAM_TRAIL" and t.orbit_cfg]
        if intro_takes:
            it = intro_takes[0]
            oc = it.orbit_cfg or {}
            r0 = float((oc.get("radii") or [118.0])[0])
            psi0 = math.radians(oyaw)
            end_eye = (ox + r0 * math.cos(psi0), oy + r0 * math.sin(psi0), oz + 20.0)
            end_yaw = ((oyaw + 360.0) % 360.0) - 180.0  # oyaw + 180 wrapped to [-180, 180]
            end_pitch = -math.degrees(math.atan2(30.0, max(40.0, r0)))
            end_ang = (end_pitch, end_yaw)
            arrive_tick = int(oc.get("orbit_start_tick", it.start_tick + s_ticks(0.20)))
        else:
            end_eye = (ox, oy, oz)
            end_ang = (opitch, oyaw)
            arrive_tick = hl_to.opening_tick or max(hl_to.round_freeze_tick, hl_to.kills[0]["tick"] - s_ticks(1.1))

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

        arc = float(fly.get("arc_length", 800.0))
        fly_dur_sec = min(2.35, max(1.45, 1.15 + arc / 3200.0))
        f_st = max(hl_to.round_start_tick + 32, arrive_tick - s_ticks(fly_dur_sec))
        f_et = max(f_st + s_ticks(1.30), arrive_tick + s_ticks(0.08))
        f_gt = max(hl_to.round_start_tick + 24, f_st - s_ticks(2.2))

        b_id = f"bridge_{idx + 1:02d}_r{hl_from.round_num:02d}_to_r{hl_to.round_num:02d}"
        take_name = f"{b_id}_fly"
        ft_take = HlaeTakeSpec(
            take_name=take_name,
            mode="CAM_FLYTHROUGH",
            steam_id=hl_to.player_steamid,
            player_name=hl_to.player_name,
            kill_tick=hl_to.kills[0]["tick"],
            goto_tick=f_gt,
            start_tick=f_st,
            end_tick=f_et,
            clear_deathmsg=True,
            flythrough=fly,
        )

        k_from_cn = {3: "三杀", 4: "四杀", 5: "五杀ACE"}.get(hl_from.kill_count, f"{hl_from.kill_count}杀")
        k_to_cn = {3: "三杀", 4: "四杀", 5: "五杀ACE"}.get(hl_to.kill_count, f"{hl_to.kill_count}杀")
        route_txt = f"R{hl_from.round_num} {k_from_cn} [{c_from}]  ➔  R{hl_to.round_num} {k_to_cn} [{c_to}]"

        ft_seg = EditSegmentSpec(
            seg_id=f"{b_id}_seg",
            take_name=take_name,
            kind="CAM_FLYTHROUGH",
            t_in_ticks_from_take_start=0,
            t_out_ticks_from_take_start=max(s_ticks(1.2), f_et - f_st),
            transition_out="zoomin",
            transition_dur=0.16,
            pov_title=f"移步换境  ·  {route_txt}",
            danger_alert=f"⌖ 多杀转场  ·  即将切入 {hl_to.player_name} 第 {hl_to.round_num} 回合{k_to_cn}",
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
