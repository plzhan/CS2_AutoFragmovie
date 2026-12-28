"""
Zero-AI Deterministic Multi-POV, 120-Deg Vertical-Arc Orbit, Single-Take Inter-MultiKill '移步换境',
and Finale Aerial Crane Pullback Strategy Planner.

Key Camera & Editing Architecture:
  1) Opening Shot ('CAM_INTRO' / 'CAM_TRAIL'):
     - Steps back 1 full body-length (~115-120u), sweeps a smooth 120-degree horizontal orbit (+/-60 deg -> +/-180 deg)
       combined with a High-to-Low downward diving arc ('high_to_low') or Low-to-High upward rising arc ('low_to_high'),
       gliding with zero terminal lag straight into the protagonist's First-Person POV!
  2) Single-Take Inter-MultiKill Transition ('CAM_BRIDGE_ORBIT'):
     - Immediately switches demo timeline to Multi-Kill B's pre-action ticks (~3.55s before 1st-person entry) so the
       target protagonist is ALREADY alive and moving on the map during the flight!
     - Flies collision-free across the map via MapWalkedNavGraph and blends C2-continuously in ONE UNBROKEN TAKE
       directly onto the live moving protagonist's 120-degree vertical+horizontal arc and into their First-Person eyes!
  3) Intra-MultiKill Transitions (inside a 3K / 4K / 5K):
     - Randomly assigns internal transitions across Flash-White ('fadewhite') and Kinetic Motion-Blur Whips.
  4) Finale Aerial Crane Pullback ('CAM_OUTRO_PULLBACK') + Fade to Pure Black:
     - After the final kill ends, pulls the camera far back (~250u) and high up (~155u) into open space while keeping
       the lens locked on the target protagonist, then smoothly fades out to a pure black screen.
"""

from dataclasses import dataclass, field
import math
import random

from .demo_analyzer import MapWalkedNavGraph, MultiKillHighlight
from .map_data import MAP_DISPLAY_NAMES, select_arena_camera


@dataclass
class HlaeTakeSpec:
    take_name: str
    mode: str  # "POV" | "CAM_TRAIL" | "CAM_BRIDGE_ORBIT" | "CAM_OUTRO_PULLBACK" | "CAM_ARENA" | "CAM_FLYTHROUGH"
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


@dataclass
class EditSegmentSpec:
    seg_id: str
    take_name: str
    kind: str  # "CAM_INTRO" | "CAM_BRIDGE_ORBIT" | "CAM_OUTRO" | "CLUTCH_CAM" | "ENEMY" | "PLAYER" | "PLAYER_FINALE"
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
    p1_entry_tick: int = 0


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
}

INTERNAL_TRANSITION_POOL: list[tuple[str, float, str, float]] = [
    ("fadewhite", 0.14, "高能闪白", 0.42),
    ("hblur", 0.15, "水平动态模糊", 0.24),
    ("whip_blur_left", 0.15, "左向动模急甩", 0.17),
    ("whip_blur_right", 0.15, "右向动模急甩", 0.17),
]


def _pick_random_internal_transition(rng: random.Random, history: list[str]) -> tuple[str, float, str]:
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
    - Opening 3D 1-body-back 120-deg Vertical-Arc Orbit ('high_to_low' or 'low_to_high') gliding into 1st-Person POV
    - Randomized internal Flash-White & Kinetic Motion-Blur cuts
    - Finale Aerial Crane Pullback ('CAM_OUTRO_PULLBACK') gazing at the target before fading out to black.
    """
    rng = random.Random(rng_seed) if rng_seed is not None else random.SystemRandom()
    tr = hl.tickrate
    s_ticks = lambda sec: int(round(sec * tr))
    kills = hl.kills
    n_kills = len(kills)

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
        end_t = last_kt + s_ticks(2.45 if is_finale_cluster else 1.45)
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
    outro_cam_take: HlaeTakeSpec | None = None
    clutch_cam_take: HlaeTakeSpec | None = None

    k1_tick = kills[0]["tick"]
    last_kill_tick = kills[-1]["tick"]
    p1_entry_tick = max(player_takes[0].start_tick + s_ticks(0.18), k1_tick - s_ticks(1.08))
    outro_handover_tick = last_kill_tick + s_ticks(1.08)

    if enable_3d_cam:
        # 1) Opening 120-degree Vertical-Arc Orbit ('high_to_low' diving arc or 'low_to_high' rising arc)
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

        # 2) Optional 3D Clutch Arena Alert Camera only on genuine 1v2+ clutch turning point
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

        # 3) Finale Aerial Crane Pullback ('CAM_OUTRO_PULLBACK') gazing down at the target protagonist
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
        out_rel = max(in_rel + s_ticks(1.3), oc["orbit_end_tick"] - intro_cam_take.start_tick + s_ticks(0.08))
        r_tag = f"第 {hl.round_num} 回合{'手枪局' if hl.is_pistol_round else ''}"
        loc0 = kills[0]["callout"]
        arc_cn = "高位俯冲弧" if oc.get("arc_mode") == "high_to_low" else "低位掠升弧"
        segments.append(
            EditSegmentSpec(
                seg_id=f"{prefix}_s00_intro",
                take_name=intro_cam_take.take_name,
                kind="CAM_INTRO",
                t_in_ticks_from_take_start=in_rel,
                t_out_ticks_from_take_start=out_rel,
                transition_out="fade",  # Zero-lag pose-locked dissolve straight into 1st-Person POV!
                transition_dur=0.18,
                pov_title=f"{map_cn} · {r_tag}{(' · ' + loc0) if loc0 else ''} · 3D 120°{arc_cn}入眼",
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

            min_tick_allowed = p_take.start_tick
            if sg_idx > 0:
                prev_sg_last_tick = sub_groups[sg_idx - 1][-1]["tick"]
                min_tick_allowed = max(min_tick_allowed, prev_sg_last_tick + s_ticks(0.35))

            if is_first_player_shot and intro_cam_take is not None:
                raw_p_in_tick = max(min_tick_allowed, p1_entry_tick - s_ticks(0.10))
            else:
                p_in_lead = 1.05 if sg_idx == 0 else 0.90
                raw_p_in_tick = max(min_tick_allowed, first_k["tick"] - s_ticks(p_in_lead))

            if is_very_last:
                if outro_cam_take is not None:
                    raw_p_out_tick = min(p_take.end_tick, outro_handover_tick + s_ticks(0.12))
                else:
                    raw_p_out_tick = min(p_take.end_tick, last_k["tick"] + s_ticks(2.45))
            elif sg_idx < len(sub_groups) - 1:
                nxt_tick = sub_groups[sg_idx + 1][0]["tick"]
                raw_p_out_tick = min(p_take.end_tick, min(last_k["tick"] + s_ticks(1.30), nxt_tick - s_ticks(0.55)))
            else:
                raw_p_out_tick = min(p_take.end_tick, last_k["tick"] + s_ticks(1.18))

            impacts_rel = [k["tick"] - p_take.start_tick for k in sg]
            p_spd = max(0.35, min(1.0, (slowmo_factor - 0.06) if is_very_last else slowmo_factor))
            p_sw = (0.08, 0.34 if is_very_last else 0.24, p_spd) if slowmo_factor < 0.95 else None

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
                p_tcode = "fade" if outro_cam_take is not None else None
                p_tdur = 0.24 if outro_cam_take is not None else 0.0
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
                hero_title=f"{'ACE 五杀封神' if n_kills >= 5 else f'{n_kills}杀完美收官'}  ·  {hl.player_name}",
                hero_sub=f"ROUND {hl.round_num}  |  {hl.hs_rate_str}  |  {hl.badge_title}",
            )
        )

    all_takes = player_takes + enemy_takes + cam_takes
    return RoundEditPlan(
        highlight=hl,
        takes=all_takes,
        segments=segments,
        transition_summary=trans_summary,
        p1_entry_tick=p1_entry_tick,
    )


def build_inter_multikill_bridges(
    nav_graph: MapWalkedNavGraph | None,
    plans: list[RoundEditPlan],
    enable_3d_cam: bool = True,
    rng_seed: int | None = None,
) -> list[InterHighlightBridgePlan]:
    """
    Builds Unified Single-Take 'CAM_BRIDGE_ORBIT' transitions BETWEEN consecutive multi-kill rounds!
    - Immediately switches demo timeline to Multi-Kill B's pre-action ticks (~3.6s before `p1_entry_tick`)
      so Multi-Kill B's target player is ALREADY alive and moving on the map during the flight!
    - Flies collision-free via MapWalkedNavGraph to Multi-Kill B's live handover position and blends
      C2-continuously (zero cut, zero flash!) into a 120-degree High/Low vertical-arc orbit that glides
      directly into Multi-Kill B's First-Person POV!
    """
    if not enable_3d_cam or nav_graph is None or len(plans) < 2:
        return []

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

        # Handover target is where `hl_to` actually is ~1.75s before `p1_entry_tick`!
        ex, ey, ez = hl_to.orbit_entry_pos if any(hl_to.orbit_entry_pos) else hl_to.opening_pos
        epitch, eyaw = hl_to.orbit_entry_angles if any(hl_to.orbit_entry_angles) else hl_to.opening_angles
        prof = hl_to.orbit_profile or {"orbit_dir": 1, "radii": [118.0] * 9}

        # Pick +1 or -1 orbit side so the +60/-60 deg entry point aligns smoothly with the incoming flight vector!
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
            # Both sides are open: pick the side closer to incoming corridor approach so flight sweeps forward naturally!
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

        # Unified single-take duration (~3.35s .. 4.00s) ending right at `p_to.p1_entry_tick`!
        p1_entry = p_to.p1_entry_tick or (hl_to.kills[0]["tick"] - s_ticks(1.08))
        arc = float(fly.get("arc_length", 800.0))
        fly_part_sec = min(2.05, max(1.40, 1.10 + arc / 3400.0))
        orbit_part_sec = 1.85
        total_bridge_sec = fly_part_sec + orbit_part_sec

        b_start_tick = max(hl_to.round_start_tick + 36, p1_entry - s_ticks(total_bridge_sec))
        b_end_tick = p1_entry
        if b_end_tick - b_start_tick < s_ticks(2.40):
            b_end_tick = min(hl_to.kills[0]["tick"] - s_ticks(0.40), b_start_tick + s_ticks(2.60))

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

        k_from_cn = {3: "三杀", 4: "四杀", 5: "五杀ACE"}.get(hl_from.kill_count, f"{hl_from.kill_count}杀")
        k_to_cn = {3: "三杀", 4: "四杀", 5: "五杀ACE"}.get(hl_to.kill_count, f"{hl_to.kill_count}杀")
        arc_cn = "高位俯冲弧" if arc_mode == "high_to_low" else "低位掠升弧"
        r_to_tag = f"第 {hl_to.round_num} 回合{'手枪局' if hl_to.is_pistol_round else ''}"
        route_txt = f"R{hl_from.round_num} {k_from_cn} [{c_from}]  ➔  R{hl_to.round_num} {k_to_cn} [{c_to}] · 120°{arc_cn}入眼"

        in_rel = max(0, b_start_tick - t_st)
        out_rel = max(in_rel + s_ticks(2.2), b_end_tick - t_st + s_ticks(0.08))

        ft_seg = EditSegmentSpec(
            seg_id=f"{b_id}_seg",
            take_name=take_name,
            kind="CAM_BRIDGE_ORBIT",
            t_in_ticks_from_take_start=in_rel,
            t_out_ticks_from_take_start=out_rel,
            transition_out="fade",  # Zero-lag pose-matched dissolve straight into Highlight B's 1st-Person POV!
            transition_dur=0.18,
            pov_title=f"移步换境  ·  {route_txt}",
            hero_title=f"{hl_to.player_name}  ·  {r_to_tag}{k_to_cn}集锦",
            hero_sub=f"ROUND {hl_to.round_num}  |  {hl_to.hs_rate_str}  |  {hl_to.badge_title}",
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
